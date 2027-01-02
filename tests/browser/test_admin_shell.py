"""Shell navigation, CSP and first-screen layout checks for the admin console."""

import os
from datetime import datetime, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from app.admin.rendering import BASE_DIR, render
from starlette.requests import Request

CSP_NONCE = "shell-test-nonce"
CSP = (
    "default-src 'self'; "
    f"script-src 'self' 'nonce-{CSP_NONCE}'; "
    "style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
)


def _request(path: str) -> Request:
    return Request({
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [],
        "query_string": b"",
        "state": {"csp_nonce": CSP_NONCE},
    })


def _dashboard_html(role: str = "super_admin") -> bytes:
    now = datetime(2026, 12, 31, 12, 0, 0)
    session = SimpleNamespace(username="admin", csrf="c" * 64, role=role, admin_id=1)
    recent = [
        SimpleNamespace(
            request_id="req-shell-1",
            user_name="agent_user",
            datasource_name="warehouse",
            tool="execute_sql",
            status="denied",
            duration_ms=5,
            created_at=now - timedelta(minutes=1),
        )
    ]
    return render(
        _request("/admin"),
        "dashboard.html",
        {
            "session": session,
            "page_title": "Dashboard",
            "ds_total": 3,
            "ds_enabled": 2,
            "token_enabled": 4,
            "today_total": 120,
            "today_denied": 7,
            "recent": recent,
        },
    ).body


def _serve_route(html: bytes):
    def serve(route):
        path = urlsplit(route.request.url).path
        if path.startswith("/admin/static/"):
            file_path = BASE_DIR / "static" / path.rsplit("/", 1)[-1]
            if file_path.exists():
                content_type = (
                    "text/css" if file_path.suffix == ".css"
                    else "application/javascript" if file_path.suffix == ".js"
                    else "image/png"
                )
                route.fulfill(path=file_path, content_type=content_type)
                return
        route.fulfill(
            status=200,
            content_type="text/html",
            body=html,
            headers={"Content-Security-Policy": CSP},
        )

    return serve


@pytest.fixture
def shell_browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH"))
        yield browser
        browser.close()


def test_mobile_drawer_works_under_strict_csp_and_keyboard(shell_browser):
    page = shell_browser.new_page(viewport={"width": 390, "height": 844})
    page.add_init_script(
        "window.__csp = []; document.addEventListener('securitypolicyviolation', "
        "e => window.__csp.push(e.violatedDirective));"
    )
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", _serve_route(_dashboard_html()))
    page.goto("http://shell.invalid/admin")

    assert not page.locator("#admin-sidebar").is_visible()
    assert not page.locator("#nav-toggle").is_checked()
    assert page.evaluate("typeof window.tr") == "function"

    page.locator("label.nav-toggle").click()
    assert page.locator("#admin-sidebar").is_visible()
    drawer_ok = page.evaluate(
        """() => Array.from(document.querySelectorAll('.nav a')).every(a => {
          const r = a.getBoundingClientRect();
          return r.left >= 0 && r.right <= innerWidth + 1 && r.height > 0 && r.height <= 40;
        })"""
    )
    assert drawer_ok
    assert page.locator('.nav a[href="/admin/access"]').is_visible()
    assert page.locator('.nav a[aria-current="page"]').count() == 1

    page.keyboard.press("Escape")
    assert not page.locator("#nav-toggle").is_checked()
    assert not page.locator("#admin-sidebar").is_visible()
    assert page.evaluate("window.__csp") == []
    assert errors == []
    page.close()


def test_dashboard_first_screen_and_nav_groups_by_role(shell_browser):
    page = shell_browser.new_page(viewport={"width": 390, "height": 844})
    page.route("**/*", _serve_route(_dashboard_html()))
    page.goto("http://shell.invalid/admin")

    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.locator('.nav-group-label').count() == 4
    first_row = page.locator(".audit-preview-table tbody tr").first
    assert first_row.is_visible()
    assert first_row.bounding_box()["y"] < 844

    page.set_viewport_size({"width": 1280, "height": 800})
    page.unroute("**/*")
    page.route("**/*", _serve_route(_dashboard_html(role="auditor")))
    page.goto("http://shell.invalid/admin")
    assert page.locator('.nav a[href="/admin/admins"]').count() == 0
    assert page.locator('.nav a[href="/admin/access"]').count() == 0
    assert page.locator('a[href="/admin/datasources/new"]').count() == 0
    assert page.locator('.nav a[href="/admin/audit"]').count() == 1
    page.close()
