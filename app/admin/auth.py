"""Admin auth routes."""

from __future__ import annotations

import logging
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.exc import SQLAlchemyError

from app.admin.common import (
    _client_ip,
    _current,
    _page,
    _secured_form,
    _services,
    safe_next_path,
)
from app.admin.rendering import (
    message_context,
    render_login,
    render_mfa_login,
)
from app.db.models import AdminUser
from app.errors import AdminUnauthorized
from app.i18n import t
from app.observability import new_request_id
from app.security import admin_mfa
from app.security.admin_auth import (
    authenticate_admin,
    clear_session,
    create_session,
    read_session,
    require_admin,
)
from app.security.fingerprint import browser_fingerprint, user_agent

logger = logging.getLogger(__name__)

router = APIRouter()


async def _valid_session(request, services) -> bool:
    if read_session(request, services) is None:
        return False
    try:
        await require_admin(request, services)
        return True
    except AdminUnauthorized:
        return False


def _next_value(raw: str | None) -> str:
    return safe_next_path(raw, "/admin") if raw else ""


@router.get("/login")
async def login_page(request: Request) -> Response:
    services = _services(request)
    next_url = _next_value(request.query_params.get("next"))
    if await _valid_session(request, services):
        return RedirectResponse(next_url or "/admin", status_code=302)
    response = render_login(request, next_url=next_url)
    clear_session(response)
    return response


@router.get("/login/mfa")
async def login_mfa_page(request: Request) -> Response:
    services = _services(request)
    next_url = _next_value(request.query_params.get("next"))
    if await _valid_session(request, services):
        return RedirectResponse(next_url or "/admin", status_code=302)
    pending = admin_mfa.read_pending_cookie(request, services)
    if pending is None or not _pending_matches_request(pending, request):
        return render_login(
            request, "验证已过期，请重新登录", status_code=401, next_url=next_url
        )
    return render_mfa_login(request, next_url=next_url)


@router.post("/login")
async def login_submit(request: Request) -> Response:
    services = _services(request)
    form = await request.form()
    username = str(form.get("username") or "").strip()
    password = str(form.get("password") or "")
    next_url = _next_value(
        str(form.get("next") or request.query_params.get("next") or "")
    )
    client_ip = _client_ip(request)
    request_id = new_request_id()
    fingerprint = browser_fingerprint(request)
    agent = user_agent(request)

    retry_after = services.login_guard.retry_after(username, client_ip)
    if retry_after:
        logger.warning(
            "管理员登录被锁定 username=%s ip=%s retry_after=%s",
            username,
            client_ip,
            retry_after,
        )
        await services.audit.record_admin_login(
            request_id, username, client_ip, False, "LOCKED_OUT"
        )
        return render_login(
            request,
            t("login.locked", seconds=retry_after),
            status_code=429,
            username=username,
            next_url=next_url,
        )

    try:
        admin = await authenticate_admin(services, username, password)
    except SQLAlchemyError:
        logger.exception("管理端登录查询管理库失败")
        return render_login(
            request,
            "管理库暂时不可用，请稍后重试",
            status_code=503,
            username=username,
            next_url=next_url,
        )
    if admin is None:
        locked_for = services.login_guard.record_failure(username, client_ip)
        await services.audit.record_admin_login(
            request_id,
            username,
            client_ip,
            False,
            "LOCKED_OUT" if locked_for else "INVALID_CREDENTIALS",
        )
        logger.warning("管理员登录失败 username=%s ip=%s", username, client_ip)
        if locked_for:
            return render_login(
                request,
                t("login.locked", seconds=locked_for),
                status_code=429,
                username=username,
                next_url=next_url,
            )
        return render_login(
            request,
            "用户名或密码错误",
            status_code=401,
            username=username,
            next_url=next_url,
        )

    mode = services.settings.admin_mfa_mode
    known_device = await admin_mfa.is_known_device(
        services, admin, fingerprint, client_ip, request.cookies.get(admin_mfa.DEVICE_COOKIE)
    )
    if admin_mfa.mfa_enabled(admin) and (
        mode == "always" or (mode == "change" and not known_device)
    ):
        await admin_mfa.record_login_event(
            services,
            admin.id,
            client_ip,
            fingerprint,
            agent,
            admin_mfa.LOGIN_STATUS_CHALLENGE,
        )
        location = "/admin/login/mfa"
        if next_url:
            location += "?" + urlencode({"next": next_url})
        response = RedirectResponse(location, status_code=303)
        clear_session(response)
        admin_mfa.set_pending_cookie(response, admin, fingerprint, client_ip, services)
        logger.info("管理员 %s 需要二次验证 ip=%s", admin.username, client_ip)
        return response

    services.login_guard.reset(username, client_ip)
    note = None
    if not admin_mfa.mfa_enabled(admin) and not known_device and mode != "off":
        note = admin_mfa.NOTE_UNBOUND_DEVICE_CHANGE
        logger.warning(
            "管理员 %s 从未知设备登录且未绑定 MFA ip=%s", admin.username, client_ip
        )
    await admin_mfa.record_login_event(
        services,
        admin.id,
        client_ip,
        fingerprint,
        agent,
        admin_mfa.LOGIN_STATUS_SUCCESS,
    )
    await services.audit.record_admin_login(
        request_id, admin.username, client_ip, True, note
    )
    target = next_url or "/admin"
    if note:
        if target == "/admin":
            target = "/admin?msg=unbound_device_change"
        else:
            separator = "&" if "?" in target else "?"
            target = f"{target}{separator}msg=unbound_device_change"
    response = RedirectResponse(target, status_code=302)
    create_session(response, admin, services)
    logger.info(
        "管理员登录成功 username=%s ip=%s request_id=%s",
        admin.username,
        client_ip,
        request_id,
    )
    return response


@router.post("/login/mfa")
async def login_mfa_submit(request: Request) -> Response:
    services = _services(request)
    form = await request.form()
    code = str(form.get("code") or "")
    next_url = _next_value(
        str(form.get("next") or request.query_params.get("next") or "")
    )
    client_ip = _client_ip(request)
    request_id = new_request_id()
    fingerprint = browser_fingerprint(request)
    agent = user_agent(request)

    pending = admin_mfa.read_pending_cookie(request, services)
    if pending is None:
        return render_login(
            request, "验证已过期，请重新登录", status_code=401, next_url=next_url
        )
    if pending.client_ip != client_ip or pending.fingerprint != fingerprint:
        return render_login(
            request, "登录环境已变化，请重新登录", status_code=401, next_url=next_url
        )

    retry_after = services.login_guard.retry_after(pending.username, client_ip)
    if retry_after:
        logger.warning(
            "管理员二次验证被锁定 username=%s ip=%s retry_after=%s",
            pending.username,
            client_ip,
            retry_after,
        )
        return render_mfa_login(
            request,
            t("login.locked", seconds=retry_after),
            status_code=429,
            next_url=next_url,
        )

    try:
        verified = await admin_mfa.verify_second_factor(
            services, pending.admin_id, code, pending=pending
        )
    except SQLAlchemyError:
        logger.exception("管理端二次验证查询管理库失败")
        return render_mfa_login(
            request,
            "管理库暂时不可用，请稍后重试",
            status_code=503,
            next_url=next_url,
        )
    if not verified:
        locked_for = services.login_guard.record_failure(pending.username, client_ip)
        await services.audit.record_admin_login(
            request_id, pending.username, client_ip, False, "MFA_INVALID"
        )
        await admin_mfa.record_login_event(
            services,
            pending.admin_id,
            client_ip,
            fingerprint,
            agent,
            admin_mfa.LOGIN_STATUS_FAILED,
        )
        logger.warning(
            "管理员二次验证失败 username=%s ip=%s", pending.username, client_ip
        )
        if locked_for:
            return render_mfa_login(
                request,
                t("login.locked", seconds=locked_for),
                status_code=429,
                next_url=next_url,
            )
        return render_mfa_login(
            request, "验证码不正确", status_code=401, next_url=next_url
        )

    async with services.session_factory() as db:
        admin = await db.get(AdminUser, pending.admin_id)
    if admin is None or not pending.matches(admin):
        return render_login(
            request, "验证已过期，请重新登录", status_code=401, next_url=next_url
        )

    services.login_guard.reset(pending.username, client_ip)
    handle = secrets.token_urlsafe(32) if services.settings.admin_mfa_mode == "change" else None
    await admin_mfa.record_login_event(
        services,
        admin.id,
        client_ip,
        fingerprint,
        agent,
        admin_mfa.LOGIN_STATUS_SUCCESS,
        trust_hash=admin_mfa.device_hash(admin, handle) if handle else None,
    )
    await services.audit.record_admin_login(
        request_id, admin.username, client_ip, True
    )
    response = RedirectResponse(next_url or "/admin", status_code=302)
    if handle:
        response.set_cookie(
            admin_mfa.DEVICE_COOKIE, handle, max_age=admin_mfa.TRUST_DAYS * 86400,
            path="/admin", secure=services.settings.cookie_secure, httponly=True, samesite="lax",
        )
    admin_mfa.clear_pending_cookie(response)
    create_session(response, admin, services)
    logger.info(
        "管理员二次验证通过 username=%s ip=%s request_id=%s",
        admin.username,
        client_ip,
        request_id,
    )
    return response


def _pending_matches_request(pending, request: Request) -> bool:
    return (
        pending.client_ip == _client_ip(request)
        and pending.fingerprint == browser_fingerprint(request)
    )


@router.post("/logout")
async def logout(request: Request) -> Response:
    session = await _current(request)
    await _secured_form(request, session)
    response = RedirectResponse("/admin/login", status_code=302)
    admin_mfa.clear_pending_cookie(response)
    admin_mfa.clear_codes_cookie(response)
    clear_session(response)
    return response


@router.get("")
@router.get("/")
async def dashboard(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    ds_total, ds_enabled = await services.datasources.counts()
    token_enabled = await services.tokens.enabled_count()
    today_total, today_denied = await services.audit.today_stats()
    recent = await services.audit.recent(10)
    return _page(
        request,
        "dashboard.html",
        {
            "session": session,
            "page_title": t("page.dashboard"),
            "ds_total": ds_total,
            "ds_enabled": ds_enabled,
            "token_enabled": token_enabled,
            "today_total": today_total,
            "today_denied": today_denied,
            "recent": recent,
            **message_context(request),
        },
    )
