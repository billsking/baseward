"""Admin common helpers."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from app.admin.rendering import (
    render,
    render_error,
)
from app.clock import SHANGHAI
from app.errors import (
    AdminUnauthorized,
    NotFound,
)
from app.i18n import t, translate_error
from app.netip import client_ip_from_scope
from app.security.admin_auth import (
    AdminSession,
    require_admin,
    verify_csrf,
)
from app.services import Services

AUDIT_PAGE_SIZE = 50
REPORT_PAGE_SIZE = 20
SCOPE_PAYLOAD_LIMIT = 2_000_000
SCOPE_NAME_LIMIT = 128
SCOPE_PAGE_SIZE_DEFAULT = 50
SCOPE_PAGE_SIZE_MAX = 200
SCOPE_RESOLVE_LIMIT = 2000
SUGGEST_LIMIT = 50
CREDENTIAL_PAGE_SIZE = 20
CREDENTIAL_PAGE_SIZE_MAX = 100


def _services(request: Request) -> Services:
    return request.app.state.services


def safe_next_path(value: str | None, fallback: str = "/admin") -> str:
    """Only allow same-site admin paths as post-login destinations."""
    if not value:
        return fallback
    candidate = value.strip()
    if (
        not (
            candidate == "/admin"
            or candidate.startswith("/admin/")
            or candidate.startswith("/admin?")
        )
        or candidate.startswith("//")
        or "\\" in candidate
        or any(ord(ch) < 32 for ch in candidate)
    ):
        return fallback
    if candidate.startswith("/admin/login") or candidate.startswith("/admin/logout"):
        return fallback
    return candidate


async def _current(request: Request) -> AdminSession:
    return await require_admin(request, _services(request))


async def _secured_form(request: Request, session: AdminSession):
    form = await request.form()
    verify_csrf(session, str(form.get("_csrf") or ""))
    return form


def _int_field(form, name: str, default: int = 0) -> int:
    try:
        return int(str(form.get(name) or "").strip())
    except (TypeError, ValueError):
        return default


async def _metadata_denied(request: Request) -> Response | None:
    try:
        await _current(request)
    except AdminUnauthorized:
        return JSONResponse(
            {"error": {"code": "UNAUTHORIZED", "message": translate_error("未登录或会话已过期")}},
            status_code=401,
        )
    return None


def _metadata_error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": translate_error(message)}},
        status_code=status_code,
    )


def _name_param(request: Request, name: str) -> str | None:
    value = (request.query_params.get(name) or "").strip()
    if not value or len(value) > SCOPE_NAME_LIMIT:
        return None
    return value


def _suggest_term(request: Request) -> str | None:
    term = (request.query_params.get("q") or "").strip()
    if len(term) > SCOPE_NAME_LIMIT:
        return None
    return term


def _query_int(
    request: Request, name: str, default: int, minimum: int, maximum: int
) -> int | None:
    raw = (request.query_params.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return None
    if value < minimum or value > maximum:
        return None
    return value


def _query_term(request: Request) -> str | None:
    raw = request.query_params.get("q")
    if raw is None:
        return ""
    term = raw.strip()
    if len(term) > SCOPE_NAME_LIMIT:
        return None
    return term


def _query_name(request: Request, name: str) -> tuple[bool, str | None]:
    raw = request.query_params.get(name)
    if raw is None or not raw.strip():
        return True, None
    value = _name_param(request, name)
    return value is not None, value


def _page(request: Request, name: str, context: dict, status_code: int = 200) -> Response:
    return render(request, name, context, status_code=status_code)


def _not_found(request: Request, exc: NotFound) -> Response:
    return render_error(request, 404, t("error.not_found"), str(exc))


def _client_ip(request: Request) -> str:
    """Admin-side source IP: same rule as MCP, X-Forwarded-For is trusted only from a trusted proxy."""
    services = _services(request)
    return client_ip_from_scope(
        request.scope, getattr(services, "trusted_proxies", ())
    )


def _parse_local_datetime(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            local = datetime.strptime(value, fmt).replace(tzinfo=SHANGHAI)
            return local.astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError:
            continue
    return None
