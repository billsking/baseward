"""Exercise the admin scripts with rendered templates and local metadata fixtures."""

import json
import os
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.requests import Request

from app.admin.rendering import BASE_DIR, render


@pytest.fixture
def browser_page():
    playwright = pytest.importorskip("playwright.sync_api")
    sources = [
        dict(id=1, name="warehouse", enabled=True, default_database="sales"),
        dict(id=2, name="events", enabled=True, default_database="logs"),
    ]

    def serve(route):
        url = urlsplit(route.request.url)
        if url.path.startswith("/admin/static/") and url.path.endswith(".js"):
            route.fulfill(path=BASE_DIR / "static" / url.path.split("/")[-1], content_type="application/javascript")
        elif url.path == "/admin/credentials/options":
            selected = int(parse_qs(url.query)["datasource_id"][0])
            database = sources[selected - 1]["default_database"]
            route.fulfill(json=dict(datasources=sources, datasource_id=selected,
                                    databases=[database], database=database))
        elif url.path == "/admin/tokens/scope/tables":
            route.fulfill(json=dict(total=1, databases=[dict(database="sales", total=1)], tables=[dict(database="sales", table="orders")]))
        elif url.path in ("/admin/tokens", "/admin/credentials/new"):
            request = Request(dict(type="http", method="GET", path=url.path, headers=[], query_string=b""))
            html = render(request, "tokens.html" if url.path.endswith("tokens") else "credentials_new.html", {
                "session": {"username": "admin", "csrf": "test"}, "rows": [], "datasources": sources,
                "tokens": [dict(id=1, user_name="alice"), dict(id=2, user_name="bob")],
                "database_options": [dict(name="sales")], "long_max_days": 90, "short_ttl_minutes": 30,
                "allow_unmasked_export": True, "client_ip": "127.0.0.1",
            }).body
            route.fulfill(body=html, content_type="text/html")
        else:
            route.fulfill(status=204)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH"))
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        yield page
        browser.close()
        assert not errors


def test_credential_form_preserves_inputs(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/credentials/new")
    page.select_option("#credential-kind", "long")
    page.fill('[name="username"]', "reader")
    page.fill('[name="ttl_days"]', "15")
    page.fill("#credential-source-ip", "10.1.1.9")
    page.check('[name="unmask"]')
    page.select_option("#credential-datasource", "2")
    page.wait_for_function('document.querySelector("#credential-database").value === "logs"')
    with page.expect_response("**/credentials/options?token_id=2*"):
        page.select_option("#credential-token", "2")
    page.wait_for_selector("#credential-database:enabled")
    assert page.input_value("#credential-kind") == "long"
    assert page.input_value('[name="username"]') == "reader"
    assert page.input_value('[name="ttl_days"]') == "15"
    assert page.input_value("#credential-source-ip") == "10.1.1.9"
    assert page.is_checked('[name="unmask"]')


def test_token_scope_modules_render_and_serialize(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens")
    page.check('.scope-ds-checkbox[data-ds="1"]')
    assert json.loads(page.input_value('[name="scope_payload"]'))["datasources"] == [1]
    page.locator('[data-ds-pick]').first.click()
    page.check('[name="scope_table_mode"][value="list"]')
    page.get_by_text("orders", exact=False).first.wait_for()
    page.keyboard.press("Escape")
    page.locator('[data-scope-preview]').click()
    page.locator('[role="dialog"]').wait_for()
