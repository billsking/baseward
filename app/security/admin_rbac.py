"""Role-based access control for the admin console.

Roles:
- ``super_admin``: everything, including admin accounts, global settings, audit cleanup,
  and plaintext (unmasked) export grants.
- ``operator``: day-to-day datasource, token, credential, masking and AI-report work,
  plus read-only views. Cannot touch admin accounts, global settings, or plaintext export.
- ``auditor``: read-only views of datasources, tokens, credentials, audit logs and reports,
  plus self-service password and MFA management. Cannot issue or trigger anything.

Enforcement is mounted as a router-level FastAPI dependency on every admin router in
``app/admin/routes.py`` so no individual handler can forget it. Unclassified non-GET
paths default to super_admin only (fail closed when new routes are added).
"""

from __future__ import annotations

import logging
import re

from fastapi import Request

from app.errors import AdminForbidden
from app.i18n import t
from app.netip import client_ip_from_scope
from app.security.admin_auth import require_admin

logger = logging.getLogger(__name__)

ROLE_SUPER_ADMIN = "super_admin"
ROLE_OPERATOR = "operator"
ROLE_AUDITOR = "auditor"
ADMIN_ROLES = (ROLE_SUPER_ADMIN, ROLE_OPERATOR, ROLE_AUDITOR)

PUBLIC_ADMIN_PATHS = frozenset({"/admin/login", "/admin/login/mfa"})

GLOBAL_SETTINGS_POST_PATHS = frozenset(
    {
        "/admin/settings/retention",
        "/admin/settings/cleanup",
        "/admin/settings/datasource-health",
        "/admin/settings/allowlist",
        "/admin/settings/ai-report",
    }
)

CREDENTIAL_RESTRICTED_GET_PATHS = frozenset(
    {"/admin/credentials/new", "/admin/credentials/issued"}
)

_EDIT_PAGE_RE = re.compile(
    r"^/admin/(?:"
    r"datasources/new"
    r"|datasources/\d+/edit"
    r"|tokens/\d+/edit"
    r"|credentials/\d+/edit"
    r")$"
)

_JSON_GET_RE = re.compile(
    r"^/admin/(?:"
    r"credentials/options"
    r"|tokens/scope/[^/]+"
    r"|tokens/\d+/scope"
    r"|datasources/\d+/databases"
    r"|datasources/\d+/metadata/(?:tables|columns)"
    r")$"
)

_JSON_POST_RE = re.compile(
    r"^/admin/(?:"
    r"tokens/scope/(?:resolve|simulate)"
    r"|datasources/new/databases/refresh"
    r"|datasources/\d+/databases/refresh"
    r")$"
)


def normalize_role(value: str | None) -> str:
    """Unknown or missing values map to super_admin only for legacy pre-0.1.0 rows/cookies.

    Live role assignments are validated against ``ADMIN_ROLES`` on write, so a stored role
    can never be an unrecognized string.
    """
    return value if value in ADMIN_ROLES else ROLE_SUPER_ADMIN


def can_manage_admins(role: str) -> bool:
    return normalize_role(role) == ROLE_SUPER_ADMIN


def can_manage_global_settings(role: str) -> bool:
    return normalize_role(role) == ROLE_SUPER_ADMIN


def can_write_resources(role: str) -> bool:
    return normalize_role(role) in (ROLE_SUPER_ADMIN, ROLE_OPERATOR)


def can_grant_unmasked_export(role: str) -> bool:
    return normalize_role(role) == ROLE_SUPER_ADMIN


def is_path_allowed(role: str, method: str, path: str) -> bool:
    """Decide whether ``role`` may call ``method path`` under ``/admin`` (pure function)."""
    if path == "/admin/access" or path.startswith("/admin/access/"):
        return role == ROLE_SUPER_ADMIN
    role = normalize_role(role)
    method = (method or "GET").upper()

    if path in PUBLIC_ADMIN_PATHS or path.startswith("/admin/static"):
        return True
    if path == "/admin/logout":
        return True

    if method == "GET":
        if path == "/admin/admins" or path.startswith("/admin/admins/"):
            return can_manage_admins(role)
        # Self-service settings page and MFA pages are available to every signed-in role;
        # the template hides global-settings sections from non-super-admins.
        if path == "/admin/settings" or path.startswith("/admin/settings/"):
            return True
        if (
            path in CREDENTIAL_RESTRICTED_GET_PATHS
            or _EDIT_PAGE_RE.match(path) is not None
        ):
            return can_write_resources(role)
        return True

    # Non-GET requests below this point.
    if path == "/admin/settings/password":
        return True
    if path.startswith("/admin/settings/mfa/"):
        # Self-service MFA handlers bind every read/write to session.admin_id and verify
        # the current password or TOTP code.
        return True
    if path in GLOBAL_SETTINGS_POST_PATHS:
        return can_manage_global_settings(role)
    if path == "/admin/admins" or path.startswith("/admin/admins/"):
        return can_manage_admins(role)
    if (
        path.startswith("/admin/datasources")
        or path.startswith("/admin/tokens")
        or path.startswith("/admin/credentials")
        or path.startswith("/admin/short-credentials")
        or path == "/admin/reports/run"
    ):
        return can_write_resources(role)
    # Fail closed: new or unclassified admin write endpoints are super_admin-only until classified.
    return can_manage_global_settings(role)


def is_json_admin_path(method: str, path: str) -> bool:
    """Paths whose callers (fetch() scripts) expect JSON errors rather than HTML pages."""
    method = (method or "GET").upper()
    if method == "GET":
        return _JSON_GET_RE.match(path) is not None
    if method == "POST":
        return _JSON_POST_RE.match(path) is not None
    return False


def _client_ip(request: Request, services) -> str:
    return client_ip_from_scope(
        request.scope, getattr(services, "trusted_proxies", ())
    )


async def require_admin_access(request: Request) -> None:
    """Router-level dependency enforcing authentication and RBAC on admin routes."""
    path = request.url.path
    if path in PUBLIC_ADMIN_PATHS or path.startswith("/admin/static"):
        return

    services = request.app.state.services
    session = await require_admin(request, services)
    if is_path_allowed(session.role, request.method, path):
        return

    logger.warning(
        "RBAC 拒绝管理员操作 username=%s role=%s method=%s path=%s",
        session.username,
        session.role,
        request.method,
        path,
    )
    try:
        await services.audit.record_admin_account(
            action="rbac_denied",
            target_username=session.username,
            detail=f"{request.method} {path}: role {session.role} not permitted",
            actor_username=session.username,
            client_ip=_client_ip(request, services),
            status="denied",
        )
    except Exception:  # noqa: BLE001 - a 403 must not turn into a 500 when audit hiccups
        logger.warning("RBAC 拒绝审计写入失败", exc_info=True)
    raise AdminForbidden(t("error.admin_forbidden"))
