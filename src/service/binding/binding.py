from hashlib import sha256
from time import time

from .models import BridgeAccountBinding, BridgeBindingChallenge

from sqlalchemy import ColumnElement, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession


def pending_challenges_for(qq_id: int | None, discord_id: int | None, username: str | None) -> ColumnElement[bool]:
    conditions = []
    if qq_id is not None:
        conditions.append(BridgeBindingChallenge.qq_id == qq_id)
    if discord_id is not None:
        conditions.append(BridgeBindingChallenge.discord_id == discord_id)
    if username is not None:
        conditions.append(BridgeBindingChallenge.discord_username == username)
    return or_(*conditions)


async def confirm_binding(
    session: AsyncSession, argument: str, qq_id: int | None, discord_id: int | None, username: str | None
) -> str:
    code_hash = sha256(argument.upper().encode()).hexdigest()
    challenge = BridgeBindingChallenge
    if qq_id is not None:
        owner = (challenge.qq_id == qq_id, challenge.discord_id.is_not(None))
    else:
        owner = (challenge.discord_username == username, challenge.discord_id.is_(None))
    result = await session.execute(
        delete(challenge)
        .where(challenge.code_hash == code_hash, challenge.expires_at > int(time()), *owner)
        .returning(challenge.qq_id, challenge.discord_id)
    )
    pending = result.one_or_none()
    if pending is None:
        return "验证码无效、已过期或已使用。"

    qq_id = pending.qq_id
    discord_id = pending.discord_id if discord_id is None else discord_id
    binding = BridgeAccountBinding
    matches = await session.scalars(
        select(binding).where(or_(binding.qq_id == qq_id, binding.discord_id == discord_id))
    )
    existing = matches.all()
    for account in existing:
        if account.qq_id != qq_id:
            return "该 Discord 账号已绑定其他 QQ 账号，请先解除绑定。"
        if account.discord_id != discord_id:
            return "该 QQ 账号已绑定其他 Discord 账号，请先解除绑定。"
    if not existing:
        session.add(binding(qq_id=qq_id, discord_id=discord_id))
    await session.execute(delete(challenge).where(pending_challenges_for(qq_id, discord_id, username)))
    return f"绑定成功。QQ 账号 {qq_id} 已关联 Discord 用户 {discord_id}。"
