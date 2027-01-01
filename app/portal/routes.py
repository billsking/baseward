"""User portal with purpose-separated sessions and a super-admin approval surface."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy.exc import SQLAlchemyError

from app.access.service import AccessService, catalog_choices
from app.clock import format_shanghai, utcnow
from app.db.models import AdminUser
from app.errors import (
    AdminForbidden,
    AdminUnauthorized,
    CSRFError,
    NotFound,
    ValidationError,
)
from app.i18n import get_locale
from app.netip import client_ip_from_scope, normalize_ip
from app.security.admin_auth import require_admin, verify_csrf
from app.security.crypto import derive_key
from app.security.login_guard import LoginGuard
from app.tokens.scope import TokenScope

router = APIRouter()
logger = logging.getLogger(__name__)
# Denied events use fixed categories rather than arbitrary usernames or object IDs.
# Successful sign-ins use a separate verified-account/source admission limit.
AUDIT_WINDOW_SECONDS = 60
AUDIT_EVENT_LIMIT = 100
LOGIN_SUCCESS_ACCOUNT_LIMIT = 20
LOGIN_SUCCESS_SOURCE_LIMIT = 10
_audit_clock = time.monotonic

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["dt"] = format_shanghai
COOKIE = "gw_portal_session"
LOGIN_COOKIE = "gw_portal_login"
SESSION_AGE = 8 * 60 * 60
LOGIN_AGE = 10 * 60
AUTH_ERROR = (
    "登录失败，请检查账户或稍后再试。",
    "Sign-in failed. Check your credentials or try again later.",
)
FORM_ERROR = (
    "请求未完成。请检查输入，刷新页面后重试。",
    "The request was not completed. Check the input and retry.",
)


def _services(request):
    return request.app.state.services


def _client_ip(request):
    return normalize_ip(
        client_ip_from_scope(
            request.scope, getattr(_services(request), "trusted_proxies", ())
        )
    )


def _access(request, version=None):
    return AccessService(
        _services(request).session_factory,
        session_version=version,
        client_ip=_client_ip(request),
    )


def _admit_verified_login(request, user_id, ip):
    """Bound verified login attempts per immutable user and per-user source IP.

    No await before taking a slot. Unknown names never enter this map. Rotate the
    entire map each minute. The number of keys is bounded by administrator-created
    accounts that actually verified credentials in that window, with at most
    account-limit source keys per account. A global hard cap is deliberately
    absent: even many successful accounts cannot deny a different account.
    """
    state = request.app.state
    window = int(_audit_clock() // AUDIT_WINDOW_SECONDS)
    previous, accounts = getattr(state, "portal_verified_logins", (None, {}))
    if previous != window:
        accounts = {}
        state.portal_verified_logins = (window, accounts)
    count, sources = accounts.get(user_id, (0, {}))
    source_count = sources.get(ip, 0)
    if (
        count >= LOGIN_SUCCESS_ACCOUNT_LIMIT
        or source_count >= LOGIN_SUCCESS_SOURCE_LIMIT
    ):
        return False
    sources[ip] = source_count + 1
    accounts[user_id] = (count + 1, sources)
    return True


async def _security_event(request, action, status, *, actor_id=None, admin=False):
    """Record security events without logging user-provided values.

    Denials have a global per-category cap with an overflow marker. Successful
    sign-in is separately admitted by verified identity and IP, and must persist
    its own audit row (never use a shared success quota).
    """
    try:
        if status == "denied":
            state = request.app.state
            if not hasattr(state, "portal_audit_windows"):
                state.portal_audit_windows = {}
            window = int(_audit_clock() // AUDIT_WINDOW_SECONDS)
            key = (action, status)
            previous, count = state.portal_audit_windows.get(key, (window, 0))
            count = count if previous == window else 0
            if count > AUDIT_EVENT_LIMIT:
                return False
            state.portal_audit_windows[key] = (window, count + 1)
            if count == AUDIT_EVENT_LIMIT:
                await _access(request).record_security_event(
                    "portal_audit_limited", "denied"
                )
                return False
        await _access(request).record_security_event(
            action, status, actor_id=actor_id, admin=admin
        )
        return True
    except SQLAlchemyError:
        # Statement parameters may contain secrets; never log the exception.
        logger.warning("Portal security audit write failed")
        return False


def _service_unavailable(request):
    return _render(request, "error.html", 503, error=_language(*FORM_ERROR))


def _language(zh, en):
    return en if get_locale() == "en" else zh


def _serializer(request, purpose):
    key = derive_key(_services(request).settings.master_key_bytes, b"dbgw-portal-v1")
    return URLSafeTimedSerializer(key, salt=f"baseward-portal-{purpose}-v1")


def _read(request, name, purpose, age):
    value = request.cookies.get(name)
    if not value or len(value) > 2048:
        return None
    try:
        data = _serializer(request, purpose).loads(value, max_age=age)
    except BadSignature:
        return None
    return data if isinstance(data, dict) and data.get("aud") == purpose else None


def _cookie(request, response, name, purpose, values, age):
    response.set_cookie(
        name,
        _serializer(request, purpose).dumps({"aud": purpose, **values}),
        max_age=age,
        httponly=True,
        secure=_services(request).settings.cookie_secure,
        samesite="strict",
        path="/portal",
    )


def _new_session(request, response, user):
    _cookie(
        request,
        response,
        COOKIE,
        "user",
        {
            "uid": user.id,
            "ver": user.session_version,
            "csrf": secrets.token_hex(32),
        },
        SESSION_AGE,
    )
    response.delete_cookie(LOGIN_COOKIE, path="/portal")


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    return response


def _redirect(path):
    return _no_store(RedirectResponse(path, status_code=303))


def _render(request, name, status=200, **context):
    return _no_store(
        templates.TemplateResponse(
            request=request,
            name=name,
            context={
                "tx": _language,
                "locale": get_locale(),
                "now": utcnow(),
                **context,
            },
            status_code=status,
        )
    )


def _numeric_id(value):
    number = int(value)
    if not 0 < number < 2**63:
        raise ValueError("Invalid ID")
    return number


def _uuid(form, name):
    return str(UUID(str(form.get(name, ""))))


def _check_csrf(payload, token):
    expected = payload.get("csrf") if payload else None
    if (
        not isinstance(expected, str)
        or not isinstance(token, str)
        or not token.isascii()
        or not hmac.compare_digest(expected, token)
    ):
        raise CSRFError("CSRF validation failed")


async def _session(request):
    data = _read(request, COOKIE, "user", SESSION_AGE)
    if (
        not data
        or not isinstance(data.get("uid"), str)
        or not isinstance(data.get("ver"), int)
    ):
        return None, None
    user = await _access(request).get_user(data["uid"])
    if not user or not user.enabled or user.session_version != data["ver"]:
        return None, None
    return user, data


def _login(request, error=None, status=200):
    nonce = secrets.token_hex(32)
    response = _render(request, "login.html", status, csrf=nonce, error=error)
    _cookie(request, response, LOGIN_COOKIE, "login", {"csrf": nonce}, LOGIN_AGE)
    return response


def _guard(request):
    state = request.app.state
    if not hasattr(state, "portal_login_guard"):
        state.portal_login_guard = LoginGuard(5, 300, 300)
        state.portal_login_slots = asyncio.Semaphore(5)
        state.portal_name_locks = [asyncio.Lock() for _ in range(128)]
        state.portal_ip_locks = [asyncio.Lock() for _ in range(128)]
    return state.portal_login_guard


@router.get("/portal/login")
async def login_get(request: Request):
    user, _ = await _session(request)
    if user:
        return _redirect("/portal/password" if user.must_change_password else "/portal")
    return _login(request)


@router.post("/portal/login")
async def login_post(request: Request):
    form = await request.form()
    try:
        _check_csrf(_read(request, LOGIN_COOKIE, "login", LOGIN_AGE), form.get("_csrf"))
    except CSRFError:
        await _security_event(request, "portal_access_denied", "denied")
        return _login(request, _language(*FORM_ERROR), 400)
    username = str(form.get("username", "")).strip().lower()
    password = str(form.get("password", ""))
    ip = _client_ip(request)
    guard = _guard(request)
    # Bound concurrent password checks, and check counters only after admission.
    state = request.app.state
    async with (
        state.portal_ip_locks[hash(ip) % 128],
        state.portal_name_locks[hash(username) % 128],
        state.portal_login_slots,
    ):
        try:
            return await _authenticate(request, guard, username, password, ip)
        except SQLAlchemyError:
            return _service_unavailable(request)


async def _authenticate(request, guard, username, password, ip):
    # Separate per-IP and per-account buckets prevent switching usernames or IPs to evade pair limits.
    if (
        guard.retry_after(username, ip)
        or guard.retry_after(":portal-all", ip)
        or guard.retry_after(username, "0.0.0.0")
    ):
        await _security_event(request, "portal_login_lock", "denied")
        return _login(request, _language(*AUTH_ERROR), 429)
    user = None
    if 1 <= len(username) <= 64 and 1 <= len(password.encode("utf-8")) <= 72:
        user = await _access(request).authenticate_user(username, password)
    if user is None:
        locked = max(
            guard.record_failure(username, ip),
            guard.record_failure(":portal-all", ip),
            guard.record_failure(username, "0.0.0.0"),
        )
        await _security_event(request, "portal_login", "denied")
        if locked:
            await _security_event(request, "portal_login_lock", "denied")
        return _login(request, _language(*AUTH_ERROR), 401)
    if not _admit_verified_login(request, user.id, ip):
        await _security_event(request, "portal_login_rate", "denied", actor_id=user.id)
        return _login(request, _language(*AUTH_ERROR), 429)
    if not await _security_event(request, "portal_login", "success", actor_id=user.id):
        return _login(request, _language(*FORM_ERROR), 503)
    guard.reset(username, ip)
    guard.reset(username, "0.0.0.0")
    response = _redirect("/portal/password" if user.must_change_password else "/portal")
    _new_session(request, response, user)
    return response


@router.get("/portal/password")
async def password_get(request: Request):
    user, data = await _session(request)
    if not user:
        return _redirect("/portal/login")
    return _render(request, "password.html", user=user, csrf=data["csrf"])


@router.post("/portal/password")
async def password_post(request: Request):
    user, data = await _session(request)
    if not user:
        return _redirect("/portal/login")
    form = await request.form()
    try:
        _check_csrf(data, form.get("_csrf"))
    except CSRFError:
        await _security_event(
            request, "portal_access_denied", "denied", actor_id=user.id
        )
        return _render(
            request,
            "password.html",
            400,
            user=user,
            csrf=data["csrf"],
            error=_language(*FORM_ERROR),
        )
    new = str(form.get("new_password", ""))
    old = str(form.get("old_password", ""))
    if (
        new == old
        or not new.strip()
        or new != form.get("confirm_password")
        or len(new) < 12
        or len(new.encode("utf-8")) > 72
        or len(old.encode("utf-8")) > 72
    ):
        await _security_event(
            request, "portal_password_denied", "denied", actor_id=user.id
        )
        return _render(
            request,
            "password.html",
            400,
            user=user,
            csrf=data["csrf"],
            error=_language(
                "请使用不同的新密码，至少 12 个字符，最多 72 字节，两次输入须一致。",
                "Choose a different password with at least 12 characters and at most 72 bytes. Match the confirmation.",
            ),
        )
    guard = _guard(request)
    key = "change:" + user.id
    async with request.app.state.portal_name_locks[hash(key) % 128]:
        if guard.retry_after(key, "0.0.0.0"):
            await _security_event(
                request, "portal_password_denied", "denied", actor_id=user.id
            )
            return _render(
                request,
                "password.html",
                429,
                user=user,
                csrf=data["csrf"],
                error=_language(*AUTH_ERROR),
            )
        try:
            await _access(request, data["ver"]).change_password(user.id, old, new)
        except (ValidationError, NotFound):
            guard.record_failure(key, "0.0.0.0")
            await _security_event(
                request, "portal_password_denied", "denied", actor_id=user.id
            )
            return _render(
                request,
                "password.html",
                400,
                user=user,
                csrf=data["csrf"],
                error=_language(*FORM_ERROR),
            )
        except SQLAlchemyError:
            return _service_unavailable(request)
        guard.reset(key, "0.0.0.0")
    response = _redirect("/portal/login")
    response.delete_cookie(COOKIE, path="/portal")
    return response


@router.post("/portal/logout")
async def logout(request: Request):
    user, data = await _session(request)
    form = await request.form()
    if user:
        try:
            _check_csrf(data, form.get("_csrf"))
        except CSRFError:
            await _security_event(
                request, "portal_access_denied", "denied", actor_id=user.id
            )
            return _render(request, "error.html", 400, error=_language(*FORM_ERROR))
        try:
            await _access(request).revoke_user_sessions(user.id, data["ver"])
        except SQLAlchemyError:
            return _service_unavailable(request)
    response = _redirect("/portal/login")
    response.delete_cookie(COOKIE, path="/portal")
    return response


async def _portal_page(request, user, data, *, error=None, status=200, secret=None):
    service = _access(request)
    tokens = await service.list_tokens(user.id)
    return _render(
        request,
        "home.html",
        status,
        user=user,
        csrf=data["csrf"],
        catalog=await service.list_catalog(with_choices=True),
        requests=await service.list_requests(user.id),
        grants=await service.list_grants(user.id),
        tokens=tokens,
        issued_grants={t.grant_id for t in tokens if t.currently_active},
        error=error,
        secret=secret,
    )


@router.get("/portal")
@router.get("/portal/")
async def portal_home(request: Request):
    user, data = await _session(request)
    if not user:
        return _redirect("/portal/login")
    if user.must_change_password:
        return _redirect("/portal/password")
    return await _portal_page(request, user, data)


@router.post("/portal/request")
@router.post("/portal/token/issue")
@router.post("/portal/token/revoke")
async def portal_action(request: Request):
    user, data = await _session(request)
    if not user:
        await _security_event(request, "portal_access_denied", "denied")
        return _redirect("/portal/login")
    if user.must_change_password:
        await _security_event(
            request, "portal_access_denied", "denied", actor_id=user.id
        )
        return _redirect("/portal/password")
    form = await request.form()
    service = _access(request, data["ver"])
    try:
        _check_csrf(data, form.get("_csrf"))
        if request.url.path.endswith("/request"):
            if (
                len(form.getlist("choice")) != 1
                or len(form.getlist("revision")) != 1
                or "scope" in form
                or "scope_lines" in form
            ):
                raise ValueError("Select a published option.")
            await service.request_access(
                user.id,
                _numeric_id(form.get("datasource_id", "")),
                str(form.get("purpose", "")),
                int(form.get("days", "")),
                revision=str(form["revision"]),
                choice=int(form["choice"]),
            )
        elif request.url.path.endswith("/issue"):
            plaintext, _ = await service.issue_token(user.id, _uuid(form, "grant_id"))
            return await _portal_page(request, user, data, secret=plaintext)
        else:
            await service.revoke_token(user.id, _numeric_id(form.get("token_id", "")))
    except (
        CSRFError,
        ValidationError,
        NotFound,
        ValueError,
        TypeError,
        RecursionError,
        OverflowError,
    ):
        await _security_event(
            request, "portal_access_denied", "denied", actor_id=user.id
        )
        return await _portal_page(
            request, user, data, error=_language(*FORM_ERROR), status=400
        )
    except SQLAlchemyError:
        return _service_unavailable(request)
    return _redirect("/portal")


def _catalog_lines(raw, datasource_id):
    try:
        choices = catalog_choices(raw, datasource_id)
    except (ValidationError, ValueError, RecursionError):
        return ""
    lines = []
    for label, scope in choices.items():
        text = _scope_lines(scope.to_json())
        if not text:
            return ""
        for line in text.splitlines():
            lines.append(f"{label} | {line}" if label else line)
    return "\n".join(lines)


def _scope_lines(raw):
    if not raw:
        return ""
    try:
        scope = TokenScope.from_json(raw)
        lines = []
        for table in sorted(scope.tables):
            cols = scope.allowed_columns(
                table.datasource_id, table.database, table.table
            )
            # The readable syntax cannot represent separators inside identifiers; use advanced JSON.
            values = [table.database, table.table, *(cols or ())]
            if any(any(ch in value for ch in "|,\r\n") for value in values):
                return ""
            lines.append(
                " | ".join([table.database, table.table, ", ".join(sorted(cols or ()))])
            )
        return "\n".join(lines)
    except (ValueError, ValidationError):
        return ""


def _form_catalog(form, datasource_id):
    lines = str(form.get("scope_lines", "")).strip()
    if not lines or "|" not in lines or len(lines.splitlines()[0].split("|")) != 4:
        return _form_scope(form, datasource_id)
    if str(form.get("scope", "")).strip() or len(lines.encode()) > 60000:
        raise ValueError("Use only the named options.")
    groups = {}
    for line in lines.splitlines():
        if line.strip():
            label, row = line.split("|", 1)
            groups.setdefault(label.strip(), []).append(row)
    return {
        label: _form_scope({"scope_lines": "\n".join(rows)}, datasource_id)
        for label, rows in groups.items()
    }


def _form_scope(form, datasource_id):
    raw = str(form.get("scope", "")).strip()
    lines = str(form.get("scope_lines", "")).strip()
    if raw and lines:
        raise ValueError("Choose either structured scope or advanced JSON.")
    if raw:
        if len(raw.encode()) > 60000:
            raise ValueError("Scope too large.")
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {
            "datasources",
            "tables",
            "columns",
            "unrestricted_tables",
            "unrestricted_databases",
        }:
            raise ValueError("Expected an explicit scope.")
        return TokenScope.from_dict(data)
    if not lines:
        raise ValueError("Scope is required.")
    if len(lines.encode("utf-8")) > 60000:
        raise ValueError("Scope too large.")
    tables = []
    columns = []
    seen = set()
    for line in lines.splitlines():
        if not line.strip():
            continue
        fields = [value.strip() for value in line.split("|")]
        if len(fields) != 3 or not fields[0] or not fields[1]:
            raise ValueError("Each scope row must contain database, table and columns.")
        database, table, raw_cols = fields
        if (database, table) in seen or "*" in database or "*" in table:
            raise ValueError("Duplicate or wildcard scope row.")
        seen.add((database, table))
        tables.append([datasource_id, database, table])
        for col in raw_cols.split(",") if raw_cols else []:
            if not col.strip() or "*" in col:
                raise ValueError("Empty or wildcard column.")
            columns.append([datasource_id, database, table, col.strip()])
    if not tables:
        raise ValueError("Scope is required.")
    return TokenScope.from_dict(
        {
            "datasources": [datasource_id],
            "tables": tables,
            "columns": columns,
            "unrestricted_tables": [],
            "unrestricted_databases": [],
        }
    )


templates.env.filters["scope_lines"] = _scope_lines
templates.env.filters["catalog_lines"] = _catalog_lines


async def _admin(request):
    services = _services(request)
    try:
        session = await require_admin(request, services)
    except AdminUnauthorized:
        await _security_event(request, "access_admin_denied", "denied")
        raise
    # Do not reuse legacy role-normalization semantics for this new control plane.
    async with services.session_factory() as db:
        row = await db.get(AdminUser, session.admin_id)
    if row is None or row.role != "super_admin" or session.role != "super_admin":
        await _security_event(
            request,
            "access_admin_denied",
            "denied",
            actor_id=session.admin_id,
            admin=True,
        )
        raise AdminForbidden("Only the super administrator may manage user access.")
    return session


async def _admin_page(request, session, *, error=None, status=200, secret=None):
    service = _access(request)
    return _render(
        request,
        "admin.html",
        status,
        session=session,
        csrf=session.csrf,
        users=await service.list_users(),
        catalog=await service.list_catalog_admin(),
        sources=await _services(request).datasources.list_all(),
        requests=await service.list_requests(),
        grants=await service.list_grants(),
        error=error,
        secret=secret,
    )


@router.get("/admin/access")
async def admin_access(request: Request):
    return await _admin_page(request, await _admin(request))


@router.post("/admin/access/{action}")
async def admin_action(request: Request, action: str):
    session = await _admin(request)
    form = await request.form()
    service = _access(request)
    actor = session.admin_id
    try:
        verify_csrf(session, form.get("_csrf"))
        if action == "user-create":
            password = secrets.token_urlsafe(24)
            await service.create_user(str(form.get("username", "")), password, actor)
            return await _admin_page(request, session, secret=password)
        if action == "user-reset":
            password = secrets.token_urlsafe(24)
            await service.reset_user_password(_uuid(form, "user_id"), password, actor)
            return await _admin_page(request, session, secret=password)
        if action == "user-status":
            enabled = form.get("enabled")
            if enabled not in ("0", "1"):
                raise ValueError
            await service.set_user_enabled(
                _uuid(form, "user_id"), enabled == "1", actor
            )
        elif action == "catalog":
            enabled = form.get("enabled") == "1"
            scope = _form_catalog(form, _numeric_id(form.get("datasource_id", "")))
            await service.configure_catalog(
                _numeric_id(form.get("datasource_id", "")),
                str(form.get("title", "")),
                str(form.get("summary", "")),
                scope,
                enabled,
                actor,
            )
        elif action == "decide":
            decision = form.get("decision")
            if decision not in ("approve", "reject"):
                raise ValueError
            scope = None
            if decision == "approve":
                request_id = _uuid(form, "request_id")
                scope = _form_scope(form, await service.request_datasource(request_id))
            await service.decide_request(
                _uuid(form, "request_id"),
                actor,
                decision == "approve",
                str(form.get("reason", "")),
                scope,
                days=int(form["days"])
                if decision == "approve" and "days" in form
                else None,
            )
        elif action == "revoke-grant":
            await service.revoke_grant(_uuid(form, "grant_id"), actor)
        else:
            await _security_event(
                request, "access_admin_denied", "denied", actor_id=actor, admin=True
            )
            return await _admin_page(
                request, session, error=_language(*FORM_ERROR), status=404
            )
    except (
        CSRFError,
        ValidationError,
        NotFound,
        ValueError,
        TypeError,
        RecursionError,
        OverflowError,
    ):
        await _security_event(
            request, "access_admin_denied", "denied", actor_id=actor, admin=True
        )
        return await _admin_page(
            request, session, error=_language(*FORM_ERROR), status=400
        )
    except AdminForbidden:
        await _security_event(
            request, "access_admin_denied", "denied", actor_id=actor, admin=True
        )
        raise
    except SQLAlchemyError:
        return _service_unavailable(request)
    return _redirect("/admin/access")
