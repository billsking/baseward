"""Admin TOTP enrollment, verification, and sign-in device history.

The password step is handled in ``app.security.admin_auth``; this module owns the
second factor and the fingerprint/IP records used to decide when it is required.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request
from starlette.responses import Response

from app.clock import utcnow
from app.db.models import AdminLoginEvent, AdminUser
from app.errors import CryptoError, ValidationError
from app.security.crypto import decrypt_secret, encrypt_secret, verify_password
from app.security.totp import (
    generate_recovery_codes,
    generate_secret,
    hash_recovery_code,
    provisioning_uri,
    verify_totp,
)

logger = logging.getLogger(__name__)

MFA_PENDING_COOKIE = "gw_admin_mfa"
MFA_PENDING_MAX_AGE = 300
MFA_PENDING_SALT = "dbgw-admin-mfa-pending"
MFA_CODES_COOKIE = "gw_admin_mfa_codes"
MFA_CODES_MAX_AGE = 300
MFA_CODES_SALT = "dbgw-admin-mfa-codes"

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


def _clear_mfa(admin: AdminUser) -> None:
    admin.totp_secret_cipher = None
    admin.totp_confirmed_at = None
    admin.totp_last_counter = None
    admin.mfa_recovery_hashes = None


@dataclass(frozen=True)
class PendingMfa:
    admin_id: int
    username: str
    fingerprint: str
    client_ip: str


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
    return PendingMfa(
        admin_id=admin_id,
        username=username,
        fingerprint=fingerprint,
        client_ip=client_ip,
    )


def clear_pending_cookie(response: Response) -> None:
    response.delete_cookie(MFA_PENDING_COOKIE, path="/admin")


def set_codes_cookie(response: Response, codes: list[str], services) -> None:
    """Hand freshly issued recovery codes to the one-time display page."""
    token = URLSafeTimedSerializer(services.session_key, salt=MFA_CODES_SALT).dumps(
        {"codes": codes}
    )
    response.set_cookie(
        MFA_CODES_COOKIE,
        token,
        max_age=MFA_CODES_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/admin",
        secure=services.settings.cookie_secure,
    )


def read_codes_cookie(request: Request, services) -> list[str] | None:
    token = request.cookies.get(MFA_CODES_COOKIE)
    if not token:
        return None
    try:
        payload = URLSafeTimedSerializer(services.session_key, salt=MFA_CODES_SALT).loads(
            token, max_age=MFA_CODES_MAX_AGE
        )
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict):
        return None
    codes = payload.get("codes")
    if not isinstance(codes, list):
        return None
    return [code for code in codes if isinstance(code, str)]


def clear_codes_cookie(response: Response) -> None:
    response.delete_cookie(MFA_CODES_COOKIE, path="/admin")


async def record_login_event(
    services,
    admin_id: int,
    client_ip: str,
    fingerprint: str,
    user_agent: str,
    status: str,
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
                    created_at=utcnow(),
                )
            )
            await db.commit()
    except SQLAlchemyError:
        logger.warning("记录管理员登录设备失败 admin_id=%s", admin_id, exc_info=True)


async def is_known_device(
    services, admin_id: int, fingerprint: str, client_ip: str
) -> bool:
    """True when this account already signed in successfully from the same fingerprint and IP.

    A lookup failure is treated as unknown so the stricter path (MFA challenge) wins.
    """
    try:
        async with services.session_factory() as db:
            found = await db.scalar(
                select(AdminLoginEvent.id)
                .where(
                    AdminLoginEvent.admin_id == admin_id,
                    AdminLoginEvent.fingerprint == fingerprint,
                    AdminLoginEvent.client_ip == client_ip,
                    AdminLoginEvent.status == LOGIN_STATUS_SUCCESS,
                )
                .limit(1)
            )
    except SQLAlchemyError:
        logger.warning("查询管理员登录设备失败 admin_id=%s", admin_id, exc_info=True)
        return False
    return found is not None


async def verify_second_factor(services, admin_id: int, code: str) -> bool:
    """Accept a TOTP code or an unused recovery code; persist the consumed step/digest."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None or not mfa_enabled(admin):
            return False
        secret = _decrypt_admin_secret(admin, services)
        if secret:
            counter = verify_totp(secret, code)
            if counter is not None and counter > (admin.totp_last_counter or 0):
                admin.totp_last_counter = counter
                await db.commit()
                return True
        hashes = _recovery_hashes(admin)
        digest = hash_recovery_code(code)
        if digest in hashes:
            hashes.remove(digest)
            admin.mfa_recovery_hashes = json.dumps(hashes) if hashes else None
            await db.commit()
            return True
        return False


async def start_binding(services, admin_id: int) -> tuple[str, str]:
    """Create a pending secret and return (secret, provisioning URI)."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if mfa_enabled(admin):
            raise ValidationError("当前账号已绑定认证器，请先关闭再重新绑定")
        secret = generate_secret()
        admin.totp_secret_cipher = encrypt_secret(secret, services.mfa_key)
        admin.totp_confirmed_at = None
        admin.totp_last_counter = None
        admin.mfa_recovery_hashes = None
        admin.updated_at = utcnow()
        await db.commit()
        return secret, provisioning_uri(secret, admin.username)


async def pending_binding(services, admin_id: int) -> tuple[str, str] | None:
    """The in-progress secret and URI, or None when no binding is pending."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None or mfa_enabled(admin):
            return None
        secret = _decrypt_admin_secret(admin, services)
        if secret is None:
            return None
        return secret, provisioning_uri(secret, admin.username)


async def confirm_binding(services, admin_id: int, code: str) -> list[str]:
    """Validate the first code, enable MFA, and return fresh recovery codes."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if mfa_enabled(admin):
            raise ValidationError("当前账号已绑定认证器，请先关闭再重新绑定")
        secret = _decrypt_admin_secret(admin, services)
        if secret is None:
            raise ValidationError("认证器绑定尚未开始，请重新发起绑定")
        counter = verify_totp(secret, code)
        if counter is None:
            raise ValidationError("验证码不正确")
        codes = generate_recovery_codes()
        admin.totp_confirmed_at = utcnow()
        admin.totp_last_counter = counter
        admin.mfa_recovery_hashes = json.dumps([hash_recovery_code(item) for item in codes])
        admin.updated_at = utcnow()
        await db.commit()
        return codes


async def regenerate_recovery_codes(services, admin_id: int, password: str) -> list[str]:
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
        admin.mfa_recovery_hashes = json.dumps([hash_recovery_code(item) for item in codes])
        admin.updated_at = utcnow()
        await db.commit()
        return codes


async def disable_mfa(services, admin_id: int, password: str, code: str) -> None:
    """Turn MFA off after verifying both the password and a current code."""
    async with services.session_factory() as db:
        admin = await db.get(AdminUser, admin_id)
        if admin is None:
            raise ValidationError("管理员不存在")
        if not verify_password(password or "", admin.password_hash):
            raise ValidationError("当前密码不正确")
        if not mfa_enabled(admin):
            return
        if not await _consume_code_in_session(admin, code, services):
            raise ValidationError("验证码不正确")
        _clear_mfa(admin)
        admin.updated_at = utcnow()
        await db.commit()


async def _consume_code_in_session(admin: AdminUser, code: str, services) -> bool:
    secret = _decrypt_admin_secret(admin, services)
    if secret:
        counter = verify_totp(secret, code)
        if counter is not None and counter > (admin.totp_last_counter or 0):
            admin.totp_last_counter = counter
            return True
    hashes = _recovery_hashes(admin)
    digest = hash_recovery_code(code)
    if digest in hashes:
        hashes.remove(digest)
        admin.mfa_recovery_hashes = json.dumps(hashes) if hashes else None
        return True
    return False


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
