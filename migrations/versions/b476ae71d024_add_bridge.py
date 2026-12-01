"""Persist Discord and OneBot bridge bindings, replies and notification deliveries."""

# ruff: noqa: INP001

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "b476ae71d024"
down_revision: str | Sequence[str] | None = "c91e752ac314"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade(name: str = "") -> None:
    if name:
        return

    op.create_table(
        "bridge_account_binding",
        sa.Column("discord_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("qq_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("discord_id", name=op.f("pk_bridge_account_binding")),
        sa.UniqueConstraint("qq_id", name=op.f("uq_bridge_account_binding_qq_id")),
    )
    op.create_table(
        "bridge_binding_challenge",
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("qq_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_id", sa.BigInteger(), nullable=True),
        sa.Column("discord_username", sa.String(32), nullable=True),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("code_hash", name=op.f("pk_bridge_binding_challenge")),
    )
    op.create_table(
        "bridge_message_link",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("qq_bot_id", sa.BigInteger(), nullable=False),
        sa.Column("qq_group_id", sa.BigInteger(), nullable=False),
        sa.Column("qq_message_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_bot_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_message_id", sa.BigInteger(), nullable=False),
        sa.Column("from_qq", sa.Boolean(), nullable=False),
        sa.Column("author", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bridge_message_link")),
        sa.UniqueConstraint(
            "qq_bot_id",
            "qq_group_id",
            "qq_message_id",
            "discord_bot_id",
            "discord_channel_id",
            "discord_message_id",
            name=op.f("uq_bridge_message_link_qq_bot_id"),
        ),
    )
    op.create_index(
        "ix_bridge_message_link_discord",
        "bridge_message_link",
        ["discord_bot_id", "discord_channel_id", "discord_message_id"],
    )
    op.create_table(
        "bridge_notification_delivery",
        sa.Column("event_key", sa.String(64), nullable=False),
        sa.Column("qq_bot_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("qq_group_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.PrimaryKeyConstraint("event_key", "qq_bot_id", "qq_group_id", name=op.f("pk_bridge_notification_delivery")),
    )


def downgrade(name: str = "") -> None:
    if name:
        return

    op.drop_table("bridge_notification_delivery")
    op.drop_index("ix_bridge_message_link_discord", table_name="bridge_message_link")
    op.drop_table("bridge_message_link")
    op.drop_table("bridge_binding_challenge")
    op.drop_table("bridge_account_binding")
