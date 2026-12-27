"""Check native form serialization with the real admin submit handler in Chromium."""

import os
from urllib.parse import parse_qs

import pytest
from starlette.requests import Request

from app.admin.rendering import BASE_DIR, render


def test_database_policy_submit_in_chromium():
    playwright = pytest.importorskip("playwright.sync_api")
    path = "/admin/datasources/1/policy"
    page_url = "http://test.invalid" + path
    html = render(
        Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""}),
        "policy.html",
        {
            "session": {"username": "admin", "csrf": "test"},
            "datasource": {"id": 1, "name": "test", "default_database": "a", "is_read_only": False},
            "database_rows": [
                {"name": "a", "stored_read_only": True, "is_read_only": True},
                {"name": "b", "stored_read_only": False, "is_read_only": False},
            ],
        },
    ).body

    def serve(route):
        if route.request.url == page_url:
            route.fulfill(body=html, content_type="text/html")
        elif route.request.url.startswith("http://test.invalid/admin/static/app.js"):
            route.fulfill(path=BASE_DIR / "static" / "app.js", content_type="application/javascript")
        else:
            route.fulfill(status=204)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH"))
        page = browser.new_page()
        page.route("**/*", serve)
        page.goto(page_url)
        assert page.evaluate("typeof window.setButtonBusy") == "function"
        for name, mode in (("a", "0"), ("b", "1")):
            target = f"/admin/datasources/1/databases/{name}/policy"
            form = page.locator(f'form[action="{target}"]')
            if mode == "0":
                form.locator('[name="confirm"]').check()
            with page.expect_request("http://test.invalid" + target) as submitted:
                form.locator("button").click()
            fields = parse_qs(submitted.value.post_data)
            assert fields["read_only"] == [mode]
            assert fields["_csrf"] == ["test"]
            assert ("confirm" in fields) == (mode == "0")
        browser.close()
