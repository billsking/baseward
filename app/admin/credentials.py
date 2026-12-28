"""Admin credentials routes."""

from __future__ import annotations

from math import ceil
from datetime import datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.admin.common import (
    CREDENTIAL_PAGE_SIZE,
    CREDENTIAL_PAGE_SIZE_MAX,
    _client_ip,
    _current,
    _int_field,
    _not_found,
    _page,
    _secured_form,
    _services,
)
from app.admin.onetime import (
    CREDENTIAL_ONCE_COOKIE,
    clear_once_cookie,
    set_once_cookie,
    take_once_cookie,
)
from app.admin.rendering import (
    message_context,
)
from app.clock import utcnow
from app.credentials.service import CREDENTIAL_KIND_LONG, CREDENTIAL_KIND_SHORT
from app.datasources import databases as databases_module
from app.errors import (
    NotFound,
    ValidationError,
)
from app.i18n import t
from app.security.admin_rbac import can_grant_unmasked_export
from app.tokens.scope import UNRESTRICTED

router = APIRouter()


async def _credential_form_context(
    services,
    selected_token_id: int = 0,
    selected_datasource_id: int = 0,
    client_ip: str = "",
) -> dict:
    """Issue-form context: datasource and target database are filtered by the selected token's scope."""
    datasources = [item for item in await services.datasources.list_all() if item.enabled]
    tokens = await services.tokens.export_options()
    token = next(
        (row for row in tokens if row.id == selected_token_id),
        tokens[0] if tokens else None,
    )
    scope = await services.tokens.scope_for(token.id) if token else UNRESTRICTED
    visible = [ds for ds in datasources if scope.allows_datasource(ds.id)]
    selected = next(
        (ds for ds in visible if ds.id == selected_datasource_id),
        visible[0] if visible else None,
    )
    database_options = []
    selected_database = ""
    if selected is not None:
        exposed, policies = await databases_module.exposed_and_policies(
            services.session_factory, selected
        )
        database_options = databases_module.available_databases(
            sorted(exposed), policies, scope, selected.id
        )
        names = [item.name for item in database_options]
        selected_database = (
            selected.default_database
            if selected.default_database in names
            else (names[0] if names else "")
        )
    ttl_max = services.settings.long_credential_max_days
    return {
        "tokens": tokens,
        "datasources": visible,
        "database_options": database_options,
        "short_ttl_minutes": services.settings.short_credential_ttl_minutes,
        "long_max_days": ttl_max,
        "allow_unmasked_export": services.settings.allow_unmasked_export,
        "selected_token_id": token.id if token else 0,
        "selected_datasource_id": selected.id if selected else 0,
        "selected_database": selected_database,
        "client_ip": client_ip,
    }


def _export_endpoint(settings) -> tuple[str, int]:
    host = settings.mysql_export_host
    if host in {"0.0.0.0", "::", ""}:
        host = t("credential.gateway_placeholder")
    return host, settings.mysql_export_port


async def _credential_list(request: Request, *, short: bool) -> Response:
    services = _services(request)
    session = await _current(request)
    params = request.query_params
    page = max(1, _int_field(params, "page", 1))
    page_size = _int_field(params, "page_size", CREDENTIAL_PAGE_SIZE)
    page_size = min(max(page_size, 1), CREDENTIAL_PAGE_SIZE_MAX)
    search = params.get("q", "").strip()[:128]
    statuses = ["active", "expired", "revoked", "token_disabled", "token_expired"]
    if not short:
        statuses.append("datasource_disabled")
    status = params.get("status", "")
    if status not in statuses:
        status = ""
    service = services.short_credentials if short else services.credentials
    rows, total, page = await service.list_page(page, page_size, search=search, status=status)
    name = "short_credentials" if short else "credentials"
    path = "/admin/short-credentials" if short else "/admin/credentials"

    def page_url(number):
        args = {"page": number, "page_size": page_size, "q": search, "status": status}
        return path + "?" + urlencode(args)

    return _page(
        request,
        name + ".html",
        {
            "session": session,
            "page_title": t("page." + name),
            "search_key": name + ".search",
            "path": path,
            "search": search,
            "status": status,
            "statuses": statuses,
            "rows": rows,
            "total": total,
            "page": page,
            "pages": max(1, ceil(total / page_size)),
            "page_size": page_size,
            "prev_url": page_url(page - 1),
            "next_url": page_url(page + 1),
            "export_enabled": services.settings.mysql_export_enabled,
            **message_context(request),
        },
    )


@router.get("/credentials")
async def credentials_page(request: Request) -> Response:
    return await _credential_list(request, short=False)


@router.get("/credentials/new")
async def credential_new_page(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    token_id = _int_field(request.query_params, "token_id")
    datasource_id = _int_field(request.query_params, "datasource_id")
    if datasource_id:
        try:
            await services.datasources.get(datasource_id)
        except NotFound as exc:
            return _not_found(request, exc)
    context = await _credential_form_context(
        services, token_id, datasource_id, client_ip=_client_ip(request)
    )
    return _page(
        request,
        "credentials_new.html",
        {
            "session": session,
            "page_title": t("page.credential_new"),
            "export_enabled": services.settings.mysql_export_enabled,
            **context,
            **message_context(request),
        },
    )


@router.get("/credentials/options")
async def credential_options(request: Request) -> Response:
    await _current(request)
    params = request.query_params
    token_id = _int_field(params, "token_id")
    context = await _credential_form_context(
        _services(request), token_id, _int_field(params, "datasource_id")
    )
    if not token_id or context["selected_token_id"] != token_id:
        return JSONResponse({"error": "token_unavailable"}, status_code=400)
    return JSONResponse({
        "datasources": [{"id": ds.id, "name": ds.name} for ds in context["datasources"]],
        "datasource_id": context["selected_datasource_id"],
        "databases": [item.name for item in context["database_options"]],
        "database": context["selected_database"],
    }, headers={"Cache-Control": "no-store"})


@router.post("/credentials/new")
async def credential_issue(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    token_id = _int_field(form, "token_id")
    datasource_id = _int_field(form, "datasource_id")
    database_input = str(form.get("default_database") or "").strip()
    kind = str(form.get("kind") or CREDENTIAL_KIND_SHORT).strip().lower()
    username_input = str(form.get("username") or "").strip()
    ttl_days_input = str(form.get("ttl_days") or "").strip()
    source_input = str(form.get("source_ip") or "").strip()
    unmask = form.get("unmask") in {"1", "on", "true"}
    client_ip = _client_ip(request)
    error = None
    if unmask and not can_grant_unmasked_export(session.role):
        error = t("error.admin.unmask_super_only")
    account = password = None
    if error is None:
        try:
            account, password = await services.credentials.issue(
                token_id=token_id,
                datasource_id=datasource_id,
                database=database_input,
                kind=kind,
                username=username_input,
                ttl_days=ttl_days_input or None,
                admin_username=session.username,
                client_ip=client_ip,
                source_ip=source_input or None,
                unmask=unmask,
            )
        except (ValidationError, NotFound) as exc:
            error = str(exc)
    if error is not None:
        context = await _credential_form_context(services, token_id, datasource_id, client_ip)
        return _page(
            request,
            "credentials_new.html",
            {
                "session": session,
                "page_title": t("page.credential_new"),
                "export_enabled": services.settings.mysql_export_enabled,
                "error": error,
                "values": {
                    "kind": kind,
                    "username": username_input,
                    "ttl_days": ttl_days_input,
                    "token_id": token_id,
                    "datasource_id": datasource_id,
                    "default_database": database_input,
                    "source_ip": source_input,
                    "unmask": unmask,
                },
                **context,
            },
            status_code=400,
        )

    datasource = await services.datasources.get(datasource_id)
    credential = await services.credentials.get_active(account)
    target_database = (
        credential.default_database if credential is not None else database_input
    )
    expires_at = credential.expires_at if credential is not None else utcnow()
    response = RedirectResponse("/admin/credentials/issued", status_code=303)
    set_once_cookie(
        response,
        CREDENTIAL_ONCE_COOKIE,
        {
            "account": account,
            "password": password,
            "kind": credential.kind if credential is not None else kind,
            "datasource_name": datasource.name,
            "database": target_database,
            "source_ip": credential.source_ip if credential else "",
            "mask_mode": credential.mask_mode if credential else "inherit",
            "expires_at": expires_at.isoformat(),
        },
        services,
    )
    return response


def _issued_page_context(
    services,
    *,
    account: str,
    password: str,
    kind: str,
    datasource_name: str,
    database: str,
    source_ip: str,
    mask_mode: str,
    expires_at: datetime,
) -> dict:
    host, port = _export_endpoint(services.settings)
    url = f"mysql+pymysql://{account}:{password}@{host}:{port}/{database}"
    return {
        "page_title": t("page.credential_issued"),
        "account": account,
        "password": password,
        "kind": kind,
        "datasource_name": datasource_name,
        "source_ip": source_ip,
        "mask_mode": mask_mode,
        "database": database,
        "database_notice": t("credential.database_notice", db=database),
        "expires_at": expires_at,
        "mysql_snippet": (
            f"mysql -h {host} -P {port} -u {account} "
            f"-p'{password}' {database}"
        ),
        "pandas_snippet": (
            'import pandas as pd\n'
            f'pd.read_sql("SELECT * FROM users LIMIT 100", "{url}")'
        ),
        "sqlalchemy_snippet": (
            "from sqlalchemy import create_engine\n"
            f'engine = create_engine("{url}")'
        ),
        "jdbc_snippet": (
            f"jdbc:mysql://{host}:{port}/{database}"
            f"?user={account}&password={password}"
        ),
    }


@router.get("/credentials/issued")
async def credential_issued_page(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    data = take_once_cookie(request, CREDENTIAL_ONCE_COOKIE, services)
    if (
        not data
        or not isinstance(data.get("account"), str)
        or not isinstance(data.get("password"), str)
        or not isinstance(data.get("database"), str)
    ):
        response = RedirectResponse("/admin/credentials", status_code=303)
        if request.cookies.get(CREDENTIAL_ONCE_COOKIE):
            clear_once_cookie(response, CREDENTIAL_ONCE_COOKIE)
        return response
    try:
        expires_at = datetime.fromisoformat(str(data.get("expires_at") or ""))
    except ValueError:
        expires_at = utcnow()
    context = _issued_page_context(
        services,
        account=data["account"],
        password=data["password"],
        kind=str(data.get("kind") or CREDENTIAL_KIND_SHORT),
        datasource_name=str(data.get("datasource_name") or ""),
        database=data["database"],
        source_ip=str(data.get("source_ip") or ""),
        mask_mode=str(data.get("mask_mode") or "inherit"),
        expires_at=expires_at,
    )
    response = _page(
        request,
        "credentials_issued.html",
        {"session": session, **context, **message_context(request)},
    )
    clear_once_cookie(response, CREDENTIAL_ONCE_COOKIE)
    return response


@router.get("/credentials/{credential_id}/edit")
async def credential_edit_page(request: Request, credential_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    try:
        credential = await services.credentials.get_view(credential_id)
    except NotFound as exc:
        return _not_found(request, exc)
    if credential.kind != CREDENTIAL_KIND_LONG:
        return _not_found(request, NotFound(t("error.credential.long_only")))
    return _page(
        request,
        "credentials_edit.html",
        {
            "session": session,
            "page_title": t("page.credential_edit"),
            "credential": credential,
            **message_context(request),
        },
    )


@router.post("/credentials/{credential_id}/source-ip")
async def credential_source_ip_update(request: Request, credential_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    source_ip = str(form.get("source_ip") or "").strip()
    try:
        await services.credentials.update_source_ip(
            credential_id, source_ip, session.username, _client_ip(request)
        )
    except NotFound as exc:
        return _not_found(request, exc)
    except ValidationError as exc:
        try:
            credential = await services.credentials.get_view(credential_id)
        except NotFound as not_found:
            return _not_found(request, not_found)
        if credential.kind != CREDENTIAL_KIND_LONG:
            return _not_found(request, NotFound(t("error.credential.long_only")))
        return _page(
            request,
            "credentials_edit.html",
            {
                "session": session,
                "page_title": t("page.credential_edit"),
                "credential": credential,
                "error": str(exc),
                "values": {"source_ip": source_ip},
            },
            status_code=400,
        )
    return RedirectResponse(
        "/admin/credentials?msg=credential_source_ip_updated", status_code=302
    )


@router.post("/credentials/{credential_id}/renew")
async def credential_renew(request: Request, credential_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.credentials.renew(
            credential_id, session.username, _client_ip(request)
        )
    except NotFound as exc:
        return _not_found(request, exc)
    except ValidationError:
        return RedirectResponse(
            "/admin/credentials?msg=credential_renew_denied", status_code=302
        )
    return RedirectResponse("/admin/credentials?msg=credential_renewed", status_code=302)


@router.post("/credentials/{credential_id}/revoke")
async def credential_revoke(request: Request, credential_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.credentials.revoke(
            credential_id, session.username, _client_ip(request)
        )
    except NotFound as exc:
        return _not_found(request, exc)
    return RedirectResponse("/admin/credentials?msg=credential_revoked", status_code=302)


@router.get("/short-credentials")
async def short_credentials_page(request: Request) -> Response:
    return await _credential_list(request, short=True)


@router.post("/short-credentials/{credential_id}/revoke")
async def short_credential_revoke(request: Request, credential_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.short_credentials.revoke(
            credential_id, session.username, _client_ip(request)
        )
    except NotFound as exc:
        return _not_found(request, exc)
    return RedirectResponse(
        "/admin/short-credentials?msg=short_credential_revoked", status_code=302
    )
