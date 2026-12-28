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


def test_short_credentials_ignore_invalid_long_fields(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/credentials/new")
    page.select_option("#credential-kind", "long")
    page.fill('[name="username"]', "reader")
    page.fill('[name="ttl_days"]', "100")
    form = page.locator('form[action="/admin/credentials/new"]')
    assert not form.evaluate("form => form.checkValidity()")
    page.select_option("#credential-kind", "short")
    assert form.evaluate("form => form.checkValidity()")
    fields = form.evaluate("form => [...new FormData(form).keys()]")
    assert "ttl_days" not in fields and "username" not in fields
    page.select_option("#credential-kind", "long")
    assert page.input_value('[name="ttl_days"]') == "100"
    assert not form.evaluate("form => form.checkValidity()")


def test_token_scope_modules_render_and_serialize(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens")
    assert page.locator("[data-scope-submit]").is_enabled()
    page.check('.scope-ds-checkbox[data-ds="1"]')
    assert json.loads(page.input_value('[name="scope_payload"]'))["datasources"] == [1]
    page.locator('[data-ds-pick]').first.click()
    page.check('[name="scope_table_mode"][value="list"]')
    page.get_by_text("orders", exact=False).first.wait_for()
    page.keyboard.press("Escape")
    page.locator('[data-scope-preview]').click()
    page.locator('[role="dialog"]').wait_for()


def test_token_creation_disabled_when_scope_module_fails(browser_page):
    page = browser_page
    page.route("**/scope_model.js*", lambda route: route.abort())
    page.goto("http://test.invalid/admin/tokens")
    assert page.locator("[data-scope-submit]").is_disabled()


def test_scope_import_replaces_previous_validation_and_ignores_late_response(browser_page):
    page = browser_page
    page.on("dialog", lambda dialog: dialog.accept())
    pending = []

    def resolve(route):
        items = route.request.post_data_json["items"]
        if items == [["sales", "delayed"]]:
            pending.append(route)
        else:
            route.fulfill(json={"matched": items, "missing": []})

    page.route("**/tokens/scope/resolve", resolve)
    page.goto("http://test.invalid/admin/tokens")
    page.check('.scope-ds-checkbox[data-ds="1"]')
    page.locator("[data-ds-import]").first.click()
    box = page.locator(".scope-textarea")
    verify = page.locator(".scope-dialog-foot .btn-secondary").last
    apply = page.locator(".scope-dialog-foot .btn-primary")
    box.fill("sales.orders")
    verify.click()
    page.locator(".scope-note-success").wait_for()
    box.fill("sales.delayed")
    with page.expect_request("**/tokens/scope/resolve"):
        verify.click()
    box.fill("sales.users.id")
    assert apply.is_disabled()
    verify.click()
    page.locator(".scope-note-success").wait_for()
    pending[0].fulfill(json={"matched": [["sales", "delayed"]], "missing": []})
    apply.click()
    payload = json.loads(page.input_value('[name="scope_payload"]'))
    assert payload["tables"] == [[1, "sales", "users"]]
    assert payload["columns"] == [[1, "sales", "users", "id"]]


def test_admins_page_self_guard_and_password_reset_in_chromium():
    from datetime import datetime

    playwright = pytest.importorskip("playwright.sync_api")
    page_url = "http://test.invalid/admin/admins"
    now = datetime(2026, 12, 28, 10, 0, 0)
    admins = [
        {"id": 1, "username": "rootadmin", "role": "super_admin", "enabled": 1, "created_at": now},
        {"id": 2, "username": "ops", "role": "operator", "enabled": 1, "created_at": now},
    ]
    html = render(
        Request({"type": "http", "method": "GET", "path": "/admin/admins", "headers": [], "query_string": b""}),
        "admins.html",
        {
            "session": {"admin_id": 1, "username": "rootadmin", "csrf": "csrf-token-1", "role": "super_admin"},
            "page_title": "Administrators",
            "admins": admins,
            "roles": ["super_admin", "operator", "auditor"],
            "role_labels": {"super_admin": "Super admin", "operator": "Operator", "auditor": "Auditor"},
            "error_admin_id": None,
        },
    ).body.decode("utf-8")

    def serve(route):
        if route.request.url == page_url:
            route.fulfill(body=html, content_type="text/html")
        elif route.request.url.startswith("http://test.invalid/admin/static/"):
            path = urlsplit(route.request.url).path
            name = path.rsplit("/", 1)[-1]
            ctype = "application/javascript" if name.endswith(".js") else "text/css"
            route.fulfill(path=BASE_DIR / "static" / name, content_type=ctype)
        else:
            route.fulfill(status=200, content_type="text/html", body="ok")

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH"))
        page = browser.new_page()
        page.route("**/*", serve)
        page.goto(page_url)

        self_form = page.locator('form[action="/admin/admins/1/role"]')
        assert self_form.locator('select[name="role"]').is_disabled()
        assert page.locator('form[action="/admin/admins/1/status"]').count() == 0

        role_form = page.locator('form[action="/admin/admins/2/role"]')
        role_form.locator('select[name="role"]').select_option("auditor")
        with page.expect_request("http://test.invalid/admin/admins/2/role") as submitted, page.expect_navigation():
            role_form.locator('button[type="submit"]').click()
        fields = parse_qs(submitted.value.post_data)
        assert fields["role"] == ["auditor"]
        assert fields["_csrf"] == ["csrf-token-1"]
        page.goto(page_url)

        # Open admin 2's own reset details (index 1 in the rendered list).
        details = page.locator("details.admin-password-reset").nth(1)
        details.locator("summary").click()
        pw_form = page.locator('form[action="/admin/admins/2/password"]')
        pw_form.locator('input[name="password"]').fill("brand-new-pass-99")
        pw_form.locator('input[name="confirm_password"]').fill("brand-new-pass-99")
        with page.expect_request("http://test.invalid/admin/admins/2/password") as pw_submitted, page.expect_navigation():
            pw_form.locator('button[type="submit"]').click()
        pw_fields = parse_qs(pw_submitted.value.post_data)
        assert pw_fields["password"] == ["brand-new-pass-99"]
        assert pw_fields["_csrf"] == ["csrf-token-1"]
        browser.close()
