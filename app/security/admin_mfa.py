"""Admin TOTP enrollment, verification, and sign-in device history.

The password step is handled in ``app.security.admin_auth``; this module owns the
second factor and the fingerprint/IP records used to decide when it is required.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from app.clock import utcnow
from app.db.models import AdminLoginEvent, AdminUser
from app.errors import CryptoError, ValidationError
from app.security.crypto import decrypt_secret, derive_key, encrypt_secret, hash_token, verify_password
from app.security.totp import (
    generate_recovery_codes,
    generate_secret,
    hash_recovery_code,
    provisioning_uri,
    verify_totp,
)

if TYPE_CHECKING:
    from app.security.admin_auth import AdminSession

logger = logging.getLogger(__name__)

MFA_PENDING_COOKIE = "gw_admin_mfa"
MFA_PENDING_MAX_AGE = 300
MFA_SETUP_MAX_AGE = timedelta(minutes=5)
MFA_PENDING_SALT = "dbgw-admin-mfa-pending"
MFA_CODES_COOKIE = "gw_admin_mfa_codes"
MFA_CODES_MAX_AGE = 300
DEVICE_COOKIE = "gw_admin_device"
TRUST_DAYS = 30

LOGIN_STATUS_SUCCESS = "success"
LOGIN_STATUS_CHALLENGE = "mfa_challenge"
LOGIN_STATUS_FAILED = "mfa_failed"

# Audit note used when an unbound account signs in from an unknown device.
NOTE_UNBOUND_DEVICE_CHANGE = "MFA_UNBOUND_DEVICE_CHANGE"


def mfa_enabled(admin: AdminUser) -> bool:
    """Only a confirmed binding counts; a pending secret is not yet enforceable."""
    return bool(admin.totp_secret_cipher) and admin.totp_confirmed_at is not None


def _decrypt_admin_secret(admin: AdminUser, services) -> str | None:
    if not admin.totp_secret_cipher:
        return None
    try:
        return decrypt_secret(admin.totp_secret_cipher, services.mfa_key)
    except CryptoError:
        logger.warning("管理员 %s 的 MFA 密钥无法解密，按未绑定处理", admin.username)
        return None


def _recovery_hashes(admin: AdminUser) -> list[str]:
    if not admin.mfa_recovery_hashes:
        return []
    try:
        values = json.loads(admin.mfa_recovery_hashes)
    except ValueError:
        return []
    if not isinstance(values, list):
        return []
    return [item for item in values if isinstance(item, str)]


@dataclass(frozen=True)
class PendingMfa:
    admin_id: int
    username: str
    fingerprint: str
    client_ip: str
    version: int
    binding: str

    def matches(self, admin: AdminUser) -> bool:
        return (
            admin.id == self.admin_id and admin.username == self.username
            and self.version == admin.session_version and mfa_enabled(admin)
            and self.binding == hash_token(admin.totp_secret_cipher)
        )


def _serializer(services) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(services.session_key, salt=MFA_PENDING_SALT)


def set_pending_cookie(
    response: Response,
    admin: AdminUser,
    fingerprint: str,
    client_ip: str,
    services,
) -> None:
    payload = {
        "uid": admin.id,
        "uname": admin.username,
        "fp": fingerprint,
        "ip": client_ip,
        "ver": admin.session_version,
        "binding": hash_token(admin.totp_secret_cipher),
    }
    token = _serializer(services).dumps(payload)
    response.set_cookie(
        MFA_PENDING_COOKIE,
        token,
        max_age=MFA_PENDING_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/admin",
        secure=services.settings.cookie_secure,
    )


def read_pending_cookie(request: Request, services) -> PendingMfa | None:
    token = request.cookies.get(MFA_PENDING_COOKIE)
    if not token:
        return None
    try:
        payload = _serializer(services).loads(token, max_age=MFA_PENDING_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict):
        return None
    admin_id = payload.get("uid")
    username = payload.get("uname")
    fingerprint = payload.get("fp")
    client_ip = payload.get("ip")
    if not isinstance(admin_id, int) or not isinstance(username, str):
        return None
    if not isinstance(fingerprint, str) or not isinstance(client_ip, str):
        return None
    if not isinstance(payload.get("ver"), int) or not isinstance(payload.get("binding"), str):
        return None
    return PendingMfa(
        version=payload["ver"],
        binding=payload["binding"],
        admin_id=admin_id,
        username=username,
        fingerprint=fingerprint,
        client_ip=client_ip,
    )


def clear_pending_cookie(response: Response) -> None:
    response.delete_cookie(MFA_PENDING_COOKIE, path="/admin")


def _display_values(services, codes, display_key):
    if not display_key:
        return dict(mfa_display_hash=None, mfa_display_cipher=None, mfa_display_until=None)
    # The random browser handle and session secret are both needed to decrypt the short-lived copy.
    key = derive_key(services.mfa_key, display_key.encode())
    return dict(
        mfa_display_hash=hash_token(display_key),
        mfa_display_cipher=encrypt_secret(json.dumps(codes), key),
        mfa_display_until=utcnow() + timedelta(seconds=MFA_CODES_MAX_AGE),
    )


def set_codes_cookie(response: Response, handle: str, services) -> None:
    response.set_cookie(
        MFA_CODES_COOKIE, handle, max_age=MFA_CODES_MAX_AGE, httponly=True,
        samesite="strict", path="/admin", secure=services.settings.cookie_secure,
    )


async def take_codes(request: Request, services, session) -> list[str] | None:
    handle = request.cookies.get(MFA_CODES_COOKIE)
    if not handle:
        return None
    display_key = session.csrf + handle
    valid = (
        AdminUser.id == session.admin_id,
        AdminUser.session_version == session.version,
        AdminUser.mfa_display_hash == hash_token(display_key),
        AdminUser.mfa_display_until > utcnow(),
    )
    async with services.session_factory() as db:
        cipher = await db.scalar(select(AdminUser.mfa_display_cipher).where(*valid))
        if not cipher:
            return None
        consumed = await db.execute(
            update(AdminUser).where(*valid).values(**_display_values(services, None, None))
        )
        if consumed.rowcount != 1:
            return None
        await db.commit()
    key = derive_key(services.mfa_key, display_key.encode())
    return json.loads(decrypt_secret(cipher, key))


def clear_codes_cookie(response: Response) -> None:
    response.delete_cookie(MFA_CODES_COOKIE, path="/admin")


async def record_login_event(
    services,
    admin_id: int,
    client_ip: str,
    fingerprint: str,
    user_agent: str,
    status: str,
    trust_hash: str | None = None,
) -> None:
    """Persist one sign-in attempt; history failures never block authentication."""
    try:
        async with services.session_factory() as db:
            db.add(
                AdminLoginEvent(
                    admin_id=admin_id,
                    client_ip=client_ip[:64] or None,
                    fingerprint=fingerprint[:64] or None,
                    user_agent=user_agent[:512] or None,
                    status=status[:16],
                    trust_hash=trust_hash,
                    trust_until=utcnow() + timedelta(days=TRUST_DAYS) if trust_hash else None,
                    created_at=utcnow(),
                )
            )
            await db.commit()
    except SQLAlchemyError:
        logger.warning("记录管理员登录设备失败 admin_id=%s", admin_id, exc_info=True)


def device_hash(admin, handle: str) -> str:
    return hash_token(f"{admin.session_version}:{admin.totp_secret_cipher}:{handle}")


async def revoke_trust(db, admin_id: int, event_id: int | None = None) -> int:
    stmt = update(AdminLoginEvent).where(
        AdminLoginEvent.admin_id == admin_id, AdminLoginEvent.trust_hash.is_not(None)
    )
    if event_id is not None:
        stmt = stmt.where(AdminLoginEvent.id == event_id)
    result = await db.execute(stmt.values(trust_hash=None, trust_until=None))
    return result.rowcount


async def trusted_devices(services, admin_id: int):
    async with services.session_factory() as db:
        return (await db.scalars(
            select(AdminLoginEvent).where(
                AdminLoginEvent.admin_id == admin_id,
                AdminLoginEvent.trust_until > utcnow(),
                AdminLoginEvent.trust_hash.is_not(None),
            ).order_by(AdminLoginEvent.created_at.desc())
        )).all()


async def is_known_device(services, admin, fingerprint, client_ip, handle) -> bool:
    """Only MFA-verified devices can skip a challenge. Unbound logins use history for hints."""
    extra = []
    if mfa_enabled(admin):
        if not handle:
            return False
        extra = [
            AdminLoginEvent.trust_hash == device_hash(admin, handle),
            AdminLoginEvent.trust_until > utcnow(),
        ]
    try:
        async with services.session_factory() as db:
            found = await db.scalar(
                select(AdminLoginEvent.id)
                .where(
                    AdminLoginEvent.admin_id == admin.id,
                    *extra,
                    AdminLoginEvent.fingerprint == fingerprint,
                    AdminLoginEvent.client_ip == client_ip,
                    AdminLoginEvent.status == LOGIN_STATUS_SUCCESS,
                )
                .limit(1)
            )
    except SQLAlchemyError:
        logger.warning("查询管理员登录设备失败 admin_id=%s", admin.id, exc_info=True)
        return False
    return found is not None


async def verify_second_factor(
    services, admin_id: int, code: str, *, pending: PendingMfa | None = None,
) -> bool:
    """Accept a TOTP code or an unused recovery code; persist the consumed step/digest."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None or not mfa_enabled(admin):
            return False
        if pending and not pending.matches(admin):
            return False
        if not await _consume_code_in_session(db, admin, code, services):
            return False
        await db.commit()
        return True


async def start_binding(services, session: AdminSession, password: str) -> tuple[str, str]:
    """Re-check the current password, create a pending secret and return (secret, provisioning URI)."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, session.admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if not verify_password(password or "", admin.password_hash):
            raise ValidationError("当前密码不正确")
        if mfa_enabled(admin):
            raise ValidationError("当前账号已绑定认证器，请先关闭再重新绑定")
        secret = generate_secret()
        now = utcnow()
        owner = hash_token(session.csrf)
        result = await db.execute(
            update(AdminUser)
            .where(
                AdminUser.id == admin.id,
                AdminUser.session_version == session.version,
                AdminUser.totp_secret_cipher == admin.totp_secret_cipher,
                AdminUser.totp_confirmed_at.is_(None),
                or_(
                    AdminUser.totp_setup_owner.is_(None),
                    AdminUser.totp_setup_owner == owner,
                    AdminUser.totp_setup_until <= now,
                ),
            )
            .values(
                totp_secret_cipher=encrypt_secret(secret, services.mfa_key),
                totp_setup_owner=owner,
                totp_setup_until=now + MFA_SETUP_MAX_AGE,
                totp_last_counter=None,
                mfa_recovery_hashes=None,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise ValidationError("认证器绑定状态已变化，请在发起绑定的会话中继续或 5 分钟后重试")
        await db.commit()
        return secret, provisioning_uri(secret, admin.username)


def _owns_setup(admin: AdminUser, session: AdminSession) -> bool:
    return (
        admin.session_version == session.version
        and admin.totp_setup_owner == hash_token(session.csrf)
        and admin.totp_setup_until is not None
        and admin.totp_setup_until > utcnow()
    )


async def pending_binding(services, session: AdminSession) -> tuple[str, str] | None:
    """The in-progress secret and URI, or None when no binding is pending."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, session.admin_id)
        if admin is None or mfa_enabled(admin) or not _owns_setup(admin, session):
            return None
        secret = _decrypt_admin_secret(admin, services)
        if secret is None:
            return None
        return secret, provisioning_uri(secret, admin.username)


async def confirm_binding(
    services, session: AdminSession, code: str, *, display_key: str | None = None,
) -> list[str]:
    """Validate the first code, enable MFA, and return fresh recovery codes."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, session.admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if mfa_enabled(admin):
            raise ValidationError("当前账号已绑定认证器，请先关闭再重新绑定")
        if not _owns_setup(admin, session):
            raise ValidationError("认证器绑定尚未开始，请重新发起绑定")
        secret = _decrypt_admin_secret(admin, services)
        if secret is None:
            raise ValidationError("认证器绑定尚未开始，请重新发起绑定")
        counter = verify_totp(secret, code)
        if counter is None:
            raise ValidationError("验证码不正确")
        codes = generate_recovery_codes()
        now = utcnow()
        result = await db.execute(
            update(AdminUser)
            .where(
                AdminUser.id == admin.id,
                AdminUser.session_version == admin.session_version,
                AdminUser.totp_secret_cipher == admin.totp_secret_cipher,
                AdminUser.totp_confirmed_at.is_(None),
                AdminUser.totp_setup_owner == admin.totp_setup_owner,
                AdminUser.totp_setup_until > now,
            )
            .values(
                totp_confirmed_at=now,
                totp_setup_owner=None,
                totp_setup_until=None,
                session_version=admin.session_version + 1,
                totp_last_counter=counter,
                mfa_recovery_hashes=json.dumps([hash_recovery_code(item) for item in codes]),
                updated_at=now,
                **_display_values(services, codes, display_key),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise ValidationError("认证器绑定尚未开始，请重新发起绑定")
        await revoke_trust(db, session.admin_id)
        await db.commit()
        return codes


async def regenerate_recovery_codes(
    services, admin_id: int, password: str, *, display_key: str | None = None
) -> list[str]:
    """Replace every recovery code after re-checking the account password."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if not verify_password(password or "", admin.password_hash):
            raise ValidationError("当前密码不正确")
        if not mfa_enabled(admin):
            raise ValidationError("尚未绑定认证器")
        codes = generate_recovery_codes()
        result = await db.execute(
            update(AdminUser)
            .where(
                AdminUser.id == admin.id,
                AdminUser.session_version == admin.session_version,
                AdminUser.totp_secret_cipher == admin.totp_secret_cipher,
                AdminUser.totp_confirmed_at.is_not(None),
                AdminUser.mfa_recovery_hashes == admin.mfa_recovery_hashes,
            )
            .values(
                mfa_recovery_hashes=json.dumps([hash_recovery_code(item) for item in codes]),
                updated_at=utcnow(),
                **_display_values(services, codes, display_key),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise ValidationError("认证器或恢复码已更新，请刷新后重试")
        await db.commit()
        return codes


async def disable_mfa(services, admin_id: int, password: str, code: str) -> bool:
    """Turn MFA off after verifying both the password and a current code.

    Returns True when MFA was enabled and has now been disabled; False when it was already off.
    """
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if not verify_password(password or "", admin.password_hash):
            raise ValidationError("当前密码不正确")
        if not mfa_enabled(admin):
            return False
        if not await _consume_code_in_session(db, admin, code, services, disable=True):
            raise ValidationError("验证码不正确")
        await revoke_trust(db, admin_id)
        await db.commit()
        return True


async def _consume_code_in_session(
    db: AsyncSession, admin: AdminUser, code: str, services, *, disable: bool = False
) -> bool:
    """Consume against the current binding atomically, including when disabling MFA."""
    stmt = update(AdminUser).where(
        AdminUser.id == admin.id,
        AdminUser.session_version == admin.session_version,
        AdminUser.totp_secret_cipher == admin.totp_secret_cipher,
        AdminUser.totp_confirmed_at.is_not(None),
    )
    secret = _decrypt_admin_secret(admin, services)
    counter = verify_totp(secret, code) if secret else None
    if counter is not None:
        stmt = stmt.where(or_(
            AdminUser.totp_last_counter.is_(None), AdminUser.totp_last_counter < counter
        )).values(totp_last_counter=counter)
    else:
        hashes = _recovery_hashes(admin)
        digest = hash_recovery_code(code)
        if digest not in hashes:
            return False
        remaining = [item for item in hashes if item != digest]
        # Compare the original JSON to avoid restoring codes consumed or rotated meanwhile.
        stmt = stmt.where(AdminUser.mfa_recovery_hashes == admin.mfa_recovery_hashes).values(
            mfa_recovery_hashes=json.dumps(remaining) if remaining else None
        )
    if disable:
        stmt = stmt.where(AdminUser.password_hash == admin.password_hash).values(
            **_display_values(services, None, None),
            totp_secret_cipher=None,
            totp_confirmed_at=None,
            totp_last_counter=None,
            mfa_recovery_hashes=None,
            session_version=admin.session_version + 1,
            updated_at=utcnow(),
        )
    result = await db.execute(stmt.execution_options(synchronize_session=False))
    return result.rowcount == 1


@dataclass(frozen=True)
class MfaState:
    enabled: bool
    confirmed_at: datetime | None
    recovery_left: int


async def mfa_state(services, admin_id: int) -> MfaState:
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
    if admin is None:
        return MfaState(enabled=False, confirmed_at=None, recovery_left=0)
    return MfaState(
        enabled=mfa_enabled(admin),
        confirmed_at=admin.totp_confirmed_at,
        recovery_left=len(_recovery_hashes(admin)),
    )
