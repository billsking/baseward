"""Admin account management routes (super_admin only, enforced by router RBAC dependency)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from app.admin.common import _client_ip, _current, _page, _secured_form, _services
from app.admin.rendering import message_context
from app.errors import NotFound, ValidationError
from app.i18n import t
from app.security import admin_accounts

logger = logging.getLogger(__name__)

router = APIRouter()


async def _render(
    request: Request,
    services,
    session,
    *,
    error: str | None = None,
    error_admin_id: int | None = None,
    status_code: int = 200,
) -> Response:
    admins = await admin_accounts.list_admins(services.session_factory)
    context = {
        "session": session,
        "page_title": t("page.admins"),
        "admins": admins,
        "roles": admin_accounts.ADMIN_ROLES,
        "role_labels": {
            role: t(f"admin.role.{role}") for role in admin_accounts.ADMIN_ROLES
        },
        "error_admin_id": error_admin_id,
        **message_context(request),
    }
    if error is not None:
        context["error"] = error
    return _page(request, "admins.html", context, status_code=status_code)


@router.get("/admins")
async def admins_page(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    return await _render(request, services, session)


@router.post("/admins/new")
async def admins_create(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    password = str(form.get("password") or "")
    confirm = str(form.get("confirm_password") or "")
    error = None
    if password != confirm:
        error = t("error.admin.password_mismatch")
    if error is None:
        try:
            row = await admin_accounts.create_admin(
                services.session_factory,
                username=str(form.get("username") or ""),
                password=password,
                role=str(form.get("role") or ""),
                actor_username=session.username,
            )
            await services.audit.record_admin_account(
                action="admin_create",
                target_username=row.username,
                detail=f"created account with role={row.role}",
                actor_username=session.username,
                client_ip=_client_ip(request),
            )
        except ValidationError as exc:
            error = str(exc)
    if error is None:
        return RedirectResponse("/admin/admins?msg=admin_created", status_code=303)
    return await _render(request, services, session, error=error, status_code=400)


@router.post("/admins/{admin_id}/role")
async def admins_role(request: Request, admin_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    error = None
    try:
        username, diff, changed = await admin_accounts.change_role(
            services.session_factory,
            admin_id=admin_id,
            role=str(form.get("role") or ""),
            actor_admin_id=session.admin_id,
        )
        if changed:
            await services.audit.record_admin_account(
                action="admin_role",
                target_username=username,
                detail=diff,
                actor_username=session.username,
                client_ip=_client_ip(request),
            )
    except (ValidationError, NotFound) as exc:
        error = str(exc)
    if error is None:
        return RedirectResponse("/admin/admins?msg=admin_role_updated", status_code=303)
    return await _render(
        request, services, session, error=error, error_admin_id=admin_id, status_code=400
    )


@router.post("/admins/{admin_id}/status")
async def admins_status(request: Request, admin_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    enabled = str(form.get("enabled") or "") in {"1", "true", "on"}
    error = None
    try:
        username, diff, changed = await admin_accounts.set_enabled(
            services.session_factory,
            admin_id=admin_id,
            enabled=enabled,
            actor_admin_id=session.admin_id,
        )
        if changed:
            await services.audit.record_admin_account(
                action="admin_enable" if enabled else "admin_disable",
                target_username=username,
                detail=diff,
                actor_username=session.username,
                client_ip=_client_ip(request),
            )
    except (ValidationError, NotFound) as exc:
        error = str(exc)
    if error is None:
        return RedirectResponse("/admin/admins?msg=admin_status_updated", status_code=303)
    return await _render(
        request, services, session, error=error, error_admin_id=admin_id, status_code=400
    )


@router.post("/admins/{admin_id}/password")
async def admins_password(request: Request, admin_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    password = str(form.get("password") or "")
    confirm = str(form.get("confirm_password") or "")
    error = None
    if password != confirm:
        error = t("error.admin.password_mismatch")
    if error is None:
        try:
            username, _ = await admin_accounts.reset_password(
                services.session_factory,
                admin_id=admin_id,
                new_password=password,
            )
            await services.audit.record_admin_account(
                action="admin_password",
                target_username=username,
                detail="password reset by super admin; sessions and device trust revoked",
                actor_username=session.username,
                client_ip=_client_ip(request),
            )
        except (ValidationError, NotFound) as exc:
            error = str(exc)
    if error is None:
        return RedirectResponse("/admin/admins?msg=admin_password_reset", status_code=303)
    return await _render(
        request, services, session, error=error, error_admin_id=admin_id, status_code=400
    )
