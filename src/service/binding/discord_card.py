import json
import re
from typing import cast

from .discord_adapter import IS_COMPONENTS_V2

from nonebot.adapters.discord import (
    Adapter as DiscordAdapter,
    Bot as DiscordBot,
)
from nonebot.adapters.discord.api import AllowedMention, File, MessageReference
from nonebot.adapters.discord.exception import ActionFailed
from nonebot.adapters.discord.utils import decompress_data
from nonebot.drivers import Request


async def send_discord_card(
    bot: DiscordBot,
    *,
    channel_id: int,
    name: str,
    avatar_url: str,
    body: str,
    files: list[File] | None,
    allowed_mentions: AllowedMention,
    message_reference: MessageReference | None,
) -> int:
    escaped_name = re.sub(r"([\\`*_~|\[\]])", r"\\\1", name)
    components: list[dict[str, object]] = [
        {
            "type": 9,
            "components": [{"type": 10, "content": f"**{escaped_name}**"}],
            "accessory": {"type": 11, "media": {"url": avatar_url}},
        }
    ]
    if body:
        components.append({"type": 10, "content": body})

    # Media references address filenames, so repeated QQ faces need distinct upload names.
    uploads = [(f"{index}-{file.filename}", file) for index, file in enumerate(files or ())]
    if uploads:
        components.append(
            {
                "type": 12,
                "items": [{"media": {"url": f"attachment://{filename}"}} for filename, _ in uploads],
            }
        )

    mentions = allowed_mentions.model_dump(mode="json")
    mentions["users"] = [str(user) for user in allowed_mentions.users]
    mentions["roles"] = [str(role) for role in allowed_mentions.roles]
    payload: dict[str, object] = {
        "flags": IS_COMPONENTS_V2,
        "components": [{"type": 17, "accent_color": 0x2DA44E, "components": components}],
        "allowed_mentions": mentions,
    }
    if message_reference is not None:
        reference = message_reference.model_dump(mode="json", exclude_unset=True)
        for key in ("message_id", "channel_id", "guild_id"):
            if key in reference:
                reference[key] = str(reference[key])
        payload["message_reference"] = reference
    if uploads:
        payload["attachments"] = [{"id": index, "filename": filename} for index, (filename, _) in enumerate(uploads)]

    adapter = cast(DiscordAdapter, bot.adapter)
    # This endpoint needs raw JSON until the Discord adapter can decode Components V2.
    response = await adapter.request(
        Request(
            "POST",
            adapter.base_url / f"channels/{channel_id}/messages",
            headers={"Authorization": adapter.get_authorization(bot.bot_info)},
            timeout=adapter.discord_config.discord_api_timeout,
            proxy=adapter.discord_config.discord_proxy,
            json=None if uploads else payload,
            files=(
                [
                    ("payload_json", (None, json.dumps(payload).encode(), "application/json")),
                    *((f"files[{index}]", (filename, file.content)) for index, (filename, file) in enumerate(uploads)),
                ]
                if uploads
                else None
            ),
        )
    )
    if not 200 <= response.status_code < 300:
        raise ActionFailed(response)
    if not response.content:
        raise ValueError("Discord did not return the created card")
    return int(json.loads(decompress_data(response.content, compress=adapter.discord_config.discord_compress))["id"])
