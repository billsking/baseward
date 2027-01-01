"""Admin reports routes."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from math import ceil
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from app.admin.common import (
    AUDIT_PAGE_SIZE,
    REPORT_PAGE_SIZE,
    _current,
    _int_field,
    _page,
    _parse_local_datetime,
    _secured_form,
    _services,
)
from app.admin.rendering import (
    message_context,
    render_error,
)
from app.aireport.service import ACTIVE_RUN_SECONDS, validate_manual_period
from app.clock import SHANGHAI, utcnow
from app.errors import (
    ValidationError,
)
from app.i18n import get_locale, t
from app.tokens.history import grants
from app.tokens.scope import TokenScope

logger = logging.getLogger(__name__)

router = APIRouter()


def _audit_filters(request: Request) -> tuple[dict, dict]:
    params = request.query_params
    raw = {
        "from": params.get("from", ""),
        "to": params.get("to", ""),
        "user_name": params.get("user_name", ""),
        "datasource_name": params.get("datasource_name", ""),
        "status": params.get("status", ""),
        "actor": params.get("actor", ""),
        "q": params.get("q", ""),
    }
    filters = {
        "from": _parse_local_datetime(raw["from"]),
        "to": _parse_local_datetime(raw["to"]),
        "user_name": raw["user_name"].strip() or None,
        "datasource_name": raw["datasource_name"].strip() or None,
        "status": raw["status"].strip() or None,
        "actor": raw["actor"].strip() or None,
        "q": raw["q"].strip() or None,
    }
    return filters, raw


def _audit_page_url(raw: dict, page: int) -> str:
    query = {key: value for key, value in raw.items() if value}
    if page > 1:
        query["page"] = page
    return "/admin/audit" + (f"?{urlencode(query)}" if query else "")


@router.get("/audit")
async def audit_list(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    filters, raw = _audit_filters(request)
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page = 1
    rows, total = await services.audit.query(filters, page=page, page_size=AUDIT_PAGE_SIZE)
    join_sources = await services.audit.join_sources(rows)
    pages = max(1, ceil(total / AUDIT_PAGE_SIZE))
    return _page(
        request,
        "audit.html",
        {
            "session": session,
            "page_title": t("page.audit"),
            "rows": rows,
            "join_sources": join_sources,
            "total": total,
            "page": page,
            "pages": pages,
            "raw": raw,
            "prev_url": _audit_page_url(raw, page - 1) if page > 1 else None,
            "next_url": _audit_page_url(raw, page + 1) if page < pages else None,
        },
    )


def _grant_detail(change, params, back, *, issued: bool):
    try:
        before = grants(TokenScope.from_json(change.before_json)) if change.before_json else set()
        after = grants(TokenScope.from_json(change.after_json))
    except (ValueError, ValidationError):
        return None
    sections = {"added": after - before, "removed": before - after, "after": after}
    if change.before_json:
        sections["before"] = before
    elif not issued:
        sections = {"after": after}
    view = params.get("view")
    if view not in sections:
        view = next(key for key, items in sections.items() if items)
    size = 100
    pages = max(1, ceil(len(sections[view]) / size))
    page = max(1, min(_int_field(params, "page", 1), pages))

    def url(key, number=1):
        return "?" + urlencode({"view": key, "page": number, "back": back})

    return {
        "change": change, "view": view,
        "tabs": [(key, len(items), url(key)) for key, items in sections.items()],
        "items": sorted(sections[view])[(page - 1) * size:page * size],
        "page": page, "pages": pages, "prev": url(view, page - 1), "next": url(view, page + 1),
    }


@router.get("/audit/{request_id}")
async def audit_detail(request: Request, request_id: str) -> Response:
    services = _services(request)
    session = await _current(request)
    row = await services.audit.get(request_id)
    if row is None:
        return render_error(request, 404, t("error.not_found"), "审计记录不存在")
    back = request.query_params.get("back", "")
    if not (
        back == "/admin/audit"
        or back.startswith("/admin/audit?")
    ) or "\\" in back or any(ord(ch) < 32 for ch in back):
        back = "/admin/audit"
    scope_event = row.event_type in {"token_issued", "token_scope_changed"}
    change = await services.audit.scope_change(row.request_id) if scope_event else None
    join_legs = await services.audit.join_legs(row.request_id) if row.tool == "join_query" else []
    return _page(
        request,
        "audit_detail.html",
        {
            "session": session,
            "page_title": t("page.audit_detail"),
            "row": row,
            "back_url": back,
            "scope_event": scope_event,
            "join_legs": join_legs,
            "detail": _grant_detail(
                change, request.query_params, back, issued=row.event_type == "token_issued"
            ) if change else None,
        },
    )


async def _reports_context(services, page: int = 1) -> dict:
    config = await services.ai_reports.get_config()
    rows, total = await services.ai_reports.list_page(page, REPORT_PAGE_SIZE)
    now_local = datetime.now(SHANGHAI).replace(second=0, microsecond=0)
    default_start = now_local - timedelta(hours=config.lookback_hours)
    return {
        "rows": rows,
        "total": total,
        "page": max(1, page),
        "pages": max(1, ceil(total / REPORT_PAGE_SIZE)),
        "config": config,
        "ai_ready": config.configured,
        "next_run": services.ai_reports.preview_next_run(config),
        "default_start": default_start.strftime("%Y-%m-%dT%H:%M"),
        "default_end": now_local.strftime("%Y-%m-%dT%H:%M"),
    }


async def _reports_page(
    request: Request,
    services,
    session,
    error: str | None = None,
    status_code: int = 200,
    page: int = 1,
) -> Response:
    context = {
        "session": session,
        "page_title": t("page.reports"),
        **(await _reports_context(services, page)),
    }
    if error is not None:
        context["error"] = error
    else:
        context.update(message_context(request))
    return _page(request, "reports.html", context, status_code=status_code)


@router.get("/reports")
async def reports_list(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page = 1
    return await _reports_page(request, services, session, page=page)


@router.post("/reports/run")
async def reports_run(request: Request) -> Response:
    services = _services(request)
    session = await _current(request)
    form = await _secured_form(request, session)
    config = await services.ai_reports.get_config()
    if not config.configured:
        return await _reports_page(
            request,
            services,
            session,
            t("error.aireport.not_configured"),
            400,
        )
    period_start = _parse_local_datetime(str(form.get("period_start") or ""))
    period_end = _parse_local_datetime(str(form.get("period_end") or ""))
    now_utc = utcnow()
    if period_start is None:
        period_start = now_utc - timedelta(hours=config.lookback_hours)
    if period_end is None or period_end > now_utc:
        period_end = now_utc
    try:
        validate_manual_period(period_start, period_end)
    except ValidationError as exc:
        return await _reports_page(request, services, session, str(exc), 400)
    row = await services.ai_reports.start_manual(
        period_start=period_start,
        period_end=period_end,
        requested_by=session.username,
        language=get_locale(),
    )
    logger.info("管理员 %s 手动触发 AI 审计报告 report_id=%s", session.username, row.id)
    return RedirectResponse(f"/admin/reports/{row.id}?msg=report_started", status_code=302)


@router.get("/reports/{report_id}")
async def report_detail(request: Request, report_id: int) -> Response:
    services = _services(request)
    session = await _current(request)
    row = await services.ai_reports.get_report(report_id)
    if row is None:
        return render_error(
            request, 404, t("error.not_found"), t("error.aireport.not_found")
        )
    return _page(
        request,
        "report_detail.html",
        {
            "session": session,
            "page_title": t("page.report_detail"),
            "auto_refresh": (utcnow() - (row.started_at or row.created_at)).total_seconds() < ACTIVE_RUN_SECONDS,
            "row": row,
            **message_context(request),
        },
    )


@router.get("/reports/{report_id}/download")
async def report_download(request: Request, report_id: int) -> Response:
    services = _services(request)
    await _current(request)
    row = await services.ai_reports.get_report(report_id)
    if row is None or not row.content:
        return render_error(
            request, 404, t("error.not_found"), t("error.aireport.content_missing")
        )
    return Response(
        content=row.content,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="ai-report-{row.id}.md"'},
    )
