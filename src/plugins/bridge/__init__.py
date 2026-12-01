from hashlib import sha256
import re
from secrets import choice
from time import time

import nonebot
from nonebot.adapters.discord import (
    Bot as DiscordBot,
    ChannelCreateEvent,
    GuildMessageCreateEvent,
    ThreadCreateEvent,
)
from nonebot.adapters.discord.api import AllowedMention
from nonebot.adapters.discord.api.types import is_unset
from nonebot.adapters.discord.config import Config as DiscordConfig
from nonebot.adapters.onebot.v11 import (
    Bot as QQBot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.params import CommandArg, CommandStart, CommandWhitespace
from pydantic import TypeAdapter

nonebot.require("nonebot_plugin_orm")
nonebot.require("nonebot_plugin_alconna")

from src.service.binding.binding import confirm_binding, pending_challenges_for
from src.service.binding.config import Config
from src.service.binding.discord_adapter import BridgeDiscordAdapter
from src.service.binding.models import BridgeAccountBinding, BridgeBindingChallenge, BridgeMessageLink
from src.service.binding.names import qq_name
from src.service.binding.notifications import notify
from src.service.binding.relay import relay_discord, relay_qq
from src.service.binding.replies import discord_reply_id, qq_reply_id
from src.service.binding.routes import category_routes, discord_routes, qq_reply_routes, qq_routes

from nonebot_plugin_alconna import Alconna, Args, CommandResult, Subcommand, on_alconna
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

BINDING_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

bridge_config = nonebot.get_plugin_config(Config)
if nonebot.get_plugin_config(DiscordConfig).discord_bots:
    nonebot.get_driver().register_adapter(BridgeDiscordAdapter)


async def is_qq_command(
    bot: QQBot,
    event: GroupMessageEvent,
    start: str | None = CommandStart(),
    whitespace: str | None = CommandWhitespace(),
    args: Message | None = CommandArg(),
) -> bool:
    return (
        start == "/"
        and (not args or whitespace is not None or not args[0].is_text())
        and bool(qq_routes(bot, event, bridge_config.bridge_routes))
    )


async def is_binding_command(
    bot: QQBot | DiscordBot,
    event: GroupMessageEvent | GuildMessageCreateEvent,
) -> bool:
    if isinstance(bot, QQBot) and isinstance(event, GroupMessageEvent):
        return bool(qq_routes(bot, event, bridge_config.bridge_routes))
    return (
        isinstance(bot, DiscordBot)
        and isinstance(event, GuildMessageCreateEvent)
        and str(event.author.id) != bot.self_id
        and event.author.bot is not True
        and is_unset(event.webhook_id)
        and bool(discord_routes(bot, event, bridge_config.bridge_routes))
    )


dc = nonebot.on_command("dc", rule=is_qq_command, priority=5, block=True)
maintainer = nonebot.on_command("to_maintainer", rule=is_qq_command, priority=5, block=True)
binding = on_alconna(
    Alconna(
        "bridge",
        Subcommand("bind", Args["argument?", str]),
        Subcommand("confirm", Args["argument?", str]),
        Subcommand("whoami"),
        Subcommand("unbind"),
        Subcommand("help"),
    ),
    rule=is_binding_command,
    use_cmd_start=True,
    skip_for_unmatch=False,
    auto_send_output=False,
    priority=5,
    block=True,
)

messages = nonebot.on_message(priority=10, block=False)
notices = nonebot.on_notice(priority=10, block=False)


@dc.handle()
async def handle_dc(bot: QQBot, event: GroupMessageEvent, payload: Message = CommandArg()) -> None:
    if not payload:
        await dc.finish("用法：/dc <消息>，可附图片。")
    ordinary = qq_routes(bot, event, bridge_config.bridge_routes)
    destinations = await qq_reply_routes(bot, event, ordinary, bridge_config.bridge_categories)
    if destinations is None:
        destinations = [route.model_copy(update={"qq_to_discord": True}) for route in ordinary]
    forwarded = event.model_copy(update={"message": payload, "original_message": payload})
    sent = await relay_qq(bot, forwarded, destinations, nonebot.get_bots())
    await dc.finish("已发送到 Discord。" if sent else "发送失败或仅部分送达，请检查 Bot 连接与频道权限。")


@maintainer.handle()
async def handle_maintainer(bot: QQBot, event: GroupMessageEvent, payload: Message = CommandArg()) -> None:
    destinations = {
        (route.discord_bot_id, route.maintainer_channel_id): route.model_copy(
            update={"discord_channel_id": route.maintainer_channel_id, "qq_to_discord": True},
        )
        for route in qq_routes(bot, event, bridge_config.bridge_routes)
        if route.maintainer_channel_id is not None
    }
    if not destinations:
        await maintainer.finish("当前群尚未配置 maintainer_channel_id。")
    if not payload:
        reply_id = qq_reply_id(event)
        if reply_id is None:
            await maintainer.finish("用法：/to_maintainer <内容>，或回复一条消息后发送 /to_maintainer。可附图片。")
        try:
            original = await bot.get_msg(message_id=reply_id)
            if str(original.get("group_id")) != str(event.group_id):
                raise ValueError("Quoted message belongs to another QQ group")
            quoted = TypeAdapter(Message).validate_python(original["message"])
            sender = original.get("sender", {})
            author = qq_name(sender.get("card"), sender.get("nickname"), sender.get("user_id", 0))
            payload = Message(MessageSegment.text(f"[转交消息 · 原作者 {author}]\n"))
            payload.extend(segment for segment in quoted if segment.type != "reply")
        except Exception as exc:
            nonebot.logger.warning(f"Bridge could not read the quoted QQ message: {type(exc).__name__}")
            await maintainer.finish("无法读取被回复的本群消息，请直接发送 /to_maintainer <内容>。")

    forwarded = event.model_copy(update={"message": payload, "original_message": payload, "reply": None})
    sent = await relay_qq(bot, forwarded, list(destinations.values()), nonebot.get_bots())
    await maintainer.finish("已转交维护频道。" if sent else "转交失败或仅部分送达，请检查 Bot 连接与频道权限。")


@binding.handle()
async def handle_binding(
    bot: QQBot | DiscordBot, event: GroupMessageEvent | GuildMessageCreateEvent, result: CommandResult
) -> None:
    parsed = result.result
    action = next(iter(parsed.subcommands)) if parsed.matched and len(parsed.subcommands) == 1 else "help"
    argument = parsed.query[str](f"{action}.argument", "")
    header = parsed.header_result
    command_name = header if isinstance(header, str) else "bridge"

    if action not in {"bind", "confirm", "whoami", "unbind"}:
        response = (
            f"Discord 发起：{command_name} bind <QQ号>\n"
            f"QQ 发起：{command_name} bind <Discord唯一用户名>\n"
            f"在另一侧发送 {command_name} confirm <验证码>，10 分钟内有效。\n"
            f"{command_name} whoami 查看绑定，{command_name} unbind 解除绑定。"
        )
    elif action == "confirm" and not argument:
        response = f"用法：{command_name} confirm <验证码>。"
    else:
        from_qq = isinstance(event, GroupMessageEvent)
        qq_id = event.user_id if from_qq else None
        discord_id = None if from_qq else int(event.author.id)
        username = None if from_qq else event.author.username.lower()
        account_binding = BridgeAccountBinding
        account = account_binding.qq_id == qq_id if from_qq else account_binding.discord_id == discord_id
        challenge = BridgeBindingChallenge
        try:
            async with get_session() as session, session.begin():
                if action == "confirm":
                    response = await confirm_binding(session, argument, qq_id, discord_id, username)
                elif action == "whoami":
                    other = account_binding.discord_id if from_qq else account_binding.qq_id
                    other_id = await session.scalar(select(other).where(account))
                    platform = "Discord" if from_qq else "QQ"
                    response = (
                        f"当前账号尚未绑定 {platform}。"
                        if other_id is None
                        else f"当前账号已绑定 {platform} 用户 {other_id}。"
                    )
                elif action == "unbind":
                    deleted = await session.execute(
                        delete(account_binding)
                        .where(account)
                        .returning(account_binding.qq_id, account_binding.discord_id)
                    )
                    removed = deleted.one_or_none()
                    if removed is not None:
                        qq_id, discord_id = removed
                    await session.execute(delete(challenge).where(pending_challenges_for(qq_id, discord_id, username)))
                    response = "已解除当前账号的绑定。" if removed is not None else "当前账号没有可解除的绑定。"
                else:
                    target_username = None
                    instruction = None
                    if from_qq:
                        target_username = argument.removeprefix("@").lower()
                        response = "请输入 Discord 唯一用户名。可带一个前导 @。"
                        if re.fullmatch(r"[a-z0-9_.]{2,32}", target_username) and ".." not in target_username:
                            instruction = f"请用 Discord 用户 {target_username} 在桥接频道确认。"
                    else:
                        number = argument.lstrip("0")
                        response = "请输入有效的 QQ 号。"
                        if re.fullmatch(r"[1-9][0-9]{0,18}", number) and int(number) < 2**63:
                            qq_id = int(number)
                            instruction = f"请用 QQ {qq_id} 在桥接群确认。"

                    if instruction is not None:
                        now = int(time())
                        await session.execute(
                            delete(challenge).where(
                                or_(
                                    challenge.expires_at <= now,
                                    pending_challenges_for(qq_id, discord_id, username or target_username),
                                )
                            )
                        )
                        code = "".join(choice(BINDING_CODE_ALPHABET) for _ in range(8))
                        session.add(
                            challenge(
                                code_hash=sha256(code.encode("ascii")).hexdigest(),
                                qq_id=qq_id,
                                discord_id=discord_id,
                                discord_username=target_username,
                                expires_at=now + 600,
                            )
                        )
                        response = (
                            f"{instruction}\n在 10 分钟内发送 {command_name} confirm {code}\n"
                            "验证码仅可使用一次，请勿转发。"
                        )
        except IntegrityError:
            response = "该账号已有绑定，请先解除绑定。" if action == "confirm" else "暂时无法创建绑定请求，请重试。"
        except SQLAlchemyError as exc:
            nonebot.logger.error("Bridge account binding storage failed: {}", type(exc).__name__)
            response = "暂时无法处理绑定，请稍后重试。"

    if isinstance(bot, DiscordBot) and isinstance(event, GuildMessageCreateEvent):
        await bot.send_to(
            event.channel_id,
            response,
            allowed_mentions=AllowedMention(parse=[], users=[], roles=[], replied_user=False),
        )
    elif isinstance(bot, QQBot) and isinstance(event, GroupMessageEvent):
        await bot.send_group_msg(group_id=event.group_id, message=Message(MessageSegment.text(response)))


@messages.handle()
async def handle_qq(bot: QQBot, event: GroupMessageEvent) -> None:
    if str(event.user_id) == bot.self_id:
        return
    ordinary = qq_routes(bot, event, bridge_config.bridge_routes)
    mapped = await qq_reply_routes(bot, event, ordinary, bridge_config.bridge_categories)
    routes = ordinary if mapped is None else mapped
    if routes:
        await relay_qq(bot, event, routes, nonebot.get_bots())


@messages.handle()
async def handle_discord(bot: DiscordBot, event: GuildMessageCreateEvent) -> None:
    bots = nonebot.get_bots()
    await notify(bot, event, bridge_config.bridge_notifications, bots)
    if str(event.author.id) == bot.self_id:
        return
    categories = await category_routes(bot, event.channel_id, bridge_config.bridge_categories, guild_id=event.guild_id)
    category_destinations = {(route.qq_bot_id, route.qq_group_id) for route in categories}
    ordinary = [
        route
        for route in discord_routes(bot, event, bridge_config.bridge_routes)
        if (route.qq_bot_id, route.qq_group_id) not in category_destinations
    ]
    if (reply_id := discord_reply_id(event)) is not None:
        maintainer_routes = [
            route.model_copy(update={"discord_channel_id": event.channel_id})
            for route in bridge_config.bridge_routes
            if str(route.discord_bot_id) == bot.self_id and route.maintainer_channel_id == event.channel_id
        ]
        routes = [*categories, *ordinary, *maintainer_routes]
        if routes:
            try:
                async with get_session() as session:
                    link = await session.scalar(
                        select(BridgeMessageLink)
                        .where(
                            BridgeMessageLink.discord_bot_id == int(bot.self_id),
                            BridgeMessageLink.discord_channel_id == event.channel_id,
                            BridgeMessageLink.discord_message_id == reply_id,
                            BridgeMessageLink.from_qq.is_(True),
                        )
                        .order_by(BridgeMessageLink.id.desc())
                        .limit(1)
                    )
            except SQLAlchemyError as exc:
                nonebot.logger.warning("Bridge could not read Discord reply destination: {}", type(exc).__name__)
                return
            if link is not None:
                destination = (link.qq_bot_id, link.qq_group_id)
                matched = next((route for route in routes if (route.qq_bot_id, route.qq_group_id) == destination), None)
                if matched is not None:
                    from_category = destination in category_destinations
                    await relay_discord(
                        bot, event, [matched], bots, allow_bots=from_category, include_source_link=from_category
                    )
                return
    if categories:
        await relay_discord(bot, event, categories, bots, allow_bots=True, include_source_link=True)
    if ordinary:
        await relay_discord(bot, event, ordinary, bots)


@notices.handle()
async def handle_discord_notice(bot: DiscordBot, event: ThreadCreateEvent | ChannelCreateEvent) -> None:
    await notify(bot, event, bridge_config.bridge_notifications, nonebot.get_bots())
