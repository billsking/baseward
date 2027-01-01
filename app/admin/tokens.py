"""Admin tokens routes."""

from __future__ import annotations

import logging
from math import ceil
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.admin.common import (
    SCOPE_NAME_LIMIT,
    SCOPE_PAGE_SIZE_DEFAULT,
    SCOPE_PAGE_SIZE_MAX,
    SCOPE_PAYLOAD_LIMIT,
    SCOPE_RESOLVE_LIMIT,
    _client_ip,
    _current,
    _int_field,
    _metadata_denied,
    _metadata_error,
    _name_param,
    _not_found,
    _page,
    _parse_local_datetime,
    _query_int,
    _query_name,
    _query_term,
    _secured_form,
    _services,
)
from app.admin.onetime import (
    TOKEN_ONCE_COOKIE,
    clear_once_cookie,
    set_once_cookie,
    take_once_cookie,
)
from app.admin.rendering import (
    message_context,
    render_error,
)
from app.clock import utcnow
from app.datasources import databases as databases_module
from app.security.admin_rbac import can_grant_unmasked_export
from app.errors import (
    AdminUnauthorized,
    CSRFError,
    NotFound,
    ScopeConflictError,
    ValidationError,
)
from app.i18n import t, translate_error
from app.masking.rules import detect_auto
from app.query.simulation import simulate
from app.security.admin_auth import (
    verify_csrf,
)
from app.tokens.history import validate_reason
from app.tokens.scope import UNRESTRICTED, TokenScope

logger = logging.getLogger(__name__)

router = APIRouter()


def _reason_for_retry(form) -> str:
    try:
        return validate_reason(str(form.get("reason") or ""))
    except ValidationError:
        return ""


def _parse_scope(form) -> TokenScope:
    raw = str(form.get("scope_payload") or "").strip()
    if not raw:
        raise ValidationError("授权范围格式不正确，请重新选择")
    if len(raw) > SCOPE_PAYLOAD_LIMIT:
        raise ValidationError("授权范围过大，请减少选择")
    try:
        scope = TokenScope.from_json(raw)
    except ValueError as exc:
        raise ValidationError("授权范围格式不正确，请重新选择") from exc
    # Older forms can submit a concrete allowlist without the mode radio.
    mode = form.get("scope_ds_mode", "specified")
    if mode != ("specified" if scope.restricted else "all"):
        raise ValidationError("授权范围格式不正确，请重新选择")
    return scope if scope.restricted else UNRESTRICTED


def _parse_scope_version(form) -> int:
    raw = str(form.get("scope_version") or "").strip()
    if not raw or not raw.isdigit():
        raise ValidationError(t("error.scope.version_invalid"))
    version = int(raw)
    if version > 2_147_483_647:
        raise ValidationError(t("error.scope.version_invalid"))
    return version


def _checked(form, name: str) -> bool:
    return str(form.get(name) or "").strip().lower() in {"1", "on", "true"}


async def _token_edit_page(
    request: Request,
    services,
    session,
    token_id: int,
    *,
    draft: TokenScope | None = None,
    show_saved: bool = False,
    conflict: bool = False,
    reason: str = "",
    error: str | None = None,
    status_code: int = 200,
) -> Response:
    try:
        token = await services.tokens.get(token_id)
        if getattr(token, "portal_owned", False):
            return render_error(
                request, 403, t("error.not_found"),
                "Portal-owned token: manage its grant in User Access.", session=session,
            )
        saved_scope, saved_version = await services.tokens.scope_and_version(token_id)
    except NotFound as exc:
        return _not_found(request, exc)
    shown_scope = draft if draft is not None else saved_scope
    context = {
        "session": session,
        "page_title": t("page.token_edit"),
        "token": token,
        "now": utcnow(),
        "scope_json": shown_scope.to_json(),
        "scope_version": saved_version,
        "datasources": await services.datasources.list_all(),
        **message_context(request),
    }
    if show_saved:
        context.update({
            "saved_scope_json": saved_scope.to_json(),
            "conflict": conflict,
            "reason": reason,
        })
    if error is not None:
        context["error"] = error
    return _page(request, "token_edit.html", context, status_code=status_code)


def _scope_info_summary(scope: TokenScope) -> dict:
    summary = scope.summary()
    return {
        "summary": summary,
        "restricted": scope.restricted,
        "broken": 0 in scope.datasources,
    }


async def _tokens_page_context(services, params=None) -> dict:
    params = params or {}
    search = str(params.get("q", "")).strip()[:64]
    status = params.get("status", "")
    now = utcnow()
    page_size = 50
    rows, total, page = await services.tokens.list_page(
        _int_field(params, "page", 1), page_size, search=search, status=status, now=now
    )
    def url(number):
        return "/admin/tokens?" + urlencode({"q": search, "status": status, "page": number})

    scopes = await services.tokens.scopes_for([row.id for row in rows])
    return {
        "rows": rows,
        "scope_info": {
            row.id: _scope_info_summary(scopes.get(row.id) or UNRESTRICTED)
            for row in rows
        },
        "datasources": await services.datasources.list_all(),
        "now": now, "search": search, "status": status, "total": total,
        "page": page, "pages": max(1, ceil(total / page_size)),
        "prev_url": url(page - 1), "next_url": url(page + 1),
    }


@router.get("/tokens")
async def tokens_page(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    context = await _tokens_page_context(services, request.query_params)
    once = take_once_cookie(request, TOKEN_ONCE_COOKIE, services)
    new_token = once.get("token") if once and isinstance(once.get("token"), str) else None
    response = _page(
        request,
        "tokens.html",
        {
            "session": session,
            "page_title": t("page.tokens"),
            "scope_json": "",
            "new_token": new_token,
            **context,
            **message_context(request),
        },
    )
    if request.cookies.get(TOKEN_ONCE_COOKIE):
        clear_once_cookie(response, TOKEN_ONCE_COOKIE)
    return response


@router.post("/tokens/new")
async def token_create(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    user_name = str(form.get("user_name") or "")
    actor_policy = str(form.get("actor_policy") or "ignore")
    token_kind = str(form.get("token_kind") or "access")
    raw_expires_at = str(form.get("expires_at") or "").strip()
    allow_unmasked_export = form.get("allow_unmasked_export") in {"1", "on", "true"}
    error = None
    if allow_unmasked_export and not can_grant_unmasked_export(session.role):
        error = t("error.admin.unmask_super_only")
    plaintext = None
    scope = None
    if error is None:
        try:
            scope = _parse_scope(form)
            expires_at = _parse_local_datetime(raw_expires_at)
            if raw_expires_at and expires_at is None:
                raise ValidationError(t("error.token.expiry_invalid"))
            plaintext, _ = await services.tokens.create(
                user_name,
                scope,
                actor_policy,
                token_kind,
                expires_at,
                allow_unmasked_export=allow_unmasked_export,
                admin_username=session.username, client_ip=_client_ip(request),
                reason=str(form.get("reason") or ""),
            )
        except ValidationError as exc:
            error = str(exc)
    if error is None and plaintext is not None:
        response = RedirectResponse("/admin/tokens", status_code=303)
        set_once_cookie(response, TOKEN_ONCE_COOKIE, {"token": plaintext}, services)
        return response
    context = await _tokens_page_context(services, request.query_params)
    # Re-render only a normalized, parsed scope; a truncated or invalid payload would be
    # discarded by the browser module and reset the admin's selection.
    return _page(
        request,
        "tokens.html",
        {
            "session": session,
            "page_title": t("page.tokens"),
            "new_token": None,
            "values": {
                "user_name": user_name,
                "actor_policy": actor_policy,
                "token_kind": token_kind,
                "expires_at": raw_expires_at,
                "allow_unmasked_export": allow_unmasked_export,
            },
            "reason": _reason_for_retry(form),
            "scope_json": scope.to_json() if scope is not None else "",
            "scope_default_mode": (
                "specified" if scope is None or scope.restricted else "all"
            ),
            "error": error,
            **context,
            **message_context(request),
        },
        status_code=400 if error is not None else 200,
    )


async def _scope_databases(services, datasource_id: int) -> dict[str, databases_module.DatabasePolicy]:
    return {
        p.name: p for p in await services.datasources.list_databases(datasource_id)
        if p.name.lower() not in databases_module.SYSTEM_DATABASES
    }


@router.get("/tokens/scope/databases")
async def token_scope_databases(request: Request) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    services = _services(request)
    datasource_id = _int_field(request.query_params, "datasource_id")
    if datasource_id <= 0:
        return _metadata_error("INVALID_ARGUMENT", "数据源参数不正确", 400)
    try:
        await services.datasources.get(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)
    token_id = _int_field(request.query_params, "token_id")
    scope = UNRESTRICTED
    if token_id > 0:
        scope = await services.tokens.scope_for(token_id)
    policies = await _scope_databases(services, datasource_id)
    return JSONResponse(
        {
            "databases": [
                {
                    "name": policy.name,
                    **({"description": policy.remark} if policy.remark else {}),
                    "state": scope.database_state(datasource_id, policy.name),
                }
                for policy in policies.values()
            ]
        }
    )


@router.get("/tokens/scope/tables")
async def token_scope_tables(request: Request) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    services = _services(request)
    datasource_id = _int_field(request.query_params, "datasource_id")
    if datasource_id <= 0:
        return _metadata_error("INVALID_ARGUMENT", "数据源参数不正确", 400)
    database_ok, database = _query_name(request, "database")
    term = _query_term(request)
    offset = _query_int(request, "offset", 0, 0, 10_000_000)
    limit = _query_int(
        request, "limit", SCOPE_PAGE_SIZE_DEFAULT, 1, SCOPE_PAGE_SIZE_MAX
    )
    match = (request.query_params.get("match") or "table").strip().lower()
    if not database_ok or term is None or offset is None or limit is None:
        return _metadata_error("INVALID_ARGUMENT", "搜索或分页参数不正确", 400)
    if match not in ("table", "column"):
        return _metadata_error("INVALID_ARGUMENT", "match 必须是 table 或 column", 400)
    if match == "column" and not term:
        match = "table"
    try:
        datasource = await services.datasources.get(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)

    policies = await _scope_databases(services, datasource_id)
    if database and database not in policies:
        return _metadata_error("DATABASE_NOT_EXPOSED", t("policy.not_exposed"), 400)
    # Apply exposure before counting and paginating. Metadata collations can be
    # case-insensitive even when database names differ by case.
    params: list[object] = [database] if database else list(policies)
    placeholders = ",".join(["%s"] * len(params))
    where = [f"CAST(t.table_schema AS BINARY) IN ({placeholders})" if params else "1=0"]
    if term:
        if match == "column":
            where.append(
                "(INSTR(LOWER(t.table_name), LOWER(%s)) > 0 "
                "OR INSTR(LOWER(COALESCE(t.table_comment, '')), LOWER(%s)) > 0 "
                "OR EXISTS ("
                "SELECT 1 FROM information_schema.columns c "
                "WHERE c.table_schema = t.table_schema "
                "AND c.table_name = t.table_name "
                "AND (INSTR(LOWER(c.column_name), LOWER(%s)) > 0 "
                "OR INSTR(LOWER(COALESCE(c.column_comment, '')), LOWER(%s)) > 0)))"
            )
            params.extend([term, term, term, term])
        else:
            where.append(
                "(INSTR(LOWER(t.table_name), LOWER(%s)) > 0 "
                "OR INSTR(LOWER(COALESCE(t.table_comment, '')), LOWER(%s)) > 0)"
            )
            params.extend([term, term])
    where_sql = " AND ".join(where)

    try:
        engine = await services.pool.get(datasource)
        async with engine.connect() as conn:
            total = int(
                (
                    await conn.exec_driver_sql(
                        f"SELECT COUNT(*) FROM information_schema.tables t WHERE {where_sql}",
                        tuple(params),
                    )
                ).scalar_one()
            )
            rows = (
                await conn.exec_driver_sql(
                    "SELECT t.table_schema, t.table_name, "
                    "COALESCE(t.table_comment, '') "
                    f"FROM information_schema.tables t WHERE {where_sql} "
                    "ORDER BY t.table_schema, t.table_name LIMIT %s OFFSET %s",
                    tuple([*params, limit, offset]),
                )
            ).fetchall()
            database_rows = (
                await conn.exec_driver_sql(
                    "SELECT t.table_schema, COUNT(*) "
                    f"FROM information_schema.tables t WHERE {where_sql} "
                    "GROUP BY t.table_schema ORDER BY t.table_schema",
                    tuple(params),
                )
            ).fetchall()
            matched: dict[tuple[str, str], list[dict]] = {}
            if match == "column" and rows:
                pairs = [(str(schema), str(table)) for schema, table, _ in rows]
                placeholders = ",".join(["(%s,%s)"] * len(pairs))
                column_params: list[object] = [
                    value for pair in pairs for value in pair
                ]
                column_params.extend([term, term])
                column_rows = (
                    await conn.exec_driver_sql(
                        "SELECT table_schema, table_name, column_name, data_type "
                        "FROM information_schema.columns "
                        f"WHERE (table_schema, table_name) IN ({placeholders}) "
                        "AND (INSTR(LOWER(column_name), LOWER(%s)) > 0 "
                        "OR INSTR(LOWER(COALESCE(column_comment, '')), LOWER(%s)) > 0) "
                        "ORDER BY table_schema, table_name, ordinal_position",
                        tuple(column_params),
                    )
                ).fetchall()
                for schema, table, column, data_type in column_rows:
                    bucket = matched.setdefault((str(schema), str(table)), [])
                    if len(bucket) < 5:
                        bucket.append(
                            {"column": column, "data_type": data_type}
                        )
    except Exception:  # noqa: BLE001 - metadata read failures map to a generic 502 without leaking connection details
        logger.exception("管理端读取数据源表清单失败 datasource_id=%s", datasource_id)
        return _metadata_error("METADATA_UNAVAILABLE", "读取数据表失败，请检查数据源连接", 502)

    remarks = {p.name: p.remark for p in policies.values() if p.remark}
    has_more = offset + len(rows) < total
    return JSONResponse(
        {
            "datasource_id": datasource.id,
            "default_database": datasource.default_database,
            "tables": [
                {
                    "database": schema,
                    "table": table,
                    "comment": comment,
                    **(
                        {"matched_columns": matched.get((str(schema), str(table)), [])}
                        if match == "column"
                        else {}
                    ),
                }
                for schema, table, comment in rows
            ],
            "databases": [
                {
                    "database": schema,
                    "total": int(count),
                    **({"description": remarks[schema]} if schema in remarks else {}),
                }
                for schema, count in database_rows
            ],
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "truncated": has_more,
        }
    )


@router.get("/tokens/scope/columns")
async def token_scope_columns(request: Request) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    services = _services(request)
    datasource_id = _int_field(request.query_params, "datasource_id")
    database = _name_param(request, "database")
    table = _name_param(request, "table")
    term = _query_term(request)
    offset = _query_int(request, "offset", 0, 0, 10_000_000)
    limit = _query_int(
        request, "limit", SCOPE_PAGE_SIZE_MAX, 1, SCOPE_PAGE_SIZE_MAX
    )
    if (
        datasource_id <= 0
        or database is None
        or table is None
        or term is None
        or offset is None
        or limit is None
    ):
        return _metadata_error("INVALID_ARGUMENT", "数据源、库名、表名或分页参数不正确", 400)
    try:
        datasource = await services.datasources.get(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)

    if database not in await _scope_databases(services, datasource_id):
        return _metadata_error("DATABASE_NOT_EXPOSED", t("policy.not_exposed"), 400)
    where = "CAST(table_schema AS BINARY) = %s AND table_name = %s"
    params: list[object] = [database, table]
    if term:
        where += (
            " AND (INSTR(LOWER(column_name), LOWER(%s)) > 0 "
            "OR INSTR(LOWER(COALESCE(column_comment, '')), LOWER(%s)) > 0)"
        )
        params.extend([term, term])
    try:
        engine = await services.pool.get(datasource)
        async with engine.connect() as conn:
            total = int(
                (
                    await conn.exec_driver_sql(
                        "SELECT COUNT(*) FROM information_schema.columns "
                        f"WHERE {where}",
                        tuple(params),
                    )
                ).scalar_one()
            )
            rows = (
                await conn.exec_driver_sql(
                    "SELECT column_name, data_type, COALESCE(column_comment, '') "
                    "FROM information_schema.columns "
                    f"WHERE {where} ORDER BY ordinal_position LIMIT %s OFFSET %s",
                    tuple([*params, limit, offset]),
                )
            ).fetchall()
    except Exception:  # noqa: BLE001
        logger.exception(
            "管理端读取表字段失败 datasource_id=%s database=%s table=%s",
            datasource_id,
            database,
            table,
        )
        return _metadata_error("METADATA_UNAVAILABLE", "读取表字段失败，请检查数据源连接", 502)

    has_more = offset + len(rows) < total
    columns = []
    for name, data_type, comment in rows:
        rule = detect_auto(str(name))
        columns.append(
            {
                "column": name,
                "data_type": data_type,
                "comment": comment,
                "sensitive": rule is not None,
                "sensitivity": (rule.pattern or rule.strategy) if rule else None,
            }
        )
    return JSONResponse(
        {
            "datasource_id": datasource.id,
            "database": database,
            "table": table,
            "columns": columns,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "truncated": has_more,
        }
    )


@router.get("/tokens/scope/presets")
async def token_scope_presets(request: Request) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    services = _services(request)
    page_size = 50
    rows, total, page = await services.tokens.list_page(
        _int_field(request.query_params, "page", 1), page_size
    )
    scopes = await services.tokens.scopes_for([row.id for row in rows])
    return JSONResponse(
        {
            "page": page,
            "pages": max(1, ceil(total / page_size)),
            "tokens": [
                {
                    "id": row.id,
                    "user_name": row.user_name,
                    "enabled": bool(row.enabled),
                    "summary": _scope_info_summary(
                        scopes.get(row.id) or UNRESTRICTED
                    )["summary"],
                }
                for row in rows
            ]
        }
    )


@router.get("/tokens/{token_id}/scope")
async def token_scope_get(request: Request, token_id: int) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    services = _services(request)
    try:
        token = await services.tokens.get(token_id)
        scope, version = await services.tokens.scope_and_version(token_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "Token 不存在", 404)
    return JSONResponse(
        {
            "token_id": token.id,
            "user_name": token.user_name,
            "enabled": bool(token.enabled),
            "version": version,
            "scope": scope.to_dict(),
        }
    )


async def _scope_request(request: Request) -> dict | JSONResponse:
    try:
        session = await _current(request)
    except AdminUnauthorized:
        return JSONResponse(
            {"error": {"code": "UNAUTHORIZED", "message": translate_error("未登录或会话已过期")}},
            status_code=401,
        )
    try:
        verify_csrf(session, request.headers.get("X-CSRF-Token"))
    except CSRFError:
        return _metadata_error("CSRF_FAILED", "CSRF 校验失败", 400)
    try:
        body = await request.json()
    except (ValueError, TypeError, RecursionError):
        return _metadata_error("INVALID_ARGUMENT", "请求体不是合法 JSON", 400)
    if not isinstance(body, dict):
        return _metadata_error("INVALID_ARGUMENT", "请求体格式不正确", 400)
    datasource_id = body.get("datasource_id")
    if (
        isinstance(datasource_id, bool)
        or not isinstance(datasource_id, int)
        or datasource_id <= 0
        or datasource_id > 2**63 - 1
    ):
        return _metadata_error("INVALID_ARGUMENT", "数据源参数不正确", 400)
    return body


@router.post("/tokens/scope/simulate")
async def token_scope_simulate(request: Request) -> Response:
    body = await _scope_request(request)
    if isinstance(body, JSONResponse):
        return body
    sql = body.get("sql")
    database = body.get("database", "")
    if (
        not isinstance(sql, str) or not sql.strip() or len(sql) > 65536
        or not isinstance(database, str) or not isinstance(body.get("scope_payload"), str)
    ):
        return _metadata_error("INVALID_ARGUMENT", t("scope.invalid_simulation"), 400)
    services = _services(request)
    try:
        scope = _parse_scope(body)
        datasource = await services.datasources.get(body["datasource_id"])
    except ValidationError as exc:
        return _metadata_error("INVALID_ARGUMENT", str(exc), 400)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)
    try:
        result = await simulate(services, datasource, scope, database, sql)
    except Exception as exc:  # Never expose driver errors or the submitted SQL.
        logger.warning("Scope simulation failed (%s)", type(exc).__name__)
        return _metadata_error("SIMULATION_FAILED", t("scope.simulation_failed"), 503)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/tokens/scope/resolve")
async def token_scope_resolve(request: Request) -> Response:
    body = await _scope_request(request)
    if isinstance(body, JSONResponse):
        return body
    datasource_id = body["datasource_id"]
    items = body.get("items")
    if not isinstance(items, list) or len(items) > SCOPE_RESOLVE_LIMIT:
        return _metadata_error("INVALID_ARGUMENT", "导入条目过多或格式不正确", 400)
    parsed: list[tuple[str, str, str | None]] = []
    for item in items:
        if not isinstance(item, list) or len(item) not in (2, 3):
            return _metadata_error("INVALID_ARGUMENT", "导入条目格式不正确", 400)
        parts = [str(part).strip() for part in item]
        if any(not part or len(part) > SCOPE_NAME_LIMIT for part in parts):
            return _metadata_error("INVALID_ARGUMENT", "导入条目名称不正确", 400)
        parsed.append((parts[0], parts[1], parts[2] if len(parts) == 3 else None))
    services = _services(request)
    try:
        datasource = await services.datasources.get(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)

    policies = await _scope_databases(services, datasource_id)
    table_keys = sorted({(db, table) for db, table, _ in parsed if db in policies})
    column_keys = sorted({item for item in parsed if item[0] in policies and item[2] is not None})
    tables_found: set[tuple[str, str]] = set()
    columns_found: set[tuple[str, str, str]] = set()
    try:
        engine = await services.pool.get(datasource)
        async with engine.connect() as conn:
            if table_keys:
                placeholders = ",".join(["(%s,%s)"] * len(table_keys))
                params = [value for pair in table_keys for value in pair]
                rows = (
                    await conn.exec_driver_sql(
                        "SELECT table_schema, table_name "
                        "FROM information_schema.tables "
                        f"WHERE {databases_module.exclude_system_schemas('table_schema')} "
                        f"AND (table_schema, table_name) IN ({placeholders})",
                        tuple(params),
                    )
                ).fetchall()
                tables_found = {(str(schema), str(table)) for schema, table in rows}
            if column_keys:
                placeholders = ",".join(["(%s,%s,%s)"] * len(column_keys))
                params = [value for triple in column_keys for value in triple]
                rows = (
                    await conn.exec_driver_sql(
                        "SELECT table_schema, table_name, column_name "
                        "FROM information_schema.columns "
                        f"WHERE (table_schema, table_name, column_name) IN ({placeholders})",
                        tuple(params),
                    )
                ).fetchall()
                columns_found = {
                    (str(schema), str(table), str(column))
                    for schema, table, column in rows
                }
    except Exception:  # noqa: BLE001
        logger.exception("管理端校验授权导入条目失败 datasource_id=%s", datasource_id)
        return _metadata_error("METADATA_UNAVAILABLE", "校验导入条目失败，请检查数据源连接", 502)

    matched: list[list[str]] = []
    missing: list[list[str]] = []
    for db, table, column in parsed:
        if column is None:
            ok = (db, table) in tables_found
        else:
            ok = (db, table, column) in columns_found
        target = matched if db in policies and ok else missing
        target.append([db, table] if column is None else [db, table, column])
    return JSONResponse({"matched": matched, "missing": missing})


@router.get("/tokens/{token_id}/history")
async def token_history(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    try:
        token = await services.tokens.get(token_id)
    except NotFound as exc:
        return _not_found(request, exc)
    size = 20
    rows, total, page, first = await services.tokens.history_page(
        token_id, _int_field(request.query_params, "page", 1), size
    )
    return _page(request, "token_history.html", {
        "session": session, "page_title": t("history.title"), "token": token,
        "rows": rows, "first": first, "page": page, "pages": ceil(total / size),
    })


@router.get("/tokens/{token_id}/edit")
async def token_edit_page(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    return await _token_edit_page(request, services, session, token_id)


@router.post("/tokens/{token_id}/scope")
async def token_scope_update(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    scope = None
    try:
        scope = _parse_scope(form)
        version = _parse_scope_version(form)
        if _checked(form, "conflict_confirm_required") and not _checked(
            form, "conflict_confirmed"
        ):
            return await _token_edit_page(
                request, services, session, token_id,
                draft=scope, show_saved=True, conflict=True,
                reason=_reason_for_retry(form),
                error=t("error.scope.confirm_required"),
                status_code=400,
            )
        await services.tokens.update_scope(
            token_id, scope, expected_version=version,
            admin_username=session.username, client_ip=_client_ip(request),
            reason=str(form.get("reason") or ""),
        )
    except NotFound as exc:
        return _not_found(request, exc)
    except ScopeConflictError:
        return await _token_edit_page(
            request, services, session, token_id,
            draft=scope, show_saved=True, conflict=True,
            reason=_reason_for_retry(form),
            status_code=409,
        )
    except ValidationError as exc:
        return await _token_edit_page(
            request, services, session, token_id,
            draft=scope, show_saved=True,
            reason=_reason_for_retry(form),
            error=str(exc),
            status_code=400,
        )
    return RedirectResponse("/admin/tokens?msg=token_scope_updated", status_code=302)


@router.post("/tokens/{token_id}/policy")
async def token_policy_update(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    actor_policy = str(form.get("actor_policy") or "")
    allow_unmasked_export = form.get("allow_unmasked_export") in {"1", "on", "true"}
    try:
        token = await services.tokens.get(token_id)
    except NotFound as exc:
        return _not_found(request, exc)
    if not can_grant_unmasked_export(session.role):
        if allow_unmasked_export and not token.allow_unmasked_export:
            return await _token_edit_page(
                request, services, session, token_id,
                error=t("error.admin.unmask_super_only"),
                status_code=400,
            )
        # Non-super-admins do not see the checkbox; keep any existing grant unchanged.
        allow_unmasked_export = bool(token.allow_unmasked_export)
    try:
        await services.tokens.update_policy(
            token_id, actor_policy, allow_unmasked_export, session.username, _client_ip(request)
        )
    except NotFound as exc:
        return _not_found(request, exc)
    except ValidationError as exc:
        return await _token_edit_page(
            request, services, session, token_id,
            error=str(exc),
            status_code=400,
        )
    return RedirectResponse("/admin/tokens?msg=token_policy_updated", status_code=302)


@router.post("/tokens/{token_id}/disable")
async def token_disable(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.tokens.disable(token_id)
    except ValidationError as exc:
        return render_error(request, 403, t("error.not_found"), str(exc), session=session)
    except NotFound as exc:
        return _not_found(request, exc)
    return RedirectResponse("/admin/tokens?msg=token_disabled", status_code=302)


@router.post("/tokens/{token_id}/enable")
async def token_enable(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.tokens.enable(token_id)
    except NotFound as exc:
        return _not_found(request, exc)
    except ValidationError:
        return RedirectResponse("/admin/tokens?msg=token_enable_denied", status_code=302)
    return RedirectResponse("/admin/tokens?msg=token_enabled", status_code=302)


@router.post("/tokens/{token_id}/delete")
async def token_delete(request: Request, token_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.tokens.delete(token_id)
    except NotFound as exc:
        return _not_found(request, exc)
    except ValidationError as exc:
        return render_error(request, 403, t("error.not_found"), str(exc), session=session)
    return RedirectResponse("/admin/tokens?msg=token_deleted", status_code=302)
