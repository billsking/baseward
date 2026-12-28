"""Multi-admin account management with RBAC safeguards (super_admin only).

Accounts are never hard-deleted from the console: deleting a row would cascade-delete
``admin_login_event`` history. Disabling sets ``enabled = 0`` and bumps ``session_version``
so live cookies die immediately while all login and audit trails stay intact.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clock import utcnow
from app.db.models import AdminUser
from app.errors import NotFound, ValidationError
from app.i18n import t
from app.security.admin_auth import PASSWORD_MIN_LENGTH
from app.security.admin_mfa import revoke_trust
from app.security.admin_rbac import ADMIN_ROLES, ROLE_SUPER_ADMIN
from app.security.crypto import hash_password, verify_password

USERNAME_MAX_LENGTH = 64
_PLACEHOLDER_PASSWORDS = frozenset({"change-this-password"})


def validate_username(username: str) -> str:
    value = (username or "").strip()
    if not 1 <= len(value) <= USERNAME_MAX_LENGTH:
        raise ValidationError(
            t("error.admin.username_length", limit=USERNAME_MAX_LENGTH)
        )
    if any(ord(ch) < 32 for ch in value):
        raise ValidationError(t("error.admin.username_invalid"))
    return value


def validate_password_strength(password: str, *, field_key: str = "error.admin.password_length") -> str:
    value = password or ""
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValidationError(t(field_key, min=PASSWORD_MIN_LENGTH))
    if value.strip().lower() in _PLACEHOLDER_PASSWORDS:
        raise ValidationError(t("error.admin.password_placeholder"))
    return value


def validate_role(role: str) -> str:
    value = (role or "").strip()
    if value not in ADMIN_ROLES:
        raise ValidationError(t("error.admin.role_invalid"))
    return value


async def list_admins(session_factory: async_sessionmaker[AsyncSession]) -> list[AdminUser]:
    async with session_factory() as db:
        rows = (
            await db.scalars(select(AdminUser).order_by(AdminUser.id.asc()))
        ).all()
    return list(rows)


async def _lock_enabled_super_admins(db: AsyncSession) -> list[AdminUser]:
    """Lock enabled super_admin rows (FOR UPDATE on MySQL/PG) to make last-super-admin checks race-safe."""
    result = await db.execute(
        select(AdminUser)
        .where(AdminUser.role == ROLE_SUPER_ADMIN, AdminUser.enabled == 1)
        .with_for_update()
    )
    return list(result.scalars().all())


def _guard_not_self(target: AdminUser, actor_admin_id: int, action_key: str) -> None:
    if target.id == actor_admin_id:
        raise ValidationError(t(action_key))


async def _guard_keeps_super_admin(
    db: AsyncSession, target: AdminUser, *, next_role: str | None = None, next_enabled: bool | None = None
) -> None:
    remaining_role = target.role if next_role is None else next_role
    remaining_enabled = bool(target.enabled) if next_enabled is None else next_enabled
    if target.role == ROLE_SUPER_ADMIN and target.enabled and (
        remaining_role != ROLE_SUPER_ADMIN or not remaining_enabled
    ):
        supers = await _lock_enabled_super_admins(db)
        if len(supers) <= 1:
            raise ValidationError(t("error.admin.last_super_admin"))


async def create_admin(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    username: str,
    password: str,
    role: str,
    actor_username: str,
) -> AdminUser:
    username = validate_username(username)
    password = validate_password_strength(password)
    role = validate_role(role)

    now = utcnow()
    async with session_factory() as db:
        existing = await db.scalar(
            select(AdminUser.id).where(AdminUser.username == username)
        )
        if existing is not None:
            raise ValidationError(t("error.admin.username_taken"))
        row = AdminUser(
            username=username,
            password_hash=hash_password(password),
            role=role,
            enabled=1,
            session_version=0,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise ValidationError(t("error.admin.username_taken")) from exc
        await db.refresh(row)
        return row


async def change_role(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    admin_id: int,
    role: str,
    actor_admin_id: int,
) -> tuple[str, str, bool]:
    """Return (username, diff, changed); bumps session_version on real changes."""
    role = validate_role(role)
    async with session_factory.begin() as db:
        target = await db.get(AdminUser, admin_id)
        if target is None:
            raise NotFound("管理员不存在")
        _guard_not_self(target, actor_admin_id, "error.admin.self_role_change")
        await _guard_keeps_super_admin(db, target, next_role=role)
        before = target.role
        username = target.username
        if before == role:
            return username, "", False
        target.role = role
        target.session_version += 1
        target.updated_at = utcnow()
    return username, f"{username} role: {before} -> {role}", True


async def set_enabled(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    admin_id: int,
    enabled: bool,
    actor_admin_id: int,
) -> tuple[str, str, bool]:
    """Enable or disable an account; returns (username, diff, changed)."""
    async with session_factory.begin() as db:
        target = await db.get(AdminUser, admin_id)
        if target is None:
            raise NotFound("管理员不存在")
        if not enabled:
            _guard_not_self(target, actor_admin_id, "error.admin.self_disable")
        next_enabled = 1 if enabled else 0
        username = target.username
        if target.enabled == next_enabled:
            return username, "", False
        await _guard_keeps_super_admin(db, target, next_enabled=bool(next_enabled))
        before = "enabled" if target.enabled else "disabled"
        after = "enabled" if next_enabled else "disabled"
        target.enabled = next_enabled
        target.session_version += 1
        if not next_enabled:
            await revoke_trust(db, target.id)
            target.mfa_display_hash = None
            target.mfa_display_cipher = None
            target.mfa_display_until = None
        target.updated_at = utcnow()
    return username, f"{username}: {before} -> {after}", True


async def reset_password(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    admin_id: int,
    new_password: str,
) -> tuple[str, bool]:
    """Super-admin password reset: bumps session_version and revokes device trust (keeps TOTP binding).

    Returns (username, changed); a password identical to the current one is rejected.
    """
    new_password = validate_password_strength(new_password)
    new_hash = hash_password(new_password)
    async with session_factory.begin() as db:
        target = await db.get(AdminUser, admin_id)
        if target is None:
            raise NotFound("管理员不存在")
        if verify_password(new_password, target.password_hash):
            raise ValidationError("新密码不能与旧密码相同")
        username = target.username
        target.password_hash = new_hash
        target.session_version += 1
        target.mfa_display_hash = None
        target.mfa_display_cipher = None
        target.mfa_display_until = None
        await revoke_trust(db, target.id)
        target.updated_at = utcnow()
    return username, True
