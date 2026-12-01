from collections.abc import Iterator, Mapping
import re

from src.service.images import is_image

from .config import Route
from .discord_adapter import BridgeDiscordAdapter
from .discord_card import send_discord_card
from .media import MAX_IMAGE_BYTES, download_discord_face, download_discord_file, download_qq_image, face_name
from .models import BridgeAccountBinding
from .names import qq_name
from .replies import (
    discord_reply_id,
    discord_to_qq_reply,
    qq_reply_id,
    qq_summary,
    qq_to_discord_reply,
    record_link,
    summary,
)

from nonebot import logger
from nonebot.adapters import Bot
from nonebot.adapters.discord import (
    Bot as DiscordBot,
    GuildMessageCreateEvent,
)
from nonebot.adapters.discord.api import AllowedMention, Embed, EmbedAuthor, File, MessageReference, Snowflake
from nonebot.adapters.discord.api.types import AllowedMentionType, is_unset
from nonebot.adapters.discord.exception import ActionFailed
from nonebot.adapters.onebot.v11 import (
    Bot as QQBot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot_plugin_orm import get_session
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

DISCORD_TOKEN = re.compile(
    r"(?<!\\)(?:<@!?(?P<user>[0-9]{1,20})>|<@&(?P<role>[0-9]{1,20})>|<#(?P<channel>[0-9]{1,20})>"
    r"|<(?P<animated>a?):(?P<emoji>[A-Za-z0-9_]+):(?P<emoji_id>[0-9]{1,20})>)"
    r"|(?P<everyone>@everyone)(?![A-Za-z0-9_])"
)
# Discord sets mention_everyone for @here too. Ignore escaped, code, and URL occurrences.
DISCORD_EVERYONE = re.compile(
    r"\\[\\`@]|(?P<fence>`{3,})(?!`)[\s\S]*?(?:(?<!`)(?P=fence)`*(?!`)|\Z)"
    r"|(?P<ticks>`{1,2})(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`)"
    r"|https?://[^\s<>]+|(?P<everyone>(?<![A-Za-z0-9_/@])@everyone)(?![A-Za-z0-9_])"
)
QQ_DISCORD_REFERENCE = re.compile(r'(?<![<\\])([@#])!(?:"([^"\r\n]+)"|([\w.-]+))')
DISCORD_CHUNK_TOKEN = re.compile(r"@everyone|<[@#][0-9]{1,20}>|[\s\S]")


def _discord_chunks(text: str, limit: int) -> Iterator[str]:
    start = size = 0
    for token in DISCORD_CHUNK_TOKEN.finditer(text):
        width = sum(2 if ord(char) > 0xFFFF else 1 for char in token[0])
        if size + width > limit:
            yield text[start : token.start()]
            start, size = token.start(), 0
        size += width
    if start < len(text):
        yield text[start:]


def _plain_broadcasts(text: str) -> str:
    return re.sub(r"@(everyone|here)", lambda match: f"@\u200b{match[1]}", text, flags=re.IGNORECASE)


def _plain_discord(text: str) -> str:
    return _plain_broadcasts(text.replace("<@", "<\u200b@").replace("<#", "<\u200b#"))


async def _discord_references(
    bot: DiscordBot, channel_id: int, parts: list[str | re.Match[str] | None]
) -> tuple[dict[str, str], set[int]]:
    requested = {part[0]: (part[1], part[2] or part[3]) for part in parts if isinstance(part, re.Match)}
    if not requested:
        return {}, set()
    try:
        guild_id = (await bot.get_channel(channel_id=channel_id)).guild_id
    except Exception as exc:
        logger.warning("Cannot resolve Discord reference guild for channel {}: {}", channel_id, type(exc).__name__)
        return {}, set()
    if is_unset(guild_id):
        return {}, set()

    resolved: dict[str, str] = {}
    users: set[int] = set()
    channels = None
    for literal, (kind, query) in requested.items():
        if not query or len(query) > 100:
            continue
        identifier = int(query) if re.fullmatch(r"[1-9][0-9]{0,19}", query) and int(query) < 2**64 else None
        try:
            if kind == "@":
                if identifier is None:
                    members = await bot.search_guild_members(guild_id=guild_id, query=query, limit=1000)
                    key = query.casefold()
                    matches = {
                        int(member.user.id)
                        for member in members
                        if not is_unset(member.user)
                        and (
                            member.user.username.casefold() == key
                            or (isinstance(member.nick, str) and member.nick.casefold() == key)
                        )
                    }
                    if len(matches) != 1:
                        continue
                    identifier = matches.pop()
                else:
                    await bot.get_guild_member(guild_id=guild_id, user_id=identifier)
                users.add(identifier)
            elif identifier is None:
                if channels is None:
                    channels = await bot.get_guild_channels(guild_id=guild_id)
                matches = {
                    int(channel.id)
                    for channel in channels
                    if isinstance(channel.name, str) and channel.name.casefold() == query.casefold()
                }
                if len(matches) != 1:
                    continue
                identifier = matches.pop()
            else:
                channel = await bot.get_channel(channel_id=identifier)
                if channel.guild_id != guild_id:
                    continue
            resolved[literal] = f"<{kind}{identifier}>"
        except ActionFailed as exc:
            if exc.status_code not in {403, 404}:
                logger.warning("Discord reference lookup failed: {}", type(exc).__name__)
        except Exception as exc:
            logger.warning("Discord reference lookup failed: {}", type(exc).__name__)
    return resolved, users


def _file_batches(files: list[File]) -> Iterator[list[File]]:
    batch: list[File] = []
    size = 0
    for file in files:
        if batch and (len(batch) == 10 or size + len(file.content) > MAX_IMAGE_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(file)
        size += len(file.content)
    if batch:
        yield batch


async def relay_qq(bot: QQBot, event: GroupMessageEvent, routes: list[Route], bots: Mapping[str, Bot]) -> bool:
    if str(event.user_id) == bot.self_id:
        return False
    targets = {
        (route.discord_bot_id, route.discord_channel_id): route
        for route in routes
        if route.qq_to_discord and str(route.qq_bot_id) == bot.self_id and route.qq_group_id == event.group_id
    }
    if not targets:
        return False

    message = event.original_message.copy()
    if event.reply is not None and event.reply.sender.user_id is not None:
        reply_sender = str(event.reply.sender.user_id)
        for index in range(1, len(message)):
            previous, current = message[index - 1 : index + 1]
            if previous.type == "reply" and current.type == "at" and str(current.data.get("qq")) == reply_sender:
                del message[index]
                break

    member_ids: set[int] = set()
    for segment in message:
        if segment.type == "at":
            value = str(segment.data.get("qq", ""))
            if value.isascii() and value.isdecimal() and len(value) <= 19 and int(value) <= 2**63 - 1:
                member_ids.add(int(value))
    bindings: dict[int, int] = {}
    if member_ids:
        try:
            async with get_session() as session:
                rows = await session.execute(
                    select(BridgeAccountBinding.qq_id, BridgeAccountBinding.discord_id).where(
                        BridgeAccountBinding.qq_id.in_(member_ids)
                    )
                )
                bindings.update(rows.tuples().all())
        except SQLAlchemyError as exc:
            logger.warning("Bridge account lookup failed: {}", type(exc).__name__)
    names: dict[str, str] = {}
    for member_id in member_ids - bindings.keys():
        try:
            member = await bot.get_group_member_info(group_id=event.group_id, user_id=member_id)
            names[str(member_id)] = "@" + _plain_discord(qq_name(member.get("card"), member.get("nickname"), member_id))
        except Exception:
            names[str(member_id)] = f"@QQ:{member_id}"

    parts: list[str | re.Match[str] | None] = []
    files: list[File] = []
    image_index = 0
    for segment in message:
        match segment.type:
            case "text":
                text = str(segment.data.get("text", ""))
                start = 0
                for reference in QQ_DISCORD_REFERENCE.finditer(text):
                    parts.append(_plain_discord(text[start : reference.start()]))
                    parts.append(reference)
                    start = reference.end()
                parts.append(_plain_discord(text[start:]))
            case "at":
                target = str(segment.data.get("qq", "?"))
                if target == "all":
                    parts.append(None)
                elif target.isascii() and target.isdecimal() and len(target) <= 19 and int(target) in bindings:
                    parts.append(f"<@{bindings[int(target)]}>")
                else:
                    label = segment.data.get("name")
                    if isinstance(label, str) and label.strip():
                        parts.append("@" + _plain_discord(label.removeprefix("@")))
                    else:
                        parts.append(names.get(target, f"@QQ:{_plain_discord(target)}"))
            case "face":
                face_id = str(segment.data.get("id", "未知"))
                label = _plain_discord(face_name(face_id))
                parts.append(label)
                try:
                    file = await download_discord_face(face_id)
                    if file is None:
                        parts.append(f"\n[{label} 无可用图片]")
                    else:
                        files.append(file)
                except Exception as exc:
                    logger.warning("QQ face {} download failed: {}", face_id, type(exc).__name__)
                    parts.append(f"\n[{label} 下载失败]")
            case "image":
                image_index += 1
                try:
                    url = segment.data.get("url")
                    if not url:
                        image = await bot.get_image(file=segment.data["file"])
                        url = image.get("url")
                    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                        raise ValueError("No downloadable image URL")
                    files.append(await download_discord_file(url, image_index))
                except Exception as exc:
                    logger.warning("QQ image {} download failed: {}", image_index, type(exc).__name__)
                    parts.append(f"\n[图片 {image_index} 下载失败]")
            case "record" | "video" | "file":
                url = segment.data.get("url")
                parts.append(f"\n{_plain_discord(str(url))}\n" if url else f"[{segment.type}]")
            case "reply":
                continue
            case _:
                parts.append(f"[{_plain_discord(segment.type)}]")

    if not files and not any(part is None or isinstance(part, re.Match) or part.strip() for part in parts):
        if qq_reply_id(event) is None:
            return False
        parts.append("[回复]")
    name = qq_name(event.sender.card, event.sender.nickname, event.user_id)
    display_name = _plain_discord(name[:128])
    avatar_url = f"https://q1.qlogo.cn/g?b=qq&nk={event.user_id}&s=100"
    author = EmbedAuthor(name=display_name, icon_url=avatar_url)
    content_limit = 2000 - len(display_name.encode("utf-16-le")) // 2 - 1
    excerpt = qq_summary(message)
    batches = list(_file_batches(files))
    allowed_users = set(bindings.values())
    delivered = True
    for route in targets.values():
        target = bots.get(str(route.discord_bot_id))
        if not isinstance(target, DiscordBot):
            logger.warning("Discord bot {} is offline; QQ message not forwarded", route.discord_bot_id)
            delivered = False
            continue
        try:
            reply_id, quote = await qq_to_discord_reply(bot, target, route, event)
            resolved, explicit_users = await _discord_references(target, route.discord_channel_id, parts)
            # Escape literal broadcasts after joining segments. Only a native QQ at-all can insert one.
            text_runs: list[list[str]] = [[]]
            for part in parts:
                if part is None:
                    text_runs.append([])
                elif isinstance(part, re.Match):
                    text_runs[-1].append(resolved.get(part[0], _plain_discord(part[0])))
                else:
                    text_runs[-1].append(part)
            body = "@everyone".join(_plain_broadcasts("".join(run)) for run in text_runs).strip()
            permitted_mentions = allowed_users | explicit_users
            has_references = bool(permitted_mentions or resolved or len(text_runs) > 1)
            use_components = has_references and isinstance(target.adapter, BridgeDiscordAdapter)
            use_embed = not has_references
            chunks = list(_discord_chunks(f"{_plain_discord(quote)}{body}".rstrip(), content_limit))
            for index in range(max(len(chunks), len(batches))):
                chunk = chunks[index] if index < len(chunks) else ""
                users = list(
                    dict.fromkeys(
                        Snowflake(int(value))
                        for value in re.findall(r"<@([0-9]{1,20})>", chunk)
                        if int(value) in permitted_mentions
                    )
                )[:100]
                plain_content = f"{display_name}\n{chunk}".rstrip()
                allowed_mentions = AllowedMention(
                    parse=[AllowedMentionType.EveryoneMentions] if "@everyone" in chunk else [],
                    roles=[],
                    users=users,
                    replied_user=False,
                )
                batch = batches[index] if index < len(batches) else None
                reference = (
                    MessageReference(
                        message_id=Snowflake(reply_id),
                        channel_id=Snowflake(route.discord_channel_id),
                        fail_if_not_exists=False,
                    )
                    if reply_id is not None and index == 0
                    else None
                )
                edit_plain = False
                while True:
                    try:
                        if use_components:
                            message_id = await send_discord_card(
                                target,
                                channel_id=route.discord_channel_id,
                                name=display_name,
                                avatar_url=avatar_url,
                                body=chunk,
                                files=batch,
                                message_reference=reference,
                                allowed_mentions=allowed_mentions,
                            )
                        else:
                            result = await target.create_message(
                                channel_id=route.discord_channel_id,
                                content=None if use_embed else plain_content,
                                embeds=[Embed(author=author, description=chunk, color=0x2DA44E)] if use_embed else None,
                                files=batch,
                                message_reference=reference,
                                allowed_mentions=allowed_mentions,
                            )
                            message_id = int(result.id)
                            edit_plain = use_embed and not result.embeds
                    except ActionFailed as exc:
                        if use_components and exc.status_code in {400, 403}:
                            logger.warning(
                                "Discord rejected the component card in channel {} (HTTP {}, code {}), using text",
                                route.discord_channel_id,
                                exc.status_code,
                                exc.code,
                            )
                            use_components = False
                        elif use_embed and (exc.status_code == 403 or exc.code == 50006):
                            use_embed = False
                        else:
                            raise
                    else:
                        break
                await record_link(route, event.message_id, message_id, from_qq=True, author=name, excerpt=excerpt)
                # Discord can accept the message and omit the embed when Embed Links is unavailable.
                if edit_plain:
                    use_embed = False
                    await target.edit_message(
                        channel_id=route.discord_channel_id,
                        message_id=message_id,
                        content=plain_content,
                        allowed_mentions=allowed_mentions,
                    )
        except Exception as exc:
            delivered = False
            logger.warning(
                "QQ → Discord forwarding failed for channel {}: {}", route.discord_channel_id, type(exc).__name__
            )
    return delivered


async def relay_discord(
    bot: DiscordBot,
    event: GuildMessageCreateEvent,
    routes: list[Route],
    bots: Mapping[str, Bot],
    *,
    allow_bots: bool = False,
    include_source_link: bool = False,
) -> None:
    if str(event.author.id) == bot.self_id or (
        not allow_bots and (event.author.bot is True or not is_unset(event.webhook_id))
    ):
        return
    targets = {
        (route.qq_bot_id, route.qq_group_id): route
        for route in routes
        if str(route.discord_bot_id) == bot.self_id and route.discord_channel_id == event.channel_id
    }
    if not targets:
        return
    tokens = list(DISCORD_TOKEN.finditer(event.content))
    everyone_offsets = (
        {token.start() for token in DISCORD_EVERYONE.finditer(event.content) if token["everyone"]}
        if event.mention_everyone
        else set()
    )
    source_channel = str(event.channel_id)
    channels: dict[str, str] = {}
    if not is_unset(event.mention_channels):
        channels.update((str(channel.id), channel.name) for channel in event.mention_channels)
    channel_references = (token["channel"] for token in tokens if token["channel"])
    for channel_id in dict.fromkeys((source_channel, *channel_references)):
        if channel_id in channels:
            continue
        try:
            channel = await bot.get_channel(channel_id=int(channel_id))
            if isinstance(channel.name, str):
                channels[channel_id] = channel.name
        except Exception:
            logger.warning("Cannot resolve Discord channel {}; retaining its ID", channel_id)

    roles: dict[str, str] = {}
    if any(token["role"] for token in tokens):
        try:
            roles = {str(role.id): role.name for role in await bot.get_guild_roles(guild_id=event.guild_id)}
        except Exception:
            logger.warning("Cannot resolve Discord roles in guild {}; retaining their IDs", event.guild_id)

    users = {str(user.id): user.global_name or user.username for user in event.mentions}
    mentioned_ids = {int(user_id) for token in tokens if (user_id := token["user"]) in users}
    bindings: dict[str, int] = {}
    if mentioned_ids:
        try:
            async with get_session() as session:
                rows = await session.execute(
                    select(BridgeAccountBinding.discord_id, BridgeAccountBinding.qq_id).where(
                        BridgeAccountBinding.discord_id.in_(mentioned_ids)
                    )
                )
                bindings.update((str(discord_id), qq_id) for discord_id, qq_id in rows.tuples())
        except SQLAlchemyError as exc:
            logger.warning("Bridge account lookup failed: {}", type(exc).__name__)

    body = Message()
    excerpt_parts: list[str] = []

    async def add_image(url: str, label: str, *, lottie: bool = False, size: int = 0) -> None:
        try:
            if size > MAX_IMAGE_BYTES:
                raise ValueError("Image exceeds 10 MiB")
            body.append(MessageSegment.image(await download_qq_image(url, lottie=lottie)))
        except Exception as exc:
            logger.warning("Discord media download or conversion failed: {}", type(exc).__name__)
            body.append(MessageSegment.text(f"[{label} 下载或转换失败]"))

    def add_text(text: str) -> None:
        if text:
            body.append(MessageSegment.text(text))
            excerpt_parts.append(text)

    start = 0
    for token in tokens:
        add_text(event.content[start : token.start()])
        if user_id := token["user"]:
            label = f"@{users.get(user_id, user_id)}"
            if qq_id := bindings.get(user_id):
                body.append(MessageSegment.at(qq_id))
                excerpt_parts.append(label)
            else:
                add_text(label)
        elif channel_id := token["channel"]:
            add_text(f"#{channels.get(channel_id, channel_id)}")
        elif role_id := token["role"]:
            add_text(f"@{roles.get(role_id, f'角色:{role_id}')}")
        elif token["everyone"]:
            if token.start() in everyone_offsets:
                body.append(MessageSegment.at("all"))
                excerpt_parts.append("@全体成员")
            else:
                add_text(token[0])
        else:
            animated = "true" if token["animated"] else "false"
            await add_image(
                f"https://cdn.discordapp.com/emojis/{token['emoji_id']}.webp?animated={animated}",
                f"表情 :{token['emoji']}:",
            )
            excerpt_parts.append(f":{token['emoji']}:")
        start = token.end()
    add_text(event.content[start:])
    for attachment in event.attachments:
        content_type = attachment.content_type
        if is_image(attachment.filename, content_type if isinstance(content_type, str) else None):
            await add_image(attachment.url, f"图片 {attachment.filename}", size=attachment.size)
            excerpt_parts.append(f" [图片 {attachment.filename}]")
        else:
            add_text(f"\n{attachment.url}")
    if not is_unset(event.sticker_items):
        for sticker in event.sticker_items:
            format_type = int(sticker.format_type)
            extension = "json" if format_type == 3 else "gif" if format_type == 4 else "png"
            host = "media.discordapp.net" if format_type == 4 else "cdn.discordapp.com"
            await add_image(
                f"https://{host}/stickers/{sticker.id}.{extension}", f"贴纸 {sticker.name}", lottie=format_type == 3
            )
            excerpt_parts.append(f" [贴纸 {sticker.name}]")
    if not body or not "".join(excerpt_parts).strip():
        embed_text = "\n".join(
            value
            for embed in event.embeds
            for value in (embed.title, embed.description, embed.url)
            if isinstance(value, str)
        ).strip()
        if embed_text:
            add_text(embed_text)
        elif discord_reply_id(event) is not None:
            add_text("[回复]")
        else:
            return

    name = event.author.global_name or event.author.username
    if not is_unset(event.member) and isinstance(event.member.nick, str) and event.member.nick:
        name = event.member.nick
    header = f"[#{channels.get(source_channel, source_channel)}] {name}\n"
    excerpt = summary("".join(excerpt_parts))
    if include_source_link:
        body.append(
            MessageSegment.text(f"\nhttps://discord.com/channels/{event.guild_id}/{event.channel_id}/{event.id}")
        )
    body.reduce()
    for route in targets.values():
        target = bots.get(str(route.qq_bot_id))
        if not isinstance(target, QQBot):
            logger.warning("QQ bot {} is offline; Discord message not forwarded", route.qq_bot_id)
            continue
        try:
            reply_id, quote = await discord_to_qq_reply(bot, target, route, event)
            message = Message()
            if reply_id is not None:
                message.append(MessageSegment.reply(reply_id))
            message.append(MessageSegment.text(header + quote))
            message.extend(body)
            message.reduce()
            result = await target.send_group_msg(group_id=route.qq_group_id, message=message)
            await record_link(
                route, int(result["message_id"]), int(event.id), from_qq=False, author=name, excerpt=excerpt
            )
        except Exception as exc:
            logger.warning("Discord → QQ forwarding failed for group {}: {}", route.qq_group_id, type(exc).__name__)
