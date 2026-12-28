"""Admin settings routes."""

from __future__ import annotations

import logging
import secrets
from dataclasses import replace

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from app.admin.common import (
    _client_ip,
    _current,
    _int_field,
    _page,
    _secured_form,
    _services,
)
from app.admin.rendering import (
    message_context,
    qr_svg,
)
from app.aireport.analyzer import default_system_prompt
from app.datasources.health import HEALTH_INTERVAL_SETTING_KEY
from app.errors import (
    ValidationError,
)
from app.i18n import get_locale, t
from app.netallow import save_many
from app.security import admin_mfa
from app.security.admin_auth import (
    change_password,
    clear_session,
    refresh_session,
    session_cookie_header,
)

logger = logging.getLogger(__name__)

router = APIRouter()


async def _settings_context(services, admin_id: int) -> dict:
    """Settings page data: audit retention, health-check interval, AI reports, MFA, and both entrypoints' effective allowlists."""
    allowlists = []
    for allowlist in (services.export_allowlist, services.mcp_allowlist):
        allowlists.append(allowlist.view(await allowlist.snapshot()))
    ai_report = await services.ai_reports.get_config()
    return {
        "retention_days": await services.audit.get_retention_days(),
        "health_interval": await services.datasources.get_health_interval_seconds(),
        "allowlists": allowlists,
        "export_enabled": services.settings.mysql_export_enabled,
        "ai_report": ai_report,
        "ai_report_next_run": services.ai_reports.preview_next_run(ai_report),
        "ai_report_default_prompt": default_system_prompt(get_locale()),
        "ai_report_language_label": t(
            "settings.ai_report_language_en"
            if ai_report.language == "en"
            else "settings.ai_report_language_zh"
        ),
        "mfa": await admin_mfa.mfa_state(services, admin_id),
        "mfa_mode": services.settings.admin_mfa_mode,
        "devices": await admin_mfa.trusted_devices(services, admin_id),
    }


async def _settings_page(
    request: Request,
    services,
    session,
    error: str | None = None,
    status_code: int = 200,
    *,
    values: dict | None = None,
    error_section: str | None = None,
) -> Response:
    context = {
        "session": session,
        "page_title": t("page.settings"),
        **(await _settings_context(services, session.admin_id)),
    }
    if values:
        if "retention_days" in values:
            context["retention_days"] = values["retention_days"]
        if "health_interval_seconds" in values:
            context["health_interval"] = values["health_interval_seconds"]
        context["allowlists"] = [
            {**group, "text": values[group["field"]]}
            if group["field"] in values
            else group
            for group in context["allowlists"]
        ]
        ai_values = values.get("ai_report")
        if ai_values:
            ai = context["ai_report"]
            context["ai_report"] = replace(
                ai,
                enabled=ai_values.get("enabled", ai.enabled),
                cron=ai_values.get("cron", ai.cron),
                lookback_hours=ai_values.get("lookback_hours", ai.lookback_hours),
                base_url=ai_values.get("base_url", ai.base_url),
                model=ai_values.get("model", ai.model),
                prompt=ai_values.get("prompt", ai.prompt),
            )
            context["ai_report_next_run"] = services.ai_reports.preview_next_run(
                context["ai_report"]
            )
            context["ai_report_api_key_entered"] = bool(
                ai_values.get("api_key_entered")
            )
    if error is not None:
        context["error"] = error
        context["error_section"] = error_section
        context["error_inline"] = bool(error_section)
    else:
        context.update(message_context(request))
    return _page(request, "settings.html", context, status_code=status_code)


@router.get("/settings")
async def settings_page(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    return await _settings_page(request, services, session)


@router.post("/settings/password")
async def settings_password(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    old_password = str(form.get("old_password") or "")
    new_password = str(form.get("new_password") or "")
    confirm = str(form.get("confirm_password") or "")
    if new_password != confirm:
        return await _settings_page(
            request, services, session, "两次输入的新密码不一致", 400,
            error_section="password",
        )
    try:
        await change_password(services, session.admin_id, old_password, new_password)
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400, error_section="password"
        )
    response = RedirectResponse("/admin/login?msg=password_changed", status_code=302)
    admin_mfa.clear_pending_cookie(response)
    admin_mfa.clear_codes_cookie(response)
    clear_session(response)
    return response


# ---------- Admin MFA (TOTP) ----------


async def _mfa_setup_page(
    request: Request, services, session, error: str | None = None, status_code: int = 200
) -> Response:
    pending = await admin_mfa.pending_binding(services, session)
    if pending is None:
        return RedirectResponse("/admin/settings?msg=mfa_setup_missing", status_code=302)
    secret, uri = pending
    context = {
        "session": session,
        "page_title": t("page.mfa_setup"),
        "secret": secret,
        "uri": uri,
        "qr_svg": qr_svg(uri),
        **message_context(request),
    }
    if error is not None:
        context["error"] = error
    return _page(request, "mfa_setup.html", context, status_code=status_code)


@router.post("/settings/mfa/setup")
async def settings_mfa_setup(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    password = str(form.get("password") or "")
    try:
        await admin_mfa.start_binding(services, session, password)
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400, error_section="mfa"
        )
    logger.info("管理员 %s 发起认证器绑定 ip=%s", session.username, _client_ip(request))
    return RedirectResponse("/admin/settings/mfa/setup", status_code=303)


@router.get("/settings/mfa/setup")
async def settings_mfa_setup_page(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    return await _mfa_setup_page(request, services, session)


@router.post("/settings/mfa/confirm")
async def settings_mfa_confirm(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    code = str(form.get("code") or "")
    try:
        handle = secrets.token_urlsafe(32)
        await admin_mfa.confirm_binding(
            services, session, code, display_key=session.csrf + handle,
        )
    except ValidationError as exc:
        return await _mfa_setup_page(request, services, session, str(exc), 400)
    client_ip = _client_ip(request)
    await services.audit.record_setting_change(
        "admin_mfa", "disabled", "enabled", session.username, client_ip
    )
    logger.info("管理员 %s 已绑定认证器 ip=%s", session.username, client_ip)
    response = RedirectResponse(
        "/admin/settings/mfa/codes?msg=mfa_enabled", status_code=303
    )
    # Only the browser that proved the new factor receives the new session version.
    # Keep its CSRF value so the one-time recovery-code display remains bound to it.
    renewed = refresh_session(replace(session, version=session.version + 1))
    response.headers.append("set-cookie", session_cookie_header(renewed, services))
    admin_mfa.clear_pending_cookie(response)
    admin_mfa.set_codes_cookie(response, handle, services)
    return response


@router.get("/settings/mfa/codes")
async def settings_mfa_codes(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    codes = await admin_mfa.take_codes(request, services, session)
    if codes is None:
        response = RedirectResponse("/admin/settings", status_code=302)
        admin_mfa.clear_codes_cookie(response)
        return response
    response = _page(
        request,
        "mfa_codes.html",
        {
            "session": session,
            "page_title": t("page.mfa_codes"),
            "codes": codes,
            **message_context(request),
        },
    )
    admin_mfa.clear_codes_cookie(response)
    return response


@router.post("/settings/mfa/recovery")
async def settings_mfa_recovery(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    password = str(form.get("password") or "")
    try:
        handle = secrets.token_urlsafe(32)
        codes = await admin_mfa.regenerate_recovery_codes(
            services, session.admin_id, password, display_key=session.csrf + handle
        )
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400, error_section="mfa"
        )
    await services.audit.record_setting_change(
        "admin_mfa_recovery",
        "-",
        f"{len(codes)} codes",
        session.username,
        _client_ip(request),
    )
    response = RedirectResponse(
        "/admin/settings/mfa/codes?msg=mfa_recovery_regenerated", status_code=303
    )
    admin_mfa.set_codes_cookie(response, handle, services)
    return response


@router.post("/settings/mfa/devices/{event_id}/revoke")
async def revoke_device(request: Request, event_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    async with services.session_factory() as db:
        changed = await admin_mfa.revoke_trust(db, session.admin_id, event_id)
        await db.commit()
    if changed:
        await services.audit.record_setting_change(
            "admin_device", str(event_id), "revoked", session.username, _client_ip(request)
        )
        return RedirectResponse(
            "/admin/settings?msg=device_revoked#devices", status_code=303
        )
    return RedirectResponse(
        "/admin/settings?msg=device_revoke_missing#devices", status_code=303
    )


@router.post("/settings/mfa/disable")
async def settings_mfa_disable(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    password = str(form.get("password") or "")
    code = str(form.get("code") or "")
    try:
        changed = await admin_mfa.disable_mfa(services, session.admin_id, password, code)
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400, error_section="mfa"
        )
    client_ip = _client_ip(request)
    response = RedirectResponse("/admin/settings?msg=mfa_disabled", status_code=302)
    if changed:
        await services.audit.record_setting_change(
            "admin_mfa", "enabled", "disabled", session.username, client_ip
        )
        logger.info("管理员 %s 已关闭认证器 ip=%s", session.username, client_ip)
        # Changing the second-factor state invalidates every other session; only this browser
        # receives the incremented session version, mirroring the binding flow.
        renewed = refresh_session(replace(session, version=session.version + 1))
        response.headers.append("set-cookie", session_cookie_header(renewed, services))
        admin_mfa.clear_codes_cookie(response)
        admin_mfa.clear_pending_cookie(response)
    return response


@router.post("/settings/retention")
async def settings_retention(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    raw_days = str(form.get("retention_days") or "")
    days = _int_field(form, "retention_days")
    try:
        await services.audit.set_retention_days(days)
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400,
            values={"retention_days": raw_days}, error_section="retention",
        )
    return RedirectResponse("/admin/settings?msg=retention_saved", status_code=302)


@router.post("/settings/datasource-health")
async def settings_datasource_health(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    raw_seconds = str(form.get("health_interval_seconds") or "")
    seconds = _int_field(form, "health_interval_seconds", default=-1)
    before = await services.datasources.get_health_interval_seconds()
    try:
        await services.datasources.set_health_interval_seconds(seconds)
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400,
            values={"health_interval_seconds": raw_seconds}, error_section="health",
        )
    if before != seconds:
        await services.audit.record_setting_change(
            HEALTH_INTERVAL_SETTING_KEY,
            str(before),
            str(seconds),
            session.username,
            _client_ip(request),
        )
    logger.info("管理员 %s 保存数据源健康检查间隔：%s 秒", session.username, seconds)
    return RedirectResponse("/admin/settings?msg=health_saved", status_code=302)


@router.post("/settings/ai-report")
async def settings_ai_report(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    raw_api_key = str(form.get("ai_report_api_key") or "")
    ai_values = {
        "enabled": str(form.get("ai_report_enabled") or "") in {"on", "1", "true"},
        "cron": str(form.get("ai_report_cron") or ""),
        "lookback_hours": str(form.get("ai_report_lookback_hours") or ""),
        "base_url": str(form.get("ai_report_base_url") or ""),
        "model": str(form.get("ai_report_model") or ""),
        "prompt": str(form.get("ai_report_prompt") or ""),
        "api_key_entered": bool(raw_api_key.strip()),
    }
    try:
        await services.ai_reports.save_config(
            enabled=ai_values["enabled"],
            cron=ai_values["cron"],
            lookback_hours=_int_field(form, "ai_report_lookback_hours", default=-1),
            base_url=ai_values["base_url"],
            model=ai_values["model"],
            api_key=raw_api_key,
            clear_api_key=str(form.get("ai_report_clear_key") or "") in {"on", "1", "true"},
            prompt=ai_values["prompt"],
            language=get_locale(),
            admin_username=session.username,
            client_ip=_client_ip(request),
        )
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400,
            values={"ai_report": ai_values}, error_section="ai-report",
        )
    logger.info("管理员 %s 保存 AI 报告设置", session.username)
    return RedirectResponse("/admin/settings?msg=ai_report_saved", status_code=302)


@router.post("/settings/allowlist")
async def settings_allowlist(request: Request) -> Response:
    """Source-IP allowlists: validate both entrypoints first, then persist them in a single transaction."""
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    targets = (services.export_allowlist, services.mcp_allowlist)
    submitted = {
        allowlist.setting_key: str(form.get(allowlist.setting_key) or "")
        for allowlist in targets
        if allowlist.setting_key in form
    }
    missing = [allowlist.label for allowlist in targets if allowlist.setting_key not in form]
    if missing:
        # A missing field must not be treated as empty: that would clear an entrypoint that was never submitted (W7).
        return await _settings_page(
            request,
            services,
            session,
            t("settings.allowlist_missing", fields=t("common.list_separator").join(missing)),
            400,
            values=submitted,
            error_section="allowlist",
        )
    try:
        prepared = [
            (allowlist, allowlist.prepare(submitted[allowlist.setting_key]))
            for allowlist in targets
        ]
    except ValidationError as exc:
        return await _settings_page(
            request, services, session, str(exc), 400,
            values=submitted, error_section="allowlist",
        )

    changed = await save_many(prepared)
    client_ip = _client_ip(request)
    for allowlist, before, after in changed:
        await services.audit.record_setting_change(
            allowlist.setting_key, before, after, session.username, client_ip
        )
    logger.info("管理员 %s 保存来源 IP 白名单，实际变更 %s 个入口", session.username, len(changed))
    return RedirectResponse("/admin/settings?msg=allowlist_saved", status_code=302)


@router.post("/settings/cleanup")
async def settings_cleanup(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    deleted = await services.audit.cleanup_once()
    logger.info("管理员 %s 手动清理过期审计 %s 条", session.username, deleted)
    return RedirectResponse(f"/admin/settings?msg=cleanup_done&n={deleted}", status_code=302)
