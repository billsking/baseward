"""Admin datasources routes."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.admin.common import (
    SUGGEST_LIMIT,
    _client_ip,
    _current,
    _int_field,
    _metadata_denied,
    _metadata_error,
    _name_param,
    _not_found,
    _page,
    _secured_form,
    _services,
    _suggest_term,
)
from app.admin.rendering import (
    message_context,
    render_error,
)
from app.datasources import databases as databases_module
from app.errors import (
    AdminUnauthorized,
    DataSourceConnectionError,
    NotFound,
    ValidationError,
)
from app.i18n import t
from app.masking.rules import AUTO_RULES, PATTERNS, STRICTNESS
from app.security.admin_auth import (
    AdminSession,
)
from app.services import Services

logger = logging.getLogger(__name__)

router = APIRouter()


async def _datasource_list_context(services) -> dict:
    rows = await services.datasources.list_all()
    policies = {row.id: await services.datasources.list_databases(row.id) for row in rows}
    summaries = {
        ds_id: databases_module.read_only_summary(items)
        for ds_id, items in policies.items()
    }
    return {
        "rows": rows,
        "policies": policies,
        "db_summaries": summaries,
        "db_writable": {
            ds_id: any(not policy.is_read_only for policy in items)
            for ds_id, items in policies.items()
        },
        "health": services.datasource_health.snapshot(),
    }


@router.get("/datasources")
async def datasource_list(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    return _page(
        request,
        "datasources.html",
        {
            "session": session,
            "page_title": t("page.datasources"),
            **(await _datasource_list_context(services)),
            **message_context(request),
        },
    )


@router.get("/datasources/new")
async def datasource_new_page(request: Request) -> Response:
    session = await _current(request)
    return _page(
        request,
        "datasource_form.html",
        {
            "session": session,
            "page_title": t("page.datasource_new"),
            "mode": "new",
            "values": {"port": 3306, "databases": [], "tls_mode": "disable"},
            "database_remarks": {},
            **message_context(request),
        },
    )


def _form_databases(form) -> list[str] | None:
    """Return None when the field was not submitted (old form or client); the service keeps the existing list."""
    if "databases" in form:
        return [str(name).strip() for name in form.getlist("databases") if str(name).strip()]
    if str(form.get("db_picker") or ""):
        return []
    return None


def _form_database_remarks(form) -> dict[str, str] | None:
    if "database_remarks" not in form:
        return None
    error = t("datasource.invalid_database_remarks")
    if len(form.getlist("database_remarks")) != 1:
        raise ValidationError(error)

    def unique_entries(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValidationError(error)
        return result

    try:
        remarks = json.loads(str(form["database_remarks"]), object_pairs_hook=unique_entries)
    except (ValueError, RecursionError) as exc:
        raise ValidationError(error) from exc
    if not isinstance(remarks, dict) or not all(isinstance(v, str) for v in remarks.values()):
        raise ValidationError(error)
    # Reject lone surrogate escapes before echoing a draft in the HTML form.
    try:
        for value in remarks.values():
            value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValidationError(error) from exc
    return remarks


@router.post("/datasources/new")
async def datasource_new_submit(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    values = {
        "name": str(form.get("name") or "").strip(),
        "host": str(form.get("host") or "").strip(),
        "port": str(form.get("port") or "").strip(),
        "username": str(form.get("username") or "").strip(),
        "default_database": str(form.get("default_database") or "").strip(),
        "remark": str(form.get("remark") or "").strip(),
        "tls_mode": str(form.get("tls_mode") or "disable").strip(),
        "tls_ca": str(form.get("tls_ca") or "").strip(),
    }
    database_names = _form_databases(form)
    values["databases"] = database_names or []
    error = None
    remarks = None
    try:
        remarks = _form_database_remarks(form)
        await services.datasources.create(
            database_remarks=remarks,
            name=values["name"],
            host=values["host"],
            port=_int_field(form, "port"),
            username=values["username"],
            password=str(form.get("password") or ""),
            default_database=values["default_database"],
            remark=values["remark"],
            databases=database_names,
            tls_mode=values["tls_mode"],
            tls_ca=values["tls_ca"],
        )
    except (ValidationError, DataSourceConnectionError) as exc:
        error = str(exc)
    if error is None:
        return RedirectResponse("/admin/datasources?msg=datasource_created", status_code=302)
    return _page(
        request,
        "datasource_form.html",
        {
            "session": session,
            "page_title": t("page.datasource_new"),
            "mode": "new",
            "database_remarks": remarks or {},
            "values": values,
            "error": error,
        },
        status_code=400,
    )


@router.post("/datasources/new/databases/refresh")
async def datasource_new_databases_refresh(request: Request) -> Response:
    try:
        session = await _current(request)
    except AdminUnauthorized:
        return _metadata_error("UNAUTHORIZED", "未登录或会话已过期", 401)
    form = await _secured_form(request, session)
    host = str(form.get("host") or "").strip()
    username = str(form.get("username") or "").strip()
    password = str(form.get("password") or "")
    port = _int_field(form, "port")
    default_database = str(form.get("default_database") or "").strip()
    # The default database is picked from the list this endpoint returns, so it is still empty on the first read.
    if not host or not username or not password or not 1 <= port <= 65535:
        return _metadata_error("INVALID_ARGUMENT", "请先填写完整的连接参数（含密码）", 400)
    try:
        names = await _services(request).datasources.refresh_upstream_databases(
            host=host,
            port=port,
            username=username,
            password=password,
            default_database=default_database,
            tls_mode=str(form.get("tls_mode") or "disable"),
            tls_ca=str(form.get("tls_ca") or "") or None,
        )
    except ValidationError as exc:
        return _metadata_error("INVALID_ARGUMENT", str(exc), 400)
    except DataSourceConnectionError as exc:
        return _metadata_error("DATABASE_LIST_UNAVAILABLE", str(exc), 502)
    return JSONResponse({"databases": names})


@router.get("/datasources/{datasource_id}/edit")
async def datasource_edit_page(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    try:
        ds = await services.datasources.get(datasource_id)
        policies = await services.datasources.list_databases(datasource_id)
    except NotFound as exc:
        return _not_found(request, exc)
    values = {
        "name": ds.name,
        "host": ds.host,
        "port": ds.port,
        "username": ds.username,
        "default_database": ds.default_database,
        "remark": ds.remark or "",
        "databases": [policy.name for policy in policies],
        "tls_mode": getattr(ds, "tls_mode", "disable") or "disable",
        "tls_ca": getattr(ds, "tls_ca", None) or "",
    }
    return _page(
        request,
        "datasource_form.html",
        {
            "session": session,
            "page_title": t("page.datasource_edit_named", name=ds.name),
            "mode": "edit",
            "datasource": ds,
            "database_remarks": {p.name: p.remark for p in policies if p.remark},
            "values": values,
        },
    )


@router.post("/datasources/{datasource_id}/edit")
async def datasource_edit_submit(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    values = {
        "name": str(form.get("name") or "").strip(),
        "host": str(form.get("host") or "").strip(),
        "port": str(form.get("port") or "").strip(),
        "username": str(form.get("username") or "").strip(),
        "default_database": str(form.get("default_database") or "").strip(),
        "remark": str(form.get("remark") or "").strip(),
        "tls_mode": str(form.get("tls_mode") or "disable").strip(),
        "tls_ca": str(form.get("tls_ca") or "").strip(),
    }
    database_names = _form_databases(form)
    try:
        policies = await services.datasources.list_databases(datasource_id)
    except NotFound as exc:
        return _not_found(request, exc)
    current = [p.name for p in policies]
    stored = {p.name: p.remark for p in policies if p.remark}
    selected = database_names if database_names is not None else current
    values["databases"] = selected
    context = {
        "session": session,
        "page_title": t("page.datasource_edit"),
        "mode": "edit",
        "datasource": SimpleNamespace(id=datasource_id, name=values["name"]),
        "values": values,
        "database_remarks": stored.copy(),
    }
    try:
        remarks = _form_database_remarks(form)
        context["database_remarks"].update(remarks or {})
        removed = sorted(set(current) - set(selected))
        # The list may have changed in this form or in another administrator's session.
        confirmed = form.get("confirm") == "1" and sorted(map(str, form.getlist("confirm_removed"))) == removed
        if removed and not confirmed:
            context["narrowing"] = {
                **await services.datasources.narrowing_impact(datasource_id, removed),
                "removed": removed,
                "removed_with_remarks": [name for name in removed if name in stored],
            }
            return _page(request, "datasource_form.html", context, status_code=400)

        await services.datasources.update(
            datasource_id,
            database_remarks=remarks,
            confirmed_removals=set(removed),
            name=values["name"],
            host=values["host"],
            port=_int_field(form, "port"),
            username=values["username"],
            password=str(form.get("password") or ""),
            default_database=values["default_database"],
            remark=values["remark"],
            databases=database_names,
            tls_mode=values["tls_mode"],
            tls_ca=values["tls_ca"],
        )
    except NotFound as exc:
        return _not_found(request, exc)
    except (ValidationError, DataSourceConnectionError) as exc:
        context["error"] = str(exc)
        return _page(request, "datasource_form.html", context, status_code=400)
    return RedirectResponse("/admin/datasources?msg=datasource_updated", status_code=302)


@router.post("/datasources/{datasource_id}/delete")
async def datasource_delete(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.datasources.delete(datasource_id)
    except NotFound as exc:
        return _not_found(request, exc)
    return RedirectResponse("/admin/datasources?msg=datasource_deleted", status_code=302)


@router.post("/datasources/{datasource_id}/test")
async def datasource_test(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        elapsed = await services.datasources.test_saved(datasource_id)
    except NotFound as exc:
        return _not_found(request, exc)
    except (ValidationError, DataSourceConnectionError) as exc:
        return _page(
            request,
            "datasources.html",
            {
                "session": session,
                "page_title": t("page.datasources"),
                "error": str(exc),
                **(await _datasource_list_context(services)),
                **message_context(request),
            },
            status_code=400,
        )
    return RedirectResponse(f"/admin/datasources?msg=connection_ok&n={elapsed}", status_code=302)


async def _set_datasource_enabled(
    request: Request, datasource_id: int, enabled: bool
) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        ds = await services.datasources.get(datasource_id)
        before = bool(ds.enabled)
        await services.datasources.set_enabled(datasource_id, enabled)
    except NotFound as exc:
        return _not_found(request, exc)
    if before != enabled:
        await services.audit.record_setting_change(
            "datasource_enabled",
            f"{ds.name}:{int(before)}",
            f"{ds.name}:{int(enabled)}",
            session.username,
            _client_ip(request),
        )
    code = "datasource_enabled" if enabled else "datasource_disabled"
    return RedirectResponse(f"/admin/datasources?msg={code}", status_code=302)


@router.post("/datasources/{datasource_id}/enable")
async def datasource_enable(request: Request, datasource_id: int) -> Response:
    return await _set_datasource_enabled(request, datasource_id, True)


@router.post("/datasources/{datasource_id}/disable")
async def datasource_disable(request: Request, datasource_id: int) -> Response:
    return await _set_datasource_enabled(request, datasource_id, False)


@router.get("/datasources/{datasource_id}/databases")
async def datasource_databases(request: Request, datasource_id: int) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    try:
        policies = await _services(request).datasources.list_databases(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)
    return JSONResponse(
        {
            "databases": [
                {"name": policy.name, "read_only": policy.is_read_only}
                for policy in policies
            ]
        }
    )


@router.post("/datasources/{datasource_id}/databases/refresh")
async def datasource_databases_refresh(request: Request, datasource_id: int) -> Response:
    try:
        session = await _current(request)
    except AdminUnauthorized:
        return _metadata_error("UNAUTHORIZED", "未登录或会话已过期", 401)
    form = await _secured_form(request, session)
    try:
        if any(name in form for name in ("host", "port", "username", "password")):
            # Edit form parameters (possibly still unsaved): probe with what is currently entered, so a broken
            # saved connection can be repaired and re-read before saving. A blank password keeps the stored one.
            host = str(form.get("host") or "").strip()
            username = str(form.get("username") or "").strip()
            port = _int_field(form, "port")
            if not host or not username or not 1 <= port <= 65535:
                return _metadata_error("INVALID_ARGUMENT", "请先填写完整的连接参数", 400)
            names = await _services(request).datasources.refresh_form_databases(
                datasource_id,
                host=host,
                port=port,
                username=username,
                password=str(form.get("password") or ""),
                tls_mode=str(form.get("tls_mode") or "") or None,
                tls_ca=str(form.get("tls_ca") or "") or None,
            )
        else:
            names = await _services(request).datasources.refresh_saved_databases(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)
    except ValidationError as exc:
        return _metadata_error("INVALID_ARGUMENT", str(exc), 400)
    except DataSourceConnectionError as exc:
        return _metadata_error("DATABASE_LIST_UNAVAILABLE", str(exc), 502)
    return JSONResponse({"databases": names})


async def _policy_rows(
    services: Services, datasource_id: int
) -> list[dict[str, object]]:
    policies = await services.datasources.list_databases(datasource_id)
    stored = await services.datasources.stored_database_read_only(datasource_id)
    return [
        {
            "name": policy.name,
            "is_read_only": policy.is_read_only,
            "stored_read_only": stored.get(policy.name, policy.is_read_only),
        }
        for policy in policies
    ]


async def _policy_context(
    services: Services, session: AdminSession, datasource
) -> dict[str, object]:
    rows = await _policy_rows(services, datasource.id)
    rules = await services.masking.list_rules(datasource.id)
    return {
        "session": session,
        "page_title": t("page.policy", name=datasource.name),
        "datasource": datasource,
        "database_rows": rows,
        "exposed_databases": {str(row["name"]) for row in rows},
        "has_preconfigured_writable": bool(datasource.is_read_only)
        and any(not bool(row["stored_read_only"]) for row in rows),
        "rules": rules,
        "auto_rules": AUTO_RULES,
        "patterns": PATTERNS,
        "strictness": STRICTNESS,
    }


@router.get("/datasources/{datasource_id}/policy")
async def policy_page(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    try:
        ds = await services.datasources.get(datasource_id)
        context = await _policy_context(services, session, ds)
    except NotFound as exc:
        return _not_found(request, exc)
    return _page(
        request,
        "policy.html",
        {**context, **message_context(request)},
    )


@router.post("/datasources/{datasource_id}/policy")
async def policy_submit(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    if form.getlist("is_read_only") not in (["0"], ["1"]):
        return render_error(request, 400, t("policy.readwrite"), t("policy.invalid_mode"))
    is_read_only = form["is_read_only"] == "1"
    try:
        ds = await services.datasources.get(datasource_id)
        changed = await services.datasources.set_read_only(datasource_id, is_read_only)
    except NotFound as exc:
        return _not_found(request, exc)
    if changed:
        await services.audit.record_policy_change(
            ds.name,
            {"总开关": bool(ds.is_read_only)},
            {"总开关": is_read_only},
            session.username,
            _client_ip(request),
        )
    return RedirectResponse(
        f"/admin/datasources/{datasource_id}/policy?msg=policy_saved", status_code=302
    )


@router.post("/datasources/{datasource_id}/databases/{database}/policy")
async def database_policy_submit(
    request: Request, datasource_id: int, database: str
) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    if form.getlist("read_only") not in (["0"], ["1"]):
        return render_error(request, 400, t("policy.readwrite"), t("policy.invalid_mode"))
    is_read_only = form["read_only"] == "1"
    try:
        ds = await services.datasources.get(datasource_id)
        rows = await _policy_rows(services, datasource_id)
    except NotFound as exc:
        return _not_found(request, exc)
    current = next((row for row in rows if row["name"] == database), None)
    if current is None:
        return _not_found(request, NotFound("库未暴露或不存在"))
    if (
        current["stored_read_only"]
        and not is_read_only
        and str(form.get("confirm") or "") != "1"
    ):
        context = await _policy_context(services, session, ds)
        return _page(
            request,
            "policy.html",
            {**context, "error": t("policy.confirm_required")},
            status_code=400,
        )
    try:
        changed = await services.datasources.set_database_read_only(
            datasource_id, database, is_read_only
        )
    except NotFound as exc:
        return _not_found(request, exc)
    if changed:
        await services.audit.record_policy_change(
            ds.name,
            {database: bool(current["stored_read_only"])},
            {database: is_read_only},
            session.username,
            _client_ip(request),
        )
    return RedirectResponse(
        f"/admin/datasources/{datasource_id}/policy?msg=policy_saved", status_code=302
    )


@router.post("/datasources/{datasource_id}/masking/new")
async def masking_add(request: Request, datasource_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    try:
        await services.datasources.get(datasource_id)
        await services.masking.add_rule(
            datasource_id,
            database=str(form.get("database") or ""),
            table=str(form.get("table") or ""),
            column=str(form.get("column") or ""),
            strategy=str(form.get("strategy") or ""),
            pattern=str(form.get("pattern") or "") or None,
        )
    except NotFound as exc:
        return _not_found(request, exc)
    except ValidationError as exc:
        ds = await services.datasources.get(datasource_id)
        context = await _policy_context(services, session, ds)
        return _page(
            request,
            "policy.html",
            {**context, "error": str(exc)},
            status_code=400,
        )
    return RedirectResponse(
        f"/admin/datasources/{datasource_id}/policy?msg=rule_added", status_code=302
    )


@router.post("/datasources/{datasource_id}/masking/{rule_id}/delete")
async def masking_delete(request: Request, datasource_id: int, rule_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    await _secured_form(request, session)
    try:
        await services.masking.delete_rule(datasource_id, rule_id)
    except NotFound as exc:
        return _not_found(request, exc)
    return RedirectResponse(
        f"/admin/datasources/{datasource_id}/policy?msg=rule_deleted", status_code=302
    )


@router.get("/datasources/{datasource_id}/metadata/tables")
async def datasource_metadata_tables(request: Request, datasource_id: int) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    term = _suggest_term(request)
    if term is None:
        return _metadata_error("INVALID_ARGUMENT", "搜索关键词过长", 400)
    services = _services(request)
    try:
        datasource = await services.datasources.get(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)

    sql = (
        "SELECT table_schema, table_name FROM information_schema.tables "
        f"WHERE {databases_module.exclude_system_schemas('table_schema')}"
    )
    params: list[object] = []
    database = _name_param(request, "database")
    if database:
        sql += " AND table_schema = %s"
        params.append(database)
    if term:
        sql += " AND INSTR(LOWER(table_name), LOWER(%s)) > 0"
        params.append(term)
    sql += " ORDER BY table_schema, table_name LIMIT %s"
    params.append(SUGGEST_LIMIT + 1)
    try:
        engine = await services.pool.get(datasource)
        async with engine.connect() as conn:
            rows = (await conn.exec_driver_sql(sql, tuple(params))).fetchall()
    except Exception:  # noqa: BLE001 - metadata read failures map to a generic 502 without leaking connection details
        logger.exception("管理端联想读取表清单失败 datasource_id=%s", datasource_id)
        return _metadata_error("METADATA_UNAVAILABLE", "读取数据表失败，请检查数据源连接", 502)
    return JSONResponse(
        {
            "tables": [
                {"database": schema, "table": table}
                for schema, table in rows[:SUGGEST_LIMIT]
            ],
            "truncated": len(rows) > SUGGEST_LIMIT,
        }
    )


@router.get("/datasources/{datasource_id}/metadata/columns")
async def datasource_metadata_columns(request: Request, datasource_id: int) -> Response:
    denied = await _metadata_denied(request)
    if denied is not None:
        return denied
    term = _suggest_term(request)
    if term is None:
        return _metadata_error("INVALID_ARGUMENT", "搜索关键词过长", 400)
    database = _name_param(request, "database")
    table = _name_param(request, "table")
    if database is None or table is None:
        return _metadata_error("INVALID_ARGUMENT", "库名或表名不正确", 400)
    services = _services(request)
    try:
        datasource = await services.datasources.get(datasource_id)
    except NotFound:
        return _metadata_error("NOT_FOUND", "数据源不存在", 404)

    sql = (
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s"
    )
    params: list[object] = [database, table]
    if term:
        sql += " AND INSTR(LOWER(column_name), LOWER(%s)) > 0"
        params.append(term)
    sql += " ORDER BY ordinal_position LIMIT %s"
    params.append(SUGGEST_LIMIT + 1)
    try:
        engine = await services.pool.get(datasource)
        async with engine.connect() as conn:
            rows = (await conn.exec_driver_sql(sql, tuple(params))).fetchall()
    except Exception:  # noqa: BLE001
        logger.exception(
            "管理端联想读取表字段失败 datasource_id=%s database=%s table=%s",
            datasource_id,
            database,
            table,
        )
        return _metadata_error("METADATA_UNAVAILABLE", "读取表字段失败，请检查数据源连接", 502)
    return JSONResponse(
        {
            "columns": [
                {"column": name, "data_type": data_type}
                for name, data_type in rows[:SUGGEST_LIMIT]
            ],
            "truncated": len(rows) > SUGGEST_LIMIT,
        }
    )
