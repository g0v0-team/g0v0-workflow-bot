import asyncio
from collections.abc import Mapping
import re

from .config import NotificationRoute
from .models import BridgeNotificationDelivery

from nonebot import logger
from nonebot.adapters import Bot
from nonebot.adapters.discord import (
    Bot as DiscordBot,
    ChannelCreateEvent,
    GuildMessageCreateEvent,
    ThreadCreateEvent,
)
from nonebot.adapters.discord.api import Channel, ChannelType, MessageGet, is_unset
from nonebot.adapters.onebot.v11 import (
    Bot as QQBot,
    Message,
    MessageSegment,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed, ApiNotAvailable
from nonebot_plugin_orm import get_session
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError, SQLAlchemyError


def _text(value: str, limit: int) -> str:
    value = re.sub(r"<@!?([0-9]+)>", r"@Discord:\1", value)
    value = re.sub(r"<@&([0-9]+)>", r"@role:\1", value)
    value = re.sub(r"<#([0-9]+)>", r"#channel:\1", value)
    value = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _forum_summary(channel: Channel, message: MessageGet | None, label: str, guild_id: int) -> str:
    title = channel.name if isinstance(channel.name, str) else str(channel.id)
    if message is None:
        author = f"Discord:{channel.owner_id}" if not is_unset(channel.owner_id) else "未知"
        body = "首帖暂无法读取，请打开 Discord 查看。"
    else:
        author = message.author.global_name or message.author.username
        parts = [message.content]
        for embed in message.embeds:
            parts.extend(value for value in (embed.title, embed.description) if isinstance(value, str))
            if not is_unset(embed.fields):
                parts.extend(f"{field.name}：{field.value}" for field in embed.fields)
        if message.attachments:
            parts.append("附件：" + "、".join(file.filename for file in message.attachments))
        body = _text("\n".join(part for part in parts if part), 800) or "（无文字内容）"
    return (
        f"【Discord · 新{_text(label, 40)}】\n{_text(title, 180)}\n"
        f"发起者：{_text(author, 100)}\n\n{body}\n\n"
        f"原帖：https://discord.com/channels/{guild_id}/{channel.id}/{channel.id}"
    )


async def _send_notification(event_key: str, text: str, route: NotificationRoute, bots: Mapping[str, Bot]) -> None:
    target = bots.get(str(route.qq_bot_id))
    if not isinstance(target, QQBot):
        logger.warning("Bridge notification destination QQ bot {} is offline", route.qq_bot_id)
        return

    async with get_session() as session:
        session.add(
            BridgeNotificationDelivery(event_key=event_key, qq_bot_id=route.qq_bot_id, qq_group_id=route.qq_group_id)
        )
        try:
            await session.commit()
        except IntegrityError:
            return
        except SQLAlchemyError as exc:
            logger.warning("Bridge could not claim Discord notification: {}", type(exc).__name__)
            return

    try:
        await target.send_group_msg(group_id=route.qq_group_id, message=Message(MessageSegment.text(text)))
    except (ActionFailed, ApiNotAvailable) as exc:
        logger.warning("Bridge could not send Discord notification: {}", type(exc).__name__)
        try:
            async with get_session() as session, session.begin():
                await session.execute(
                    delete(BridgeNotificationDelivery).where(
                        BridgeNotificationDelivery.event_key == event_key,
                        BridgeNotificationDelivery.qq_bot_id == route.qq_bot_id,
                        BridgeNotificationDelivery.qq_group_id == route.qq_group_id,
                    )
                )
        except SQLAlchemyError as exc:
            logger.warning("Bridge could not release Discord notification: {}", type(exc).__name__)
    except Exception as exc:
        logger.warning("Bridge could not confirm Discord notification delivery: {}", type(exc).__name__)


async def notify(
    bot: DiscordBot,
    event: ChannelCreateEvent | GuildMessageCreateEvent | ThreadCreateEvent,
    routes: list[NotificationRoute],
    bots: Mapping[str, Bot],
) -> None:
    candidates = [
        route for route in routes if str(route.discord_bot_id) == bot.self_id and route.guild_id == event.guild_id
    ]
    if not candidates:
        return

    if isinstance(event, ChannelCreateEvent):
        if event.type != ChannelType.GUILD_TEXT or not isinstance(event.name, str):
            return
        for route in candidates:
            if route.ticket_category_id is not None and event.parent_id == route.ticket_category_id:
                if not event.name.startswith(route.ticket_prefix):
                    continue
                text = (
                    f"【Discord · 新工单】\n{_text(event.name, 180)}\n"
                    "请有权限的维护人员在 Discord 处理。\n"
                    f"https://discord.com/channels/{route.guild_id}/{event.id}"
                )
                await _send_notification(f"ticket:{route.guild_id}:{event.id}", text, route, bots)
        return

    starter: MessageGet | None = None
    if isinstance(event, ThreadCreateEvent):
        if event.newly_created is not True:
            return
        channel = event
    else:
        # A forum starter has the same ID as its thread.
        if event.id != event.channel_id:
            return
        try:
            channel = await bot.get_channel(channel_id=event.channel_id)
        except Exception as exc:
            logger.warning("Bridge could not resolve Discord forum starter channel: {}", type(exc).__name__)
            return
        starter = event

    parent_id = channel.parent_id
    if channel.type != ChannelType.PUBLIC_THREAD or not isinstance(parent_id, int):
        return
    forum_routes = [route for route in candidates if parent_id in route.forum_channels]
    if not forum_routes:
        return

    if starter is None:
        # Discord can announce the new thread before its starter is available over REST.
        await asyncio.sleep(0.5)
        try:
            starter = await bot.get_channel_message(channel_id=channel.id, message_id=channel.id)
        except Exception as exc:
            logger.warning("Bridge could not read Discord forum starter: {}", type(exc).__name__)

    for route in forum_routes:
        text = _forum_summary(channel, starter, route.forum_channels[parent_id], route.guild_id)
        await _send_notification(f"forum:{route.guild_id}:{channel.id}", text, route, bots)
