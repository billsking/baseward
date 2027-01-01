"""Admin template rendering and fixed flash messages."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import qrcode
import qrcode.image.svg
from fastapi.templating import Jinja2Templates
from starlette.requests import Request
from starlette.responses import Response

from app.aireport.markdown import render_markdown
from app.clock import format_shanghai
from app.i18n import get_locale, js_messages, t, translate_error, translate_health_error
from app.i18n.deny import translate_deny_reason
from app.security.admin_auth import read_session

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.filters["dt"] = format_shanghai
templates.env.filters["markdown"] = render_markdown
templates.env.trim_blocks = True
templates.env.lstrip_blocks = True

# Flash codes stay stable in URLs; the text comes from the i18n catalog.
MESSAGES = {
    "datasource_created": "flash.datasource_created",
    "datasource_updated": "flash.datasource_updated",
    "datasource_deleted": "flash.datasource_deleted",
    "datasource_enabled": "flash.datasource_enabled",
    "datasource_disabled": "flash.datasource_disabled",
    "connection_ok": "flash.connection_ok",
    "policy_saved": "flash.policy_saved",
    "rule_added": "flash.rule_added",
    "rule_deleted": "flash.rule_deleted",
    "token_created": "flash.token_created",
    "token_scope_updated": "flash.token_scope_updated",
    "token_policy_updated": "flash.token_policy_updated",
    "token_disabled": "flash.token_disabled",
    "token_enabled": "flash.token_enabled",
    "token_enable_denied": "flash.token_enable_denied",
    "token_deleted": "flash.token_deleted",
    "credential_revoked": "flash.credential_revoked",
    "credential_renewed": "flash.credential_renewed",
    "credential_renew_denied": "flash.credential_renew_denied",
    "credential_source_ip_updated": "flash.credential_source_ip_updated",
    "password_changed": "flash.password_changed",
    "mfa_enabled": "flash.mfa_enabled",
    "mfa_disabled": "flash.mfa_disabled",
    "mfa_recovery_regenerated": "flash.mfa_recovery_regenerated",
    "mfa_setup_missing": "flash.mfa_setup_missing",
    "device_revoked": "flash.device_revoked",
    "device_revoke_missing": "flash.device_revoke_missing",
    "unbound_device_change": "flash.unbound_device_change",
    "retention_saved": "flash.retention_saved",
    "health_saved": "flash.health_saved",
    "allowlist_saved": "flash.allowlist_saved",
    "cleanup_done": "flash.cleanup_done",
    "short_credential_revoked": "flash.short_credential_revoked",
    "ai_report_saved": "flash.ai_report_saved",
    "report_started": "flash.report_started",
    "admin_created": "flash.admin_created",
    "admin_role_updated": "flash.admin_role_updated",
    "admin_password_reset": "flash.admin_password_reset",
    "admin_status_updated": "flash.admin_status_updated",
}

STATUS_LABELS = {
    "pending": "audit.status.pending",
    "running": "audit.status.running",
    "success": "audit.status.success",
    "denied": "audit.status.denied",
    "error": "audit.status.error",
    "failed": "audit.status.failed",
    "interrupted": "audit.status.interrupted",
    "skipped": "audit.status.skipped",
}

EVENT_LABELS = {
    "mcp_tool": "audit.event.mcp_tool",
    "auth_failure": "audit.event.auth_failure",
    "mysql_export": "audit.event.mysql_export",
    "mysql_auth": "audit.event.mysql_auth",
    "credential_lifecycle": "audit.event.credential_lifecycle",
    "exchange": "audit.event.exchange",
    "token_issued": "audit.event.token_issued",
    "token_scope_changed": "audit.event.token_scope_changed",
    "setting_change": "audit.event.setting_change",
    "policy_change": "audit.event.policy_change",
    "admin_login": "audit.event.admin_login",
    "admin_account": "audit.event.admin_account",
    "portal_security": "audit.event.portal_security",
    "ai_report": "audit.event.ai_report",
}


def _localized_labels(mapping: dict[str, str]) -> dict[str, str]:
    return {code: t(key) for code, key in mapping.items()}


# Pages rendered from a POST-only path (validation errors) still need a GET target
# for the language switch; map each such path back to the page the form lives on.
_POST_RENDER_GET_PATTERNS = (
    (re.compile(r"^/admin/settings(?:/.*)?$"), "/admin/settings"),
    (re.compile(r"^/admin/tokens/new$"), "/admin/tokens"),
    (re.compile(r"^/admin/tokens/(\d+)/(?:scope|policy)$"), r"/admin/tokens/{id}/edit"),
    (re.compile(r"^/admin/tokens/\d+/(?:enable|disable|delete)$"), "/admin/tokens"),
    (re.compile(r"^/admin/datasources/(\d+)/databases/[^/]+/policy$"), r"/admin/datasources/{id}/policy"),
    (re.compile(r"^/admin/datasources/(\d+)/masking/.*$"), r"/admin/datasources/{id}/policy"),
    (re.compile(r"^/admin/datasources/\d+/(?:test|delete)$"), "/admin/datasources"),
    (re.compile(r"^/admin/credentials/(\d+)/source-ip$"), r"/admin/credentials/{id}/edit"),
    (re.compile(r"^/admin/credentials/\d+/(?:renew|revoke)$"), "/admin/credentials"),
    (re.compile(r"^/admin/short-credentials/\d+/revoke$"), "/admin/short-credentials"),
    (re.compile(r"^/admin/reports/run$"), "/admin/reports"),
    (re.compile(r"^/admin/admins(?:/.*)?$"), "/admin/admins"),
    (re.compile(r"^/admin/logout$"), "/admin"),
)


def _post_render_get_path(path: str) -> str | None:
    for pattern, target in _POST_RENDER_GET_PATTERNS:
        match = pattern.match(path)
        if match is None:
            continue
        if "{id}" in target:
            return target.replace("{id}", match.group(1))
        return target
    return None


def _language_url(request: Request, locale: str) -> str:
    params = dict(request.query_params)
    params.pop("lang", None)
    path = request.url.path
    if request.method != "GET":
        mapped = _post_render_get_path(path)
        if mapped is not None:
            path = mapped
            params = {}
    params["lang"] = locale
    return f"{path}?{urlencode(params)}"


templates.env.globals["language_url"] = _language_url
templates.env.globals["deny_label"] = translate_deny_reason
templates.env.globals["health_error"] = translate_health_error


def qr_svg(data: str) -> str:
    """Inline SVG QR code, so the CSP needs neither external images nor scripts."""
    image = qrcode.make(
        data,
        image_factory=qrcode.image.svg.SvgPathImage,
        box_size=10,
        border=2,
    )
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


def message_context(request: Request) -> dict[str, Any]:
    """Map ?msg=<code> to a fixed message; never render arbitrary text."""
    code = request.query_params.get("msg", "")
    key = MESSAGES.get(code)
    text = t(key) if key else None
    extra = ""
    if text and request.query_params.get("n"):
        n = request.query_params["n"]
        if code == "connection_ok":
            extra = t("flash.connection_ok_extra", n=n)
        elif code == "cleanup_done":
            extra = t("flash.cleanup_done_extra", n=n)
    return {"msg": text, "msg_extra": extra}


def render(
    request: Request,
    name: str,
    context: dict[str, Any] | None = None,
    status_code: int = 200,
) -> Response:
    values: dict[str, Any] = {
        "request": request,
        "status_labels": _localized_labels(STATUS_LABELS),
        "event_labels": _localized_labels(EVENT_LABELS),
        "t": t,
        "locale": get_locale(),
        "js_messages": js_messages(),
    }
    values.update(context or {})
    if "error" in values and isinstance(values["error"], str):
        values["error"] = translate_error(values["error"])
    return templates.TemplateResponse(
        request=request,
        name=name,
        context=values,
        status_code=status_code,
    )


def render_error(
    request: Request,
    status_code: int,
    title: str,
    message: str,
    session: Any = None,
) -> Response:
    if session is None:
        try:
            session = read_session(request, request.app.state.services)
        except Exception:  # noqa: BLE001 - render without navigation when no app/services exist
            session = None
    return render(
        request,
        "error.html",
        {
            "session": session,
            "title": title,
            "message": translate_error(message),
            "status_code": status_code,
        },
        status_code=status_code,
    )


def render_login(
    request: Request,
    error: str | None = None,
    status_code: int = 200,
    username: str = "",
    next_url: str = "",
) -> Response:
    return render(
        request,
        "login.html",
        {
            "session": None,
            "error": translate_error(error) if error else error,
            "username": username,
            "next_url": next_url,
            **message_context(request),
        },
        status_code=status_code,
    )


def render_mfa_login(
    request: Request,
    error: str | None = None,
    status_code: int = 200,
    next_url: str = "",
) -> Response:
    return render(
        request,
        "login_mfa.html",
        {
            "session": None,
            "error": translate_error(error) if error else error,
            "next_url": next_url,
            **message_context(request),
        },
        status_code=status_code,
    )
