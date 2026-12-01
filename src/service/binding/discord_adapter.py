import json
import re
from typing import override
import zlib

from nonebot.adapters.discord import Adapter
from nonebot.adapters.discord.event import Event, EventType
from nonebot.adapters.discord.payload import Dispatch
from nonebot.adapters.discord.utils import decompress_data
from nonebot.drivers import Request, Response

IS_COMPONENTS_V2 = 1 << 15
_MESSAGE_PATH = re.compile(r"/api/v[0-9]+/channels/[0-9]+/messages(?P<message_id>/[0-9]+)?")


def _compatible_message(message: dict[str, object], *, strip_components: bool = True) -> dict[str, object]:
    flags = message.get("flags")
    if strip_components and isinstance(flags, int) and flags & IS_COMPONENTS_V2 and "components" in message:
        message = {key: value for key, value in message.items() if key != "components"}
    referenced = message.get("referenced_message")
    if isinstance(referenced, dict):
        compatible = _compatible_message(referenced)
        if compatible is not referenced:
            message = {**message, "referenced_message": compatible}
    return message


class BridgeDiscordAdapter(Adapter):
    @classmethod
    @override
    def payload_to_event(cls, payload: Dispatch) -> Event:
        if payload.type in (EventType.MESSAGE_CREATE, EventType.MESSAGE_UPDATE):
            message = _compatible_message(payload.data)
            if message is not payload.data:
                payload = payload.model_copy(update={"data": message})
        return super().payload_to_event(payload)

    @override
    async def request(self, setup: Request) -> Response:
        response = await super().request(setup)
        if setup.url.host != self.base_url.host:
            return response
        path = _MESSAGE_PATH.fullmatch(setup.url.path)
        if path is None or response.status_code not in (200, 201) or not response.content:
            return response

        has_message_id = path["message_id"] is not None
        is_get = setup.method == "GET" and has_message_id
        is_edit = setup.method == "PATCH" and has_message_id
        is_create = setup.method == "POST" and not has_message_id
        if not (is_get or is_edit or is_create):
            return response

        compress = self.discord_config.discord_compress
        content = decompress_data(response.content, compress=compress)
        if isinstance(content, bytes):
            content = content.decode()
        if '"components"' not in content or (not is_get and '"referenced_message"' not in content):
            return response

        message = json.loads(content)
        if isinstance(message, dict):
            # Create/edit can echo a V2 reply target. Keep the raw sender's own card intact.
            compatible = _compatible_message(message, strip_components=is_get)
            if compatible is not message:
                encoded = json.dumps(compatible).encode()
                response.content = zlib.compress(encoded) if compress else encoded
        return response
