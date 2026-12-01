from .config import CategoryRoute, Route
from .models import BridgeMessageLink
from .replies import qq_reply_id

from nonebot import get_bots, logger
from nonebot.adapters.discord import (
    Bot as DiscordBot,
    GuildMessageCreateEvent,
)
from nonebot.adapters.discord.api import ChannelType
from nonebot.adapters.onebot.v11 import (
    Bot as QQBot,
    GroupMessageEvent,
)
from nonebot_plugin_orm import get_session
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError


def qq_routes(bot: QQBot, event: GroupMessageEvent, routes: list[Route]) -> list[Route]:
    if str(event.user_id) == bot.self_id:
        return []
    return [route for route in routes if str(route.qq_bot_id) == bot.self_id and route.qq_group_id == event.group_id]


def discord_routes(bot: DiscordBot, event: GuildMessageCreateEvent, routes: list[Route]) -> list[Route]:
    return [
        route
        for route in routes
        if str(route.discord_bot_id) == bot.self_id and route.discord_channel_id == event.channel_id
    ]


async def qq_reply_routes(
    bot: QQBot, event: GroupMessageEvent, ordinary: list[Route], categories: list[CategoryRoute]
) -> list[Route] | None:
    """Return None for a local quote, or routes for the original Discord message."""
    reply_id = qq_reply_id(event)
    if reply_id is None:
        return None
    categories = [
        route for route in categories if str(route.qq_bot_id) == bot.self_id and route.qq_group_id == event.group_id
    ]
    if not ordinary and not categories:
        return None
    try:
        async with get_session() as session:
            link = await session.scalar(
                select(BridgeMessageLink)
                .where(
                    BridgeMessageLink.qq_bot_id == int(bot.self_id),
                    BridgeMessageLink.qq_group_id == event.group_id,
                    BridgeMessageLink.qq_message_id == reply_id,
                    BridgeMessageLink.from_qq.is_(False),
                )
                .order_by(BridgeMessageLink.id.desc())
                .limit(1)
            )
    except SQLAlchemyError as exc:
        logger.warning("Bridge could not read QQ reply destination: {}", type(exc).__name__)
        return []
    if link is None:
        return None

    for route in ordinary:
        if (route.discord_bot_id, route.discord_channel_id) == (link.discord_bot_id, link.discord_channel_id):
            return [route.model_copy(update={"qq_to_discord": True})]
    target = get_bots().get(str(link.discord_bot_id))
    if not categories or not isinstance(target, DiscordBot):
        return []
    resolved = await category_routes(target, link.discord_channel_id, categories)
    return [route.model_copy(update={"qq_to_discord": True}) for route in resolved]


async def category_routes(
    bot: DiscordBot, channel_id: int, routes: list[CategoryRoute], *, guild_id: int | None = None
) -> list[Route]:
    candidates = [
        route
        for route in routes
        if str(route.discord_bot_id) == bot.self_id and (guild_id is None or route.guild_id == guild_id)
    ]
    if not candidates:
        return []

    try:
        channel = await bot.get_channel(channel_id=channel_id)
        if channel.type in (ChannelType.ANNOUNCEMENT_THREAD, ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD):
            if not isinstance(channel.parent_id, int):
                return []
            channel = await bot.get_channel(channel_id=channel.parent_id)
    except Exception as exc:
        logger.warning("Bridge could not resolve Discord category: {}", type(exc).__name__)
        return []

    destinations = {
        (route.qq_bot_id, route.qq_group_id): Route(
            qq_bot_id=route.qq_bot_id,
            qq_group_id=route.qq_group_id,
            discord_bot_id=route.discord_bot_id,
            discord_channel_id=channel_id,
            qq_to_discord=False,
        )
        for route in candidates
        if channel.guild_id == route.guild_id and channel.parent_id == route.category_id
    }
    return list(destinations.values())
