"""Admin MFA: TOTP primitives, device-change challenges, and binding flow."""

from __future__ import annotations

import asyncio
import base64
import re
from datetime import timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from app.clock import utcnow
from app.config import Settings
from app.db.models import AdminLoginEvent, AdminUser, AuditLog
from app.main import create_app
from app.errors import ValidationError
from app.security.admin_auth import COOKIE_NAME, change_password, create_session, serialize_session
from app.security.admin_mfa import (
    MFA_CODES_COOKIE,
    MFA_SETUP_MAX_AGE,
    trusted_devices,
    confirm_binding,
    disable_mfa,
    mfa_state,
    regenerate_recovery_codes,
    start_binding,
    verify_second_factor,
)
from app.security.crypto import encrypt_secret
from app.security.fingerprint import browser_fingerprint
from app.security.totp import (
    generate_recovery_codes,
    generate_secret,
    hash_recovery_code,
    normalize_recovery_code,
    totp_at,
    verify_totp,
)

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")
SECRET_PATTERN = re.compile(r'id="mfa-secret" type="text" value="([A-Z2-7]+)"')
CSRF_PATTERN = re.compile(r'name="_csrf" value="([^"]+)"')
CODE_PATTERN = re.compile(r"\b[A-Z2-7]{5}-[A-Z2-7]{5}\b")


@pytest.fixture(autouse=True)
def clean_db_env(monkeypatch) -> None:
    """Keep the management store on the per-test SQLite file instead of a configured MySQL."""
    for key in (
        "GATEWAY_DB_URL",
        "GATEWAY_DB_HOST",
        "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD",
        "GATEWAY_DB_PATH",
        "GATEWAY_ADMIN_MFA_MODE",
    ):
        monkeypatch.delenv(key, raising=False)


def base_settings(tmp_path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "master_key": MASTER_KEY,
        "admin_user": "admin",
        "admin_password": "admin-test-123",
        "db_path": str(tmp_path / "gateway.db"),
        "log_level": "WARNING",
        "admin_login_max_attempts": 5,
        "admin_login_window_seconds": 300,
        "admin_login_lock_seconds": 60,
    }
    values.update(overrides)
    return Settings(**values)


# ---------- Primitives ----------


def test_totp_roundtrip_and_window() -> None:
    secret = generate_secret()
    now = 1_700_000_000
    code = totp_at(secret, now)
    assert len(code) == 6 and code.isdigit()
    assert verify_totp(secret, code, now) is not None
    # One step of clock drift is accepted, two steps are not.
    assert verify_totp(secret, code, now + 30) is not None
    assert verify_totp(secret, code, now + 60) is None
    assert verify_totp(secret, "000000" if code != "000000" else "111111", now) is None


def test_recovery_codes_are_normalized_and_hashed() -> None:
    codes = generate_recovery_codes()
    assert len(codes) == 8
    raw = codes[0].replace("-", "").lower()
    assert normalize_recovery_code(codes[0]) == raw.upper()
    assert hash_recovery_code(codes[0]) == hash_recovery_code(raw)


def test_admin_mfa_mode_is_validated() -> None:
    with pytest.raises(PydanticValidationError):
        Settings(_env_file=None, master_key=MASTER_KEY, admin_mfa_mode="sometimes")


def test_fingerprint_is_stable_for_same_headers() -> None:
    scope = {
        "type": "http",
        "headers": [
            (b"user-agent", b"Browser/1.0"),
            (b"accept-language", b"zh-CN"),
            (b"accept-encoding", b"gzip"),
        ],
    }
    from starlette.requests import Request

    first = browser_fingerprint(Request(scope))
    second = browser_fingerprint(Request(dict(scope)))
    assert first == second
    other = Request(
        {"type": "http", "headers": [(b"user-agent", b"Browser/2.0")]}
    )
    assert browser_fingerprint(other) != first


# ---------- App flow helpers ----------


async def _client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(
        transport=transport, base_url="http://test", follow_redirects=False
    )


async def _bind_mfa(app, secret: str, *, recovery_codes: list[str] | None = None) -> None:
    async with app.state.services.session_factory() as db:
        admin = await db.scalar(select(AdminUser))
        assert admin is not None
        admin.totp_secret_cipher = encrypt_secret(secret, app.state.services.mfa_key)
        admin.totp_confirmed_at = utcnow()
        admin.totp_last_counter = None
        if recovery_codes is not None:
            import json

            admin.mfa_recovery_hashes = json.dumps(
                [hash_recovery_code(code) for code in recovery_codes]
            )
        await db.commit()


async def test_device_change_requires_totp_then_trusts_the_device(tmp_path, create_sqlite_app) -> None:
    secret = generate_secret()
    app = create_sqlite_app(base_settings(tmp_path))
    async with LifespanManager(app):
        await _bind_mfa(app, secret)
        async with await _client(app) as client:
            first = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert first.status_code == 303
            assert first.headers["location"] == "/admin/login/mfa"

            page = await client.get("/admin/login/mfa")
            assert page.status_code == 200

            wrong = await client.post("/admin/login/mfa", data={"code": "000000"})
            assert wrong.status_code == 401

            ok = await client.post("/admin/login/mfa", data={"code": totp_at(secret)})
            assert ok.status_code == 302
            assert ok.headers["location"] == "/admin"

            # The same browser and IP are now a known device, so change mode skips the challenge.
            second = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert second.status_code == 302
            assert second.headers["location"] == "/admin"

            # A different browser profile is new and must pass the second factor again.
            third = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
                headers={"user-agent": "AnotherBrowser/9.9"},
            )
            assert third.status_code == 303
            assert third.headers["location"] == "/admin/login/mfa"

        async with app.state.services.session_factory() as session:
            events = (
                await session.scalars(
                    select(AdminLoginEvent).order_by(AdminLoginEvent.id)
                )
            ).all()
            audit = (
                await session.scalars(
                    select(AuditLog).where(AuditLog.event_type == "admin_login")
                )
            ).all()
    assert [event.status for event in events] == [
        "mfa_challenge",
        "mfa_failed",
        "success",
        "success",
        "mfa_challenge",
    ]
    assert all(event.fingerprint for event in events)
    assert [row.status for row in audit] == ["denied", "success", "success"]


async def test_recovery_code_works_once(tmp_path) -> None:
    secret = generate_secret()
    recovery = generate_recovery_codes()
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app):
        await _bind_mfa(app, secret, recovery_codes=recovery)
        async with await _client(app) as client:
            challenge = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert challenge.status_code == 303
            ok = await client.post("/admin/login/mfa", data={"code": recovery[0]})
            assert ok.status_code == 302

        # Replaying the consumed recovery code is rejected.
        services = app.state.services
        async with services.session_factory() as session:
            admin = await session.scalar(select(AdminUser))
        assert await verify_second_factor(services, admin.id, recovery[0]) is False


async def _race_admin_updates(monkeypatch, *operations):
    """Both transactions must read the same snapshot before either can write."""
    barrier = asyncio.Barrier(len(operations))
    original = AsyncSession.get

    async def synchronized_get(db, entity, *args, **kwargs):
        row = await original(db, entity, *args, **kwargs)
        if entity is AdminUser:
            await barrier.wait()
        return row

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "get", synchronized_get)
        async with asyncio.timeout(10):
            return await asyncio.gather(*operations, return_exceptions=True)


@pytest.mark.parametrize("use_recovery", [False, True])
async def test_concurrent_verification_consumes_code_once(tmp_path, monkeypatch, use_recovery):
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        secret = generate_secret()
        recovery = generate_recovery_codes()
        await _bind_mfa(app, secret, recovery_codes=recovery)
        async with services.session_factory() as db:
            uid = await db.scalar(select(AdminUser.id))
        code = recovery[0] if use_recovery else totp_at(secret)
        results = await _race_admin_updates(
            monkeypatch,
            verify_second_factor(services, uid, code),
            verify_second_factor(services, uid, code),
        )
        assert results in ([True, False], [False, True])
        assert not await verify_second_factor(services, uid, code)
        assert (await mfa_state(services, uid)).recovery_left == len(recovery) - int(use_recovery)
        assert await verify_second_factor(services, uid, recovery[1])


async def test_disable_cannot_reuse_consumed_code(tmp_path):
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        codes = generate_recovery_codes()
        await _bind_mfa(app, generate_secret(), recovery_codes=codes)
        async with services.session_factory() as db:
            uid = await db.scalar(select(AdminUser.id))
        assert await verify_second_factor(services, uid, codes[0])
        with pytest.raises(ValidationError):
            await disable_mfa(services, uid, "admin-test-123", codes[0])
        assert (await mfa_state(services, uid)).enabled
        await disable_mfa(services, uid, "admin-test-123", codes[1])
        assert not (await mfa_state(services, uid)).enabled
        assert not await verify_second_factor(services, uid, codes[2])


async def test_concurrent_binding_issues_one_set_of_codes(tmp_path, monkeypatch):
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        async with services.session_factory() as db:
            admin = await db.scalar(select(AdminUser))
        uid = admin.id
        session = create_session(Response(), admin, services)
        secret, _ = await start_binding(services, session, "admin-test-123")
        code = totp_at(secret)
        results = await _race_admin_updates(
            monkeypatch, confirm_binding(services, session, code), confirm_binding(services, session, code)
        )
        assert sum(isinstance(result, ValidationError) for result in results) == 1
        codes, = [result for result in results if isinstance(result, list)]
        assert not await verify_second_factor(services, uid, code)
        assert await verify_second_factor(services, uid, codes[0])


async def test_always_mode_challenges_every_sign_in(tmp_path) -> None:
    secret = generate_secret()
    app = create_app(base_settings(tmp_path, admin_mfa_mode="always"))
    async with LifespanManager(app):
        await _bind_mfa(app, secret)
        async with await _client(app) as client:
            first = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert first.status_code == 303
            assert (
                await client.post(
                    "/admin/login/mfa", data={"code": totp_at(secret)}
                )
            ).status_code == 302
            second = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert second.status_code == 303
            assert second.headers["location"] == "/admin/login/mfa"


async def test_unbound_account_change_is_allowed_with_audit_note(tmp_path, create_sqlite_app) -> None:
    app = create_sqlite_app(base_settings(tmp_path))
    async with LifespanManager(app):
        async with await _client(app) as client:
            first = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert first.status_code == 302
            assert first.headers["location"] == "/admin?msg=unbound_device_change"

            second = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert second.status_code == 302
            assert second.headers["location"] == "/admin"

        async with app.state.services.session_factory() as session:
            rows = (
                await session.scalars(
                    select(AuditLog)
                    .where(AuditLog.event_type == "admin_login")
                    .order_by(AuditLog.id)
                )
            ).all()
    assert [row.status for row in rows] == ["success", "success"]
    assert [row.deny_reason for row in rows] == [
        "MFA_UNBOUND_DEVICE_CHANGE",
        None,
    ]


async def test_pending_binding_is_private_and_expires(tmp_path, monkeypatch):
    app = create_app(base_settings(tmp_path))
    setup = "/admin/settings/mfa/setup"
    confirm = "/admin/settings/mfa/confirm"
    async with LifespanManager(app), await _client(app) as owner, await _client(app) as other:
        async def sign_in(client):
            await client.post("/admin/login", data={"username": "admin", "password": "admin-test-123"})
            return CSRF_PATTERN.search((await client.get("/admin/settings")).text).group(1)

        csrf = await sign_in(owner)
        other_csrf = await sign_in(other)
        setup_form = {"_csrf": csrf, "password": "admin-test-123"}
        other_form = {"_csrf": other_csrf, "password": "admin-test-123"}
        assert (await owner.post(setup, data=setup_form)).status_code == 303
        secret = SECRET_PATTERN.search((await owner.get(setup)).text).group(1)
        assert (await other.get(setup)).status_code == 302
        assert (await other.post(setup, data=other_form)).status_code == 400
        denied = await other.post(confirm, data={"_csrf": other_csrf, "code": totp_at(secret)})
        assert denied.headers["location"].endswith("msg=mfa_setup_missing")
        assert secret in (await owner.get(setup)).text

        later = utcnow() + MFA_SETUP_MAX_AGE + timedelta(seconds=1)
        monkeypatch.setattr("app.security.admin_mfa.utcnow", lambda: later)
        assert (await owner.get(setup)).status_code == 302
        expired = await owner.post(confirm, data={"_csrf": csrf, "code": totp_at(secret)})
        assert expired.headers["location"].endswith("msg=mfa_setup_missing")
        assert (await other.post(setup, data=other_form)).status_code == 303
        assert SECRET_PATTERN.search((await other.get(setup)).text).group(1) != secret
        services = app.state.services
        await services.audit.cleanup_once(later + MFA_SETUP_MAX_AGE)
        async with services.session_factory() as db:
            admin = await db.scalar(select(AdminUser))
            assert admin.totp_secret_cipher is None
            assert admin.totp_setup_owner is None and admin.totp_setup_until is None


async def test_binding_flow_issues_recovery_codes(tmp_path, create_sqlite_app) -> None:
    app = create_sqlite_app(base_settings(tmp_path))
    async with LifespanManager(app):
        async with await _client(app) as client:
            login = await client.post(
                "/admin/login",
                data={"username": "admin", "password": "admin-test-123"},
            )
            assert login.status_code == 302

            settings_page = await client.get("/admin/settings")
            csrf = CSRF_PATTERN.search(settings_page.text).group(1)

            setup = await client.post(
                "/admin/settings/mfa/setup",
                data={"_csrf": csrf, "password": "admin-test-123"},
            )
            assert setup.status_code == 303
            assert setup.headers["location"] == "/admin/settings/mfa/setup"

            page = await client.get("/admin/settings/mfa/setup")
            secret = SECRET_PATTERN.search(page.text).group(1)
            # The binding page offers a scannable QR code before the manual fallback.
            assert "<svg" in page.text
            assert "otpauth://totp/" in page.text

            old_cookie = client.cookies[COOKIE_NAME]
            confirmed = await client.post(
                "/admin/settings/mfa/confirm",
                data={"_csrf": csrf, "code": totp_at(secret)},
            )
            assert confirmed.status_code == 303
            assert confirmed.headers["location"].startswith(
                "/admin/settings/mfa/codes"
            )

            async with await _client(app) as stale:
                stale.cookies.set(COOKIE_NAME, old_cookie, path="/admin")
                assert (await stale.get("/admin/settings")).status_code == 401
                assert (await stale.get("/admin/login")).status_code == 200
                login = await stale.post(
                    "/admin/login", data={"username": "admin", "password": "admin-test-123"}
                )
                assert login.status_code == 303
                assert (await stale.get("/admin/login/mfa")).status_code == 200
            assert (await client.get("/admin/settings")).status_code == 200

            handle = client.cookies[MFA_CODES_COOKIE]
            assert len(handle) == 43
            # A different valid session of the same administrator cannot redeem the handle.
            async with await _client(app) as other:
                async with app.state.services.session_factory() as db:
                    bound = await db.scalar(select(AdminUser))
                other_session = create_session(Response(), bound, app.state.services)
                other.cookies.set(COOKIE_NAME, serialize_session(other_session, app.state.services))
                other.cookies.set(MFA_CODES_COOKIE, handle)
                assert (await other.get("/admin/settings/mfa/codes")).status_code == 302
            codes_page = await client.get("/admin/settings/mfa/codes")
            assert codes_page.status_code == 200
            assert len(CODE_PATTERN.findall(codes_page.text)) == 8

            # The codes page is one-time; reloading sends the admin back to settings.
            client.cookies.set(MFA_CODES_COOKIE, handle)
            again = await client.get("/admin/settings/mfa/codes")
            assert again.status_code == 302

        async with app.state.services.session_factory() as session:
            admin = await session.scalar(select(AdminUser))
    assert admin.totp_confirmed_at is not None
    assert admin.totp_setup_owner is None and admin.totp_setup_until is None
    assert admin.mfa_recovery_hashes

    assert admin.mfa_display_hash is None and admin.mfa_display_cipher is None


async def test_device_cookie_revocation_expiry_and_history_retention(tmp_path):
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app), await _client(app) as client:
        services = app.state.services
        codes = generate_recovery_codes()
        await _bind_mfa(app, generate_secret(), recovery_codes=codes)
        login = {"username": "admin", "password": "admin-test-123"}
        assert (await client.post("/admin/login", data=login)).status_code == 303
        assert 'inputmode="text"' in (await client.get("/admin/login/mfa?recovery=1")).text
        assert (await client.post("/admin/login/mfa", data={"code": codes[0]})).status_code == 302
        async with await _client(app) as fresh:
            assert (await fresh.post("/admin/login", data=login)).status_code == 303
        async with services.session_factory() as db:
            uid = await db.scalar(select(AdminUser.id))
        device, = await trusted_devices(services, uid)
        url = f"/admin/settings/mfa/devices/{device.id}/revoke"
        settings = await client.get("/admin/settings")
        assert url in settings.text
        assert (await client.post(url, data={"_csrf": CSRF_PATTERN.search(settings.text)[1]})).status_code == 303
        assert not await trusted_devices(services, uid)
        assert (await client.post("/admin/login", data=login)).status_code == 303
        assert (await client.post("/admin/login/mfa", data={"code": codes[1]})).status_code == 302
        latest, = await trusted_devices(services, uid)
        async with services.session_factory() as db:
            row = await db.get(AdminLoginEvent, latest.id)
            row.trust_until = utcnow() - timedelta(seconds=1)
            await db.commit()
        assert (await client.post("/admin/login", data=login)).status_code == 303
        await services.audit.cleanup_once(utcnow() + timedelta(days=181))
        async with services.session_factory() as db:
            assert await db.scalar(select(AdminLoginEvent)) is None


async def test_password_change_invalidates_trust_and_pending_mfa(tmp_path):
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app), await _client(app) as browser, await _client(app) as other:
        services = app.state.services
        codes = generate_recovery_codes()
        await _bind_mfa(app, generate_secret(), recovery_codes=codes)
        login = {"username": "admin", "password": "admin-test-123"}
        assert (await browser.post("/admin/login", data=login)).status_code == 303
        assert (await browser.post("/admin/login/mfa", data={"code": codes[0]})).status_code == 302
        assert (await other.post("/admin/login", data=login)).status_code == 303
        async with services.session_factory() as db:
            uid = await db.scalar(select(AdminUser.id))
        await change_password(services, uid, login["password"], "new-password")
        assert not await trusted_devices(services, uid)
        assert (await other.post("/admin/login/mfa", data={"code": codes[1]})).status_code == 401
        assert await verify_second_factor(services, uid, codes[1])
        login["password"] = "new-password"
        assert (await browser.post("/admin/login", data=login)).status_code == 303


async def test_concurrent_recovery_rotation_and_disable_never_restore_codes(tmp_path, monkeypatch):
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        secret = generate_secret()
        await _bind_mfa(app, secret, recovery_codes=generate_recovery_codes())
        async with services.session_factory() as db:
            uid = await db.scalar(select(AdminUser.id))
        password = "admin-test-123"
        rotated, disabled = await _race_admin_updates(
            monkeypatch,
            regenerate_recovery_codes(services, uid, password, display_key="session-handle"),
            disable_mfa(services, uid, password, totp_at(secret)),
        )
        assert disabled is True
        assert isinstance(rotated, (list, ValidationError))
        async with services.session_factory() as db:
            admin = await db.get(AdminUser, uid)
            assert admin.totp_confirmed_at is None
            assert admin.mfa_recovery_hashes is None
            assert admin.mfa_display_hash is None and admin.mfa_display_cipher is None


async def test_binding_setup_requires_current_password(tmp_path) -> None:
    app = create_app(base_settings(tmp_path))
    setup = "/admin/settings/mfa/setup"
    async with LifespanManager(app), await _client(app) as client:
        await client.post("/admin/login", data={"username": "admin", "password": "admin-test-123"})
        page = await client.get("/admin/settings")
        csrf = CSRF_PATTERN.search(page.text).group(1)
        assert 'action="/admin/settings/mfa/setup"' in page.text
        assert 'name="password"' in page.text

        for data in ({"_csrf": csrf}, {"_csrf": csrf, "password": "wrong-password"}):
            denied = await client.post(setup, data=data)
            assert denied.status_code == 400
            assert "当前密码不正确" in denied.text
        async with app.state.services.session_factory() as db:
            admin = await db.scalar(select(AdminUser))
            assert admin.totp_secret_cipher is None
            assert admin.totp_setup_owner is None and admin.totp_setup_until is None

        allowed = await client.post(
            setup, data={"_csrf": csrf, "password": "admin-test-123"}
        )
        assert allowed.status_code == 303
        assert allowed.headers["location"] == "/admin/settings/mfa/setup"


async def test_disable_mfa_revokes_other_sessions(tmp_path) -> None:
    app = create_app(base_settings(tmp_path))
    secret = generate_secret()
    codes = generate_recovery_codes()
    async with LifespanManager(app), await _client(app) as browser, await _client(app) as other:
        await _bind_mfa(app, secret, recovery_codes=codes)
        login = {"username": "admin", "password": "admin-test-123"}
        assert (await browser.post("/admin/login", data=login)).status_code == 303
        assert (await browser.post("/admin/login/mfa", data={"code": codes[0]})).status_code == 302
        assert (await other.post("/admin/login", data=login)).status_code == 303
        assert (await other.post("/admin/login/mfa", data={"code": codes[1]})).status_code == 302
        services = app.state.services
        page = await browser.get("/admin/settings")
        assert page.status_code == 200
        csrf = CSRF_PATTERN.search(page.text).group(1)
        async with services.session_factory() as db:
            before = await db.scalar(select(AdminUser.session_version))

        disabled = await browser.post(
            "/admin/settings/mfa/disable",
            data={"_csrf": csrf, "password": login["password"], "code": totp_at(secret)},
        )
        assert disabled.status_code == 302
        assert disabled.headers["location"].endswith("msg=mfa_disabled")
        assert (await browser.get("/admin/settings")).status_code == 200
        assert (await other.get("/admin/settings")).status_code == 401
        async with services.session_factory() as db:
            admin = await db.scalar(select(AdminUser))
            assert admin.totp_confirmed_at is None
            assert admin.session_version == before + 1


async def test_cleanup_clears_legacy_pending_mfa_secret(tmp_path) -> None:
    app = create_app(base_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        async with services.session_factory() as db:
            admin = await db.scalar(select(AdminUser))
            admin.totp_secret_cipher = encrypt_secret(generate_secret(), services.mfa_key)
            admin.totp_confirmed_at = None
            admin.totp_setup_owner = None
            admin.totp_setup_until = None
            await db.commit()
        await services.audit.cleanup_once(utcnow())
        async with services.session_factory() as db:
            admin = await db.scalar(select(AdminUser))
            assert admin.totp_secret_cipher is None
            assert admin.totp_setup_owner is None and admin.totp_setup_until is None
