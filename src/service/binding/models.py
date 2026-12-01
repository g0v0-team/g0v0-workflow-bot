from nonebot_plugin_orm import Model
from sqlalchemy import BigInteger, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column


class BridgeAccountBinding(Model):
    __tablename__ = "bridge_account_binding"
    __bind_key__ = "bridge"

    discord_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    qq_id: Mapped[int] = mapped_column(BigInteger, unique=True)


class BridgeBindingChallenge(Model):
    __tablename__ = "bridge_binding_challenge"
    __bind_key__ = "bridge"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    qq_id: Mapped[int] = mapped_column(BigInteger)
    discord_id: Mapped[int | None] = mapped_column(BigInteger)
    discord_username: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[int] = mapped_column(BigInteger)


class BridgeMessageLink(Model):
    __tablename__ = "bridge_message_link"
    __bind_key__ = "bridge"
    __table_args__ = (
        UniqueConstraint(
            "qq_bot_id",
            "qq_group_id",
            "qq_message_id",
            "discord_bot_id",
            "discord_channel_id",
            "discord_message_id",
        ),
        Index("ix_bridge_message_link_discord", "discord_bot_id", "discord_channel_id", "discord_message_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    qq_bot_id: Mapped[int] = mapped_column(BigInteger)
    qq_group_id: Mapped[int] = mapped_column(BigInteger)
    qq_message_id: Mapped[int] = mapped_column(BigInteger)
    discord_bot_id: Mapped[int] = mapped_column(BigInteger)
    discord_channel_id: Mapped[int] = mapped_column(BigInteger)
    discord_message_id: Mapped[int] = mapped_column(BigInteger)
    from_qq: Mapped[bool] = mapped_column()
    author: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)


class BridgeNotificationDelivery(Model):
    __tablename__ = "bridge_notification_delivery"
    __bind_key__ = "bridge"

    event_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    qq_bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    qq_group_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
