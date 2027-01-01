"""Render the actual portal templates at desktop and narrow widths."""

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from starlette.requests import Request

from app.portal.routes import templates


@pytest.mark.parametrize("width", [1280, 390])
def test_portal_responsive_and_request_form(width):
    playwright = pytest.importorskip("playwright.sync_api")
    static = Path(__file__).resolve().parents[2] / "app" / "admin" / "static"
    now = datetime(2027, 1, 1)
    request = Request(
        dict(type="http", method="GET", path="/portal", headers=[], query_string=b"")
    )
    html = templates.TemplateResponse(
        request=request,
        name="home.html",
        context=dict(
            tx=lambda zh, en: zh,
            locale="zh-CN",
            now=now,
            csrf="synthetic",
            user=dict(username="very-long-ordinary-user"),
            catalog=[
                dict(
                    id=7,
                    choices=["订单统计"], revision="synthetic",
                    title="销售统计分析数据源",
                    summary="允许业务分析用户申请用于销售统计的只读访问。",
                )
            ],
            requests=[
                dict(
                    title="财务分析数据",
                    purpose="年度预算",
                    created_at=now,
                    days=7,
                    status="pending",
                )
            ],
            grants=[
                dict(
                    id="grant-7",
                    title="已批准的销售数据",
                    expires_at=now + timedelta(days=2),
                    revoked_at=None,
                    scope_json='{"datasources":[7]}',
                    currently_active=True,
                )
            ],
            tokens=[],
            error=None,
            secret=None,
        ),
    ).body

    def serve(route):
        url = route.request.url
        if url.endswith("/admin/static/portal.css"):
            route.fulfill(path=static / "portal.css", content_type="text/css")
        elif url.endswith("/admin/static/baseward-logo-reverse.png"):
            route.fulfill(
                path=static / "baseward-logo-reverse.png", content_type="image/png"
            )
        elif url.endswith("/portal"):
            route.fulfill(body=html, content_type="text/html")
        else:
            route.fulfill(status=204)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH")
        )
        page = browser.new_page(viewport={"width": width, "height": 920})
        page.route("**/*", serve)
        page.goto("http://portal.test/portal")
        assert page.get_by_role("heading", name="数据访问", exact=True).is_visible()
        page.get_by_text("申请访问", exact=True).click()
        page.get_by_label("订单统计").check()
        page.locator('textarea[name="purpose"]').fill("用于季度销售分析")
        assert page.locator('input[name="days"]').input_value() == "7"
        assert page.get_by_role("button", name="提交审批").is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.get_by_role("button", name="生成 MCP Token").is_visible()
        browser.close()
