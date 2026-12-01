import json

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    qq_bot_id: PositiveInt
    qq_group_id: PositiveInt
    discord_bot_id: PositiveInt
    discord_channel_id: PositiveInt
    qq_to_discord: bool = True
    maintainer_channel_id: PositiveInt | None = None


class NotificationRoute(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    discord_bot_id: PositiveInt
    guild_id: PositiveInt
    qq_bot_id: PositiveInt
    qq_group_id: PositiveInt
    forum_channels: dict[PositiveInt, str] = Field(default_factory=dict)
    ticket_category_id: PositiveInt | None = None
    ticket_prefix: str = Field(default="ticket-", min_length=1)


class CategoryRoute(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    discord_bot_id: PositiveInt
    guild_id: PositiveInt
    category_id: PositiveInt
    qq_bot_id: PositiveInt
    qq_group_id: PositiveInt


class Config(BaseModel):
    bridge_routes: list[Route] = Field(default_factory=list)
    bridge_notifications: list[NotificationRoute] = Field(default_factory=list)
    bridge_categories: list[CategoryRoute] = Field(default_factory=list)

    @field_validator("bridge_routes", "bridge_notifications", "bridge_categories", mode="before")
    @classmethod
    def parse_routes(cls, value: object) -> object:
        return json.loads(value) if isinstance(value, str) else value
