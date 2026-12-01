from .config import Route
from .media import face_name
from .models import BridgeMessageLink
from .names import qq_name

from nonebot import logger
from nonebot.adapters.discord import (
    Bot as DiscordBot,
    GuildMessageCreateEvent,
)
from nonebot.adapters.discord.api.types import is_unset
from nonebot.adapters.onebot.v11 import (
    Bot as QQBot,
    GroupMessageEvent,
    Message,
)
from nonebot_plugin_orm import get_session
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

MISSING_QUOTE = "↪ 引用：原消息不可用\n"


def summary(text: str) -> str:
    return " ".join(text.split())[:180] or "[消息]"


def qq_summary(message: Message) -> str:
    parts = []
    for segment in message:
        match segment.type:
            case "text":
                parts.append(str(segment.data.get("text", "")))
            case "face":
                parts.append(face_name(str(segment.data.get("id", "未知"))))
            case "reply":
                continue
            case _:
                parts.append(f"[{segment.type}]")
    return summary("".join(parts))


def qq_reply_id(event: GroupMessageEvent) -> int | None:
    for segment in event.original_message:
        if segment.type == "reply":
            try:
                return int(segment.data["id"])
            except (KeyError, TypeError, ValueError):
                break
    return event.reply.message_id if event.reply else None


def discord_reply_id(event: GuildMessageCreateEvent) -> int | None:
    reference = event.message_reference
    # Discord also uses message references for forwarded snapshots.
    if is_unset(reference) or (not is_unset(reference.type) and reference.type != 0):
        return None
    if not is_unset(reference.channel_id) and reference.channel_id != event.channel_id:
        return None
    return int(reference.message_id) if isinstance(reference.message_id, int) else None


async def record_link(
    route: Route, qq_message_id: int, discord_message_id: int, *, from_qq: bool, author: str, excerpt: str
) -> None:
    try:
        async with get_session() as session, session.begin():
            insert = (
                sqlite_insert
                if session.get_bind(mapper=BridgeMessageLink).dialect.name == "sqlite"
                else postgres_insert
            )
            statement = insert(BridgeMessageLink).values(
                qq_bot_id=route.qq_bot_id,
                qq_group_id=route.qq_group_id,
                qq_message_id=qq_message_id,
                discord_bot_id=route.discord_bot_id,
                discord_channel_id=route.discord_channel_id,
                discord_message_id=discord_message_id,
                from_qq=from_qq,
                author=author,
                summary=excerpt,
            )
            await session.execute(statement.on_conflict_do_nothing())
    except SQLAlchemyError as exc:
        logger.warning("Bridge reply mapping could not be saved: {}", type(exc).__name__)


async def _linked_reply(route: Route, message_id: int, *, from_qq: bool) -> BridgeMessageLink | None:
    if from_qq:
        source = BridgeMessageLink.qq_message_id
        direction = BridgeMessageLink.from_qq.desc()
    else:
        source = BridgeMessageLink.discord_message_id
        direction = BridgeMessageLink.from_qq.asc()
    # Replies to a message that was split across multiple sends target its first copy.
    statement = (
        select(BridgeMessageLink)
        .where(
            BridgeMessageLink.qq_bot_id == route.qq_bot_id,
            BridgeMessageLink.qq_group_id == route.qq_group_id,
            BridgeMessageLink.discord_bot_id == route.discord_bot_id,
            BridgeMessageLink.discord_channel_id == route.discord_channel_id,
            source == message_id,
        )
        .order_by(direction, BridgeMessageLink.id)
        .limit(1)
    )
    try:
        async with get_session() as session:
            return await session.scalar(statement)
    except SQLAlchemyError as exc:
        logger.warning("Bridge reply mapping could not be read: {}", type(exc).__name__)
        return None


async def qq_to_discord_reply(
    source: QQBot, target: DiscordBot, route: Route, event: GroupMessageEvent
) -> tuple[int | None, str]:
    message_id = qq_reply_id(event)
    if message_id is None:
        return None, ""
    link = await _linked_reply(route, message_id, from_qq=True)
    if link is not None:
        try:
            await target.get_channel_message(channel_id=route.discord_channel_id, message_id=link.discord_message_id)
            return link.discord_message_id, ""
        except Exception:
            return None, f"↪ 引用 {link.author}：{link.summary}\n"
    try:
        original = await source.get_msg(message_id=message_id)
        if str(original.get("group_id")) == str(route.qq_group_id):
            sender = original.get("sender", {})
            author = qq_name(sender.get("card"), sender.get("nickname"), sender.get("user_id", 0))
            text = qq_summary(TypeAdapter(Message).validate_python(original["message"]))
            return None, f"↪ 引用 {author}：{text}\n"
    except Exception as exc:
        logger.debug("QQ source reply could not be read: {}", type(exc).__name__)
    return None, MISSING_QUOTE


async def discord_to_qq_reply(
    source: DiscordBot, target: QQBot, route: Route, event: GuildMessageCreateEvent
) -> tuple[int | None, str]:
    message_id = discord_reply_id(event)
    if message_id is None:
        return None, ""
    link = await _linked_reply(route, message_id, from_qq=False)
    if link is not None:
        try:
            original = await target.get_msg(message_id=link.qq_message_id)
            group_id = original.get("group_id")
            # OneBot V11 can omit group_id from get_msg. The persisted link already scopes it to this group.
            if str(group_id) == str(route.qq_group_id) or (
                group_id is None and original.get("message_type") == "group"
            ):
                return link.qq_message_id, ""
        except Exception as exc:
            logger.debug("QQ target reply could not be read: {}", type(exc).__name__)
        return None, f"↪ 引用 {link.author}：{link.summary}\n"
    try:
        original = await source.get_channel_message(channel_id=route.discord_channel_id, message_id=message_id)
        author = original.author.global_name or original.author.username
        text = summary(original.content or ("[附件]" if original.attachments else "[消息]"))
        return None, f"↪ 引用 {author}：{text}\n"
    except Exception:
        return None, MISSING_QUOTE
