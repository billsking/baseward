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
        elif url.path == "/admin/static/app.css":
            route.fulfill(path=BASE_DIR / "static" / "app.css", content_type="text/css")
        elif url.path == "/admin/datasources/1/edit":
            request = Request(dict(type="http", method="GET", path=url.path, headers=[], query_string=b""))
            html = render(request, "datasource_form.html", {
                "session": {"username": "admin", "csrf": "test"}, "mode": "edit", "datasource": sources[0],
                "values": dict(sources[0], host="localhost", username="reader", databases=["sales", "logs"]),
                "database_remarks": {"sales": "John's <sales>"},
            }).body
            route.fulfill(body=html, content_type="text/html")
        elif url.path == "/admin/datasources/1/databases/refresh":
            route.fulfill(json=dict(databases=["logs", "sales", "archive"]))
        elif url.path == "/admin/tokens/scope/databases":
            selected = int(parse_qs(url.query)["datasource_id"][0])
            route.fulfill(json={"databases": [
                {"name": sources[selected - 1]["default_database"], "description": "Orders <daily>"}
            ]})
        elif url.path == "/admin/tokens/7/edit":
            request = Request(dict(type="http", method="GET", path=url.path, headers=[], query_string=b""))
            draft = dict(datasources=[1], tables=[[1, "sales", "orders"]],
                         columns=[[1, "sales", "orders", "phone"]], unrestricted_tables=[],
                         unrestricted_databases=[[1, "archive"]])
            if url.query == "legacy":
                draft = dict(datasources=[1, 2], tables=[[1, "sales", "orders"]], columns=[])
            if url.query == "second":
                draft = dict(datasources=[1, 2], tables=[], columns=[], unrestricted_tables=[],
                             unrestricted_databases=[[2, "history"]])
            if url.query == "whole":
                draft = dict(datasources=[1], unrestricted_tables=[1])
            if url.query == "broken":
                draft = dict(datasources=[0], tables=[], columns=[])
            context = {
                "session": {"username": "admin", "csrf": "test"}, "datasources": sources,
                "token": dict(id=7, user_name="reader", enabled=True),
                "scope_json": "{" if url.query == "truncated" else json.dumps(draft),
                "scope_version": 0,
            }
            if url.query == "conflict":
                saved = dict(
                    datasources=[2], tables=[], columns=[], unrestricted_tables=[],
                    unrestricted_databases=[[2, "history"]],
                )
                context.update({
                    "scope_json": json.dumps(draft),
                    "saved_scope_json": json.dumps(saved),
                    "scope_version": 2,
                    "conflict": True,
                    "reason": "ticket-42",
                })
            html = render(
                request, "token_edit.html", context
            ).body
            route.fulfill(body=html, content_type="text/html")
        elif url.path == "/admin/credentials/options":
            selected = int(parse_qs(url.query)["datasource_id"][0])
            database = sources[selected - 1]["default_database"]
            route.fulfill(json=dict(datasources=sources, datasource_id=selected,
                                    databases=[database], database=database))
        elif url.path == "/admin/tokens/scope/tables":
            route.fulfill(json=dict(total=1, databases=[dict(database="sales", total=1, description="Orders <daily>")],
                                    tables=[dict(database="sales", table="orders")]))
        elif url.path in ("/admin/tokens", "/admin/credentials/new", "/admin/credentials",
                          "/admin/short-credentials", "/admin/datasources/1/policy"):
            request = Request(dict(type="http", method="GET", path=url.path, headers=[], query_string=b""))
            context = {
                "session": {"username": "admin", "csrf": "test"}, "rows": [], "datasources": sources,
                "tokens": [dict(id=1, user_name="alice"), dict(id=2, user_name="bob")],
                "database_options": [dict(name="sales")], "long_max_days": 90, "short_ttl_minutes": 30,
                "allow_unmasked_export": True, "client_ip": "127.0.0.1",
            }
            if url.path in ("/admin/credentials", "/admin/short-credentials"):
                name = "short_credentials" if url.path.endswith("short-credentials") else "credentials"
                context.update({
                    "total": 0, "page": 1, "pages": 1, "page_size": 20,
                    "search_key": name + ".search", "path": url.path,
                    "search": "", "status": "",
                    "statuses": ["active", "expired", "revoked", "token_disabled", "token_expired"],
                    "prev_url": "", "next_url": "", "export_enabled": False,
                })
                template = name + ".html"
            elif url.path.endswith("/policy"):
                template = "policy.html"
                context.update({
                    "datasource": dict(id=1, name="warehouse", default_database="sales", is_read_only=True),
                    "database_rows": [
                        {"name": "sales", "stored_read_only": True, "is_read_only": True},
                        {"name": "logs", "stored_read_only": False, "is_read_only": True},
                    ],
                    "exposed_databases": ["sales", "logs"], "patterns": [], "rules": [],
                    "auto_rules": [], "has_preconfigured_writable": False,
                })
            elif url.path.endswith("/credentials/new"):
                template = "credentials_new.html"
            else:
                template = "tokens.html"
            html = render(request, template, context).body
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


def test_database_remark_drafts_and_filters(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/datasources/1/edit")
    sales = page.locator('.db-option:has([value="sales"])')
    remark = sales.locator("[data-db-remark]")
    payload = page.locator('[name="database_remarks"]')
    assert remark.input_value() == "John's <sales>"
    remark.fill("Retail")
    page.click("[data-db-refresh]")
    page.wait_for_selector('[name="databases"][value="archive"]')
    assert remark.input_value() == "Retail"
    assert page.input_value("[data-db-default]") == "sales"
    page.fill("[data-db-filter]", "retail")
    assert page.locator(".db-option:visible").count() == 1
    assert "1/3" in page.inner_text("[data-db-count]")
    page.click("[data-db-clear]")
    assert json.loads(payload.input_value()) == {"logs": ""}
    page.click("[data-db-all]")
    assert json.loads(payload.input_value()) == {"logs": "", "sales": "Retail"}
    page.fill("[data-db-filter]", "")
    page.select_option("[data-db-view]", "missing")
    assert page.locator(".db-option:visible .mono").all_text_contents() == ["logs"]
    page.select_option("[data-db-view]", "noted")
    sales.locator("[data-db-erase]").click()
    assert json.loads(payload.input_value()) == {"logs": "", "sales": ""}


def test_database_remark_unicode_limit_matches_batch_and_server(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/datasources/1/edit")
    field = page.locator('.db-option:has([value="sales"]) [data-db-remark]')
    valid = "📊" * 256
    field.fill(valid)
    assert field.input_value() == valid and field.evaluate("el => el.checkValidity()")
    field.fill(valid + "x")
    page.fill("[data-db-filter]", "unrelated")
    assert field.is_visible() and not field.evaluate("el => el.checkValidity()")
    page.click(".db-batch summary")
    page.fill("[data-db-paste]", "sales\t" + valid)
    page.click("[data-db-preview]")
    page.click("[data-db-apply]")
    assert field.evaluate("el => el.checkValidity()")
    assert json.loads(page.input_value('[name="database_remarks"]'))["sales"] == valid


def test_refresh_preserves_missing_selected_database_and_default(browser_page):
    page = browser_page
    page.route("**/databases/refresh", lambda route: route.fulfill(json={"databases": ["logs"]}))
    page.goto("http://test.invalid/admin/datasources/1/edit")
    page.locator("[data-db-remark]").first.fill("Sales draft")
    page.click("[data-db-refresh]")
    page.locator(".db-option .error-text").wait_for()
    assert page.is_checked('[name="databases"][value="sales"]')
    assert page.input_value("[data-db-default]") == "sales"
    assert json.loads(page.input_value('[name="database_remarks"]'))["sales"] == "Sales draft"


@pytest.mark.parametrize("changed", [True, False])
def test_refresh_holds_save_and_preserves_edits_on_failure(browser_page, changed):
    page = browser_page
    pending = []
    page.route("**/databases/refresh", lambda route: pending.append(route))
    page.goto("http://test.invalid/admin/datasources/1/edit")
    save = page.locator('[data-db-form] button[type="submit"]')
    with page.expect_request("**/databases/refresh"):
        page.click("[data-db-refresh]")
    assert save.is_disabled()
    page.locator("[data-db-remark]").first.fill("Still here")
    if changed:
        page.fill('[name="host"]', "other-host")
        pending[0].fulfill(json={"databases": ["stale"]})
    else:
        pending[0].fulfill(status=400, json={"error": {"message": "Unavailable"}})
    page.locator("[data-db-status].error-text").wait_for()
    assert save.is_enabled()
    assert not page.locator('[name="databases"][value="stale"]').count()
    assert json.loads(page.input_value('[name="database_remarks"]'))["sales"] == "Still here"


def test_database_remark_batch_requires_current_preview(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/datasources/1/edit")
    page.click(".db-batch summary")
    page.fill("[data-db-paste]", "sales\tA\nsales\tB\nlogs\t" + "x" * 257)
    page.click("[data-db-preview]")
    assert page.is_disabled("[data-db-apply]")
    page.fill("[data-db-paste]", "sales\t\nlogs\t<new>\narchive\tinvalid")
    page.click("[data-db-preview]")
    assert page.locator("[data-db-changes] .error-text").count() == 1
    assert page.is_enabled("[data-db-apply]")
    page.uncheck('[name="databases"][value="logs"]')
    assert page.is_disabled("[data-db-apply]")
    page.check('[name="databases"][value="logs"]')
    page.click("[data-db-preview]")
    payload = page.locator('[name="database_remarks"]')
    assert json.loads(payload.input_value()) == {"sales": "John's <sales>", "logs": ""}
    page.click("[data-db-apply]")
    assert json.loads(payload.input_value()) == {"sales": "", "logs": "<new>"}
    assert page.is_disabled("[data-db-apply]")
    fields = page.locator("[data-db-form]").evaluate("form => new FormData(form).getAll('database_remarks')")
    assert len(fields) == 1 and json.loads(fields[0]) == {"sales": "", "logs": "<new>"}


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


@pytest.mark.parametrize("path", ["/admin/tokens", "/admin/tokens/7/edit"])
def test_grant_reason_preserved_across_picker_changes(browser_page, path):
    page = browser_page
    page.goto("http://test.invalid" + path)
    form = page.locator("[data-scope-form]")
    reason = form.locator('[name="reason"]')
    reason.fill("ticket-42")
    page.locator('.scope-ds-checkbox[data-ds="1"]').click()
    assert form.evaluate("el => new FormData(el).get('reason')") == "ticket-42"
    assert reason.get_attribute("maxlength") == "256"


def test_token_scope_modules_render_and_serialize(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens")
    assert page.locator("[data-scope-submit]").is_enabled()
    page.check('.scope-ds-checkbox[data-ds="1"]')
    assert json.loads(page.input_value('[name="scope_payload"]'))["datasources"] == [1]
    page.locator('[data-ds-pick]').first.click()
    page.check('[name="scope_table_mode"][value="list"]')
    page.locator(".scope-table-row code", has_text="sales.orders").wait_for()
    option = page.locator('.scope-select option[value="sales"]').first
    assert option.text_content() == "sales · Orders <daily> (1)"
    page.keyboard.press("Escape")
    page.locator('[data-scope-preview]').click()
    page.locator('[role="dialog"]').wait_for()


def test_token_creation_disabled_when_scope_module_fails(browser_page):
    page = browser_page
    page.route("**/scope_model.js*", lambda route: route.abort())
    page.goto("http://test.invalid/admin/tokens")
    assert page.locator("[data-scope-submit]").is_disabled()


def test_scope_conflict_keeps_draft_shows_latest_diff_and_requires_confirmation(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit?conflict")
    assert page.locator('input[name="scope_version"]').input_value() == "2"
    assert json.loads(page.input_value('[name="scope_payload"]'))["datasources"] == [1]
    assert page.input_value('[name="reason"]') == "ticket-42"
    diff = page.locator("[data-scope-diff]")
    assert diff.is_visible()
    sections = diff.locator("section")
    assert sections.count() == 2
    text = diff.inner_text()
    assert "orders" in text and "history" in text
    assert "最新已保存授权与本地草稿的差异" in text
    submit = page.locator("[data-scope-submit]")
    confirm = page.locator("[data-scope-conflict-confirm]")
    assert confirm.get_attribute("required") is not None
    assert submit.is_disabled()
    confirm.check()
    assert submit.is_enabled()
    confirm.uncheck()
    assert submit.is_disabled()
    confirm.check()
    assert submit.is_enabled()
    page.locator("[data-scope-preview]").click()
    page.locator('[role="dialog"]').wait_for()
    page.keyboard.press("Escape")
    assert submit.is_enabled()


def test_scope_simulation_checks_draft_and_discards_stale_responses(browser_page):
    page = browser_page
    requests, pending = [], []

    def respond(route):
        data = route.request.post_data_json
        requests.append((route.request.headers["x-csrf-token"], data))
        if data["sql"] == "SELECT 1" and data["datasource_id"] == 1:
            pending.append(route)
        elif data["datasource_id"] == 2:
            route.fulfill(json=dict(allowed=False, code="DATASOURCE_DENIED", message="out of scope"))
        else:
            route.fulfill(json=dict(allowed=True, rewritten=True, masking_complete=True,
                                    masked=[dict(position=1, name="phone", strategy="mask")]))

    page.route("**/tokens/scope/simulate", respond)
    page.goto("http://test.invalid/admin/tokens")
    page.click("[data-scope-simulate]")
    assert page.locator("[data-scope-form-error]").is_visible()
    page.check('.scope-ds-checkbox[data-ds="1"]')
    before = page.input_value('[name="scope_payload"]')
    page.click("[data-scope-simulate]")
    run = page.locator(".scope-dialog-foot .btn-primary")
    result = page.locator(".scope-check-result")
    assert run.is_disabled()
    page.fill(".scope-textarea", "SELECT * FROM users")
    assert page.locator('.scope-check-fields option[value="sales"]').text_content() == "sales · Orders <daily>"
    run.click()
    result.locator("code").wait_for()
    assert "#1 phone" in result.inner_text()
    csrf, sent = requests[0]
    assert csrf == "test" and sent["scope_payload"] == before
    assert sent["scope_ds_mode"] == "specified" and sent["database"] == "sales"
    page.fill(".scope-textarea", "SELECT 1")
    assert not result.inner_text()
    with page.expect_request("**/tokens/scope/simulate"):
        run.click()
    page.locator(".scope-dialog select").first.select_option("2")
    run.click()
    result.locator(".scope-note-warning").wait_for()
    with page.expect_response("**/tokens/scope/simulate"):
        pending[0].fulfill(json=dict(allowed=True, masking_complete=True, masked=[]))
    page.wait_for_load_state("networkidle")
    assert "DATASOURCE_DENIED" in result.inner_text()
    assert requests[-1][1]["database"] == "logs"
    page.keyboard.press("Escape")
    assert page.input_value('[name="scope_payload"]') == before


def test_preview_and_diff_show_column_database_and_global_changes(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit")
    diff = page.locator("[data-scope-diff]")
    assert diff.is_hidden()
    page.click("[data-scope-preview]")
    assert "sales.orders · phone" in page.inner_text(".scope-preview")
    page.keyboard.press("Escape")
    confirmations = []

    def confirm(dialog):
        confirmations.append(dialog.message)
        dialog.dismiss() if len(confirmations) == 2 else dialog.accept()

    page.on("dialog", confirm)
    scope = dict(datasources=[1], tables=[[1, "sales", "orders"], [1, "sales", "items"]],
                 columns=[], unrestricted_tables=[], unrestricted_databases=[[1, "new_db"]])
    page.evaluate("""scope => localStorage.setItem('dbgw.scope.templates.v1',
                   JSON.stringify([{name:'wider', scope}]))""", scope)
    page.click("[data-scope-template]")
    page.click(".scope-template-row .btn-secondary")
    added, removed = diff.locator("section").all_inner_texts()
    assert "new_db" in added and "items" in added and "orders" in added
    assert "archive" in removed and "phone" in removed
    assert diff.locator("p.scope-note-warning").is_visible()
    page.click("[data-scope-submit]")
    assert len(confirmations) == 2
    page.check('input[name="scope_ds_mode"][value="all"]')
    assert page.evaluate("tr('scope.global')") in diff.inner_text()
    page.click("[data-scope-reset]")
    assert page.evaluate("tr('scope.global')") in diff.inner_text()
    page.check('input[name="scope_ds_mode"][value="specified"]')
    assert page.evaluate("tr('scope.validate_no_ds')") in diff.inner_text()


def test_widening_only_column_grants_requires_confirmation(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit")
    page.on("dialog", lambda dialog: dialog.accept())
    page.evaluate("""() => {
        const scope = JSON.parse(document.querySelector('[data-scope-picker]').dataset.initial);
        scope.columns = [];
        localStorage.setItem('dbgw.scope.templates.v1', JSON.stringify([{name:'all fields', scope}]));
    }""")
    page.click("[data-scope-template]")
    page.click(".scope-template-row .btn-secondary")
    diff = page.locator("[data-scope-diff]")
    assert page.evaluate("tr('scope.all_columns')") in diff.inner_text()
    assert page.evaluate("tr('scope.widening')") in diff.inner_text()
    assert "phone" in diff.inner_text()


def test_truncated_scope_disables_editing_instead_of_defaulting_to_global(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit?truncated")
    assert page.evaluate("tr('scope.invalid_snapshot')") in page.inner_text("[data-scope-form-error]")
    for selector in ("[data-scope-submit]", "[data-scope-preview]", "[data-scope-simulate]"):
        assert page.is_disabled(selector)
    assert not page.is_checked('input[name="scope_ds_mode"][value="all"]')


def test_copy_rejects_incomplete_response_and_accepts_valid_retry(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit")
    draft = page.input_value('[name="scope_payload"]')
    page.on("dialog", lambda dialog: dialog.accept())
    page.route("**/scope/presets?*", lambda route: route.fulfill(json=dict(
        page=1, pages=1, tokens=[dict(id=9, user_name="another", enabled=True, summary="global")])))
    replies = [{}, dict(scope=dict(datasources=[], tables=[], columns=[]))]
    page.route("**/tokens/9/scope", lambda route: route.fulfill(json=replies.pop(0)))
    page.click("[data-scope-copy]")
    page.click(".scope-template-row .btn-secondary")
    page.locator(".scope-dialog-body [role=alert]").wait_for()
    assert page.input_value('[name="scope_payload"]') == draft
    page.click(".scope-template-row .btn-secondary")
    page.locator(".scope-dialog").wait_for(state="detached")
    assert page.is_checked('input[name="scope_ds_mode"][value="all"]')
    assert page.evaluate("tr('scope.widening')") in page.inner_text("[data-scope-diff]")


def test_dismissed_copy_cannot_overwrite_a_newer_draft(browser_page):
    page = browser_page
    pending = []
    page.goto("http://test.invalid/admin/tokens/7/edit")
    page.on("dialog", lambda dialog: dialog.accept())
    page.route("**/scope/presets?*", lambda route: route.fulfill(json=dict(
        page=1, pages=1, tokens=[dict(id=9, user_name="another", enabled=True, summary="global")])))
    page.route("**/tokens/9/scope", pending.append)
    page.click("[data-scope-copy]")
    with page.expect_request("**/tokens/9/scope"):
        page.click(".scope-template-row .btn-secondary")
    page.keyboard.press("Escape")
    page.check('.scope-ds-checkbox[data-ds="2"]')
    draft = page.input_value('[name="scope_payload"]')
    with page.expect_response("**/tokens/9/scope"):
        pending[0].fulfill(json=dict(scope=dict(datasources=[], tables=[], columns=[])))
    page.wait_for_load_state("networkidle")
    assert page.input_value('[name="scope_payload"]') == draft
    assert "events" in page.inner_text("[data-scope-diff]")


def test_malformed_template_does_not_widen_column_access(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit")
    draft = page.input_value('[name="scope_payload"]')
    invalid = json.loads(draft) | {"columns": None}
    page.evaluate("""scope => localStorage.setItem('dbgw.scope.templates.v1',
                   JSON.stringify([{name:'invalid', scope}]))""", invalid)
    page.on("dialog", lambda dialog: dialog.accept())
    page.click("[data-scope-template]")
    page.click(".scope-template-row .btn-secondary")
    assert page.input_value('[name="scope_payload"]') == draft
    assert page.locator(".scope-dialog-body [role=alert]").is_visible()


def test_legacy_mixed_scope_does_not_widen_unconfigured_source(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit?legacy")
    current = json.loads(page.input_value('[name="scope_payload"]'))
    assert current["datasources"] == [1, 2]
    assert current["unrestricted_tables"] == []
    page.click("[data-scope-preview]")
    assert page.evaluate("tr('scope.mode_no_tables')") in page.locator(".scope-preview-card").last.inner_text()
    page.keyboard.press("Escape")
    page.click("[data-ds-select-all]")
    assert json.loads(page.input_value('[name="scope_payload"]')) == current
    assert page.locator("[data-scope-diff]").is_hidden()
    page.route("**/tokens/scope/simulate", lambda route: route.fulfill(
        json=dict(allowed=False, code="DATABASE_DENIED", message="No tables")))
    page.click("[data-scope-simulate]")
    page.locator(".scope-dialog select").first.select_option("2")
    page.fill(".scope-textarea", "SELECT 1")
    with page.expect_request("**/tokens/scope/simulate") as request:
        page.click(".scope-dialog-foot .btn-primary")
    assert json.loads(request.value.post_data_json["scope_payload"]) == current


def test_simulation_prefers_an_accessible_source_and_database(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit?second")
    page.route("**/tokens/scope/databases?datasource_id=2", lambda route: route.fulfill(
        json=dict(databases=[dict(name="logs"), dict(name="history")])))
    page.click("[data-scope-simulate]")
    source, database = page.locator(".scope-dialog select").all()
    assert source.input_value() == "2"
    database.locator('option[value="history"]').wait_for(state="attached")
    assert database.input_value() == "history"
    # An operator can still select a source without grants to check the denial.
    source.select_option("1")
    database.locator('option[value="sales"]').wait_for(state="attached")
    assert database.input_value() == "sales"


def test_empty_selection_cannot_be_saved_as_a_full_access_template(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens")
    page.click("[data-scope-template]")
    page.fill(".scope-inline-form input", "draft")
    page.click(".scope-inline-form .btn-primary")
    assert page.evaluate("tr('scope.validate_no_ds')") in page.inner_text(".scope-dialog-body")
    assert not page.locator(".scope-template-row").count()


def test_explicit_all_access_template_round_trips_and_warns_on_expansion(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens")
    page.check('input[name="scope_ds_mode"][value="all"]')
    page.click("[data-scope-template]")
    page.fill(".scope-inline-form input", "global")
    page.click(".scope-inline-form .btn-primary")
    label = page.evaluate("tr('scope.global')")
    assert label in page.inner_text(".scope-template-row")
    page.keyboard.press("Escape")
    page.check('input[name="scope_ds_mode"][value="specified"]')
    page.goto("http://test.invalid/admin/tokens/7/edit")
    page.on("dialog", lambda dialog: dialog.accept())
    page.click("[data-scope-template]")
    page.click(".scope-template-row .btn-secondary")
    assert page.is_checked('input[name="scope_ds_mode"][value="all"]')
    assert label in page.inner_text("[data-scope-diff]")
    assert page.evaluate("tr('scope.widening')") in page.inner_text("[data-scope-diff]")


def test_legacy_empty_template_does_not_replace_the_saved_grants(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit")
    before = page.input_value('[name="scope_payload"]')
    empty = dict(datasources=[], tables=[], columns=[], unrestricted_tables=[], unrestricted_databases=[])
    page.evaluate("""scope => localStorage.setItem('dbgw.scope.templates.v1',
                   JSON.stringify([{name:'empty', scope}]))""", empty)
    page.on("dialog", lambda dialog: dialog.accept())
    page.click("[data-scope-template]")
    page.click(".scope-template-row .btn-secondary")
    assert page.input_value('[name="scope_payload"]') == before
    assert page.locator("[data-scope-diff]").is_hidden()
    assert page.evaluate("tr('scope.validate_no_ds')") in page.inner_text(".scope-dialog-body")


def test_replacing_broken_scope_with_full_access_warns_before_saving(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit?broken")
    diff = page.locator("[data-scope-diff]")
    assert page.evaluate("tr('scope.validate_no_ds')") in diff.inner_text()
    page.check('input[name="scope_ds_mode"][value="all"]')
    assert page.evaluate("tr('scope.broken')") in diff.inner_text()
    assert page.evaluate("tr('scope.widening')") in diff.inner_text()
    confirmations = []

    def reject(dialog):
        confirmations.append(dialog.message)
        dialog.dismiss()

    page.on("dialog", reject)
    page.click("[data-scope-submit]")
    assert confirmations == [page.evaluate("tr('scope.confirm_expand')")]


def test_narrowing_whole_source_shows_all_entries_without_expansion(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/tokens/7/edit?whole")
    page.on("dialog", lambda dialog: dialog.accept())
    scope = dict(datasources=[1], tables=[[1, "sales", f"t{i:03}"] for i in range(101)],
                 unrestricted_tables=[], unrestricted_databases=[[1, "archive"]])
    scope["columns"] = [[1, "sales", "t100", "<em>phone</em>"]]
    page.evaluate("""scope => localStorage.setItem('dbgw.scope.templates.v1',
                   JSON.stringify([{name:'narrower', scope}]))""", scope)
    page.click("[data-scope-template]")
    page.click(".scope-template-row .btn-secondary")
    diff = page.locator("[data-scope-diff]")
    assert not diff.locator("p.scope-note-warning").count()
    diff.locator("button").click()
    assert diff.locator("section").first.locator("code").count() == 102
    assert not diff.locator("em").count()
    page.click("[data-scope-preview]")
    preview = page.locator(".scope-preview")
    preview.locator("button").click()
    assert "sales.t100 · <em>phone</em>" in preview.inner_text()
    assert not preview.locator("em").count()


def test_scope_simulation_all_mode_and_uncertain_masking(browser_page):
    page = browser_page
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("http://test.invalid/admin/tokens")
    page.check('input[name="scope_ds_mode"][value="all"]')
    page.click("[data-scope-simulate]")
    page.route("**/tokens/scope/simulate", lambda route: route.fulfill(
        json=dict(allowed=True, masking_complete=False, masked=[])))
    page.fill(".scope-textarea", "SELECT * FROM a JOIN b ON a.id=b.id")
    with page.expect_request("**/tokens/scope/simulate") as req:
        page.click(".scope-dialog-foot .btn-primary")
    assert req.value.post_data_json["scope_ds_mode"] == "all"
    page.locator(".scope-check-result .scope-note-warning").wait_for()
    assert page.evaluate("tr('scope.unknown_mask')") in page.inner_text(".scope-check-result")
    assert page.locator(".scope-dialog-body").evaluate("el => el.scrollWidth <= el.clientWidth")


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
        row = page.locator('tr:has(form[action="/admin/admins/2/role"])')
        row_height = row.bounding_box()["height"]
        details = page.locator("details.admin-password-reset").nth(1)
        details.locator("summary").click()
        page.wait_for_timeout(80)
        pw_form = page.locator('form[action="/admin/admins/2/password"]')
        box = pw_form.bounding_box()
        viewport = page.viewport_size
        assert abs(row.bounding_box()["height"] - row_height) < 1
        assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"]
        assert box["y"] >= 0 and box["y"] + box["height"] <= viewport["height"]
        pw_form.locator('input[name="password"]').fill("brand-new-pass-99")
        pw_form.locator('input[name="confirm_password"]').fill("brand-new-pass-99")
        with page.expect_request("http://test.invalid/admin/admins/2/password") as pw_submitted, page.expect_navigation():
            pw_form.locator('button[type="submit"]').click()
        pw_fields = parse_qs(pw_submitted.value.post_data)
        assert pw_fields["password"] == ["brand-new-pass-99"]
        assert pw_fields["_csrf"] == ["csrf-token-1"]
        browser.close()


@pytest.mark.parametrize("path", ["/admin/tokens", "/admin/credentials", "/admin/short-credentials"])
def test_list_filters_align_on_desktop_and_fill_mobile_width(browser_page, path):
    page = browser_page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto("http://test.invalid" + path)
    desktop = page.evaluate("""() => {
      const row = document.querySelector('form.filter-row');
      const fields = Array.from(row.querySelectorAll(':scope > label.field'));
      const input = fields[0].querySelector('input');
      const select = fields[1].querySelector('select');
      const button = row.querySelector('.filter-actions button[type="submit"]');
      const ir = input.getBoundingClientRect(), sr = select.getBoundingClientRect(), br = button.getBoundingClientRect();
      return {
        labelled: fields.every(field => field.querySelector(':scope > span')),
        inputSelectDiff: Math.abs(ir.top - sr.top),
        buttonInputDiff: Math.abs(br.bottom - ir.bottom),
        buttonVisible: br.width > 0 && br.height > 0,
      };
    }""")
    assert desktop["labelled"] and desktop["buttonVisible"]
    assert desktop["inputSelectDiff"] <= 1
    assert desktop["buttonInputDiff"] <= 2

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("http://test.invalid" + path)
    mobile = page.evaluate("""() => {
      const row = document.querySelector('form.filter-row');
      const fields = Array.from(row.querySelectorAll(':scope > label.field'));
      const select = fields[1].querySelector('select').getBoundingClientRect();
      const button = row.querySelector('.filter-actions button[type="submit"]').getBoundingClientRect();
      const nav = Array.from(document.querySelectorAll('.nav a')).map(a => a.getBoundingClientRect());
      return {
        rowWidth: row.getBoundingClientRect().width,
        fieldWidths: fields.map(field => field.getBoundingClientRect().width),
        buttonBelowFields: button.top >= select.bottom,
        pageWidth: document.documentElement.scrollWidth,
        viewport: window.innerWidth,
        navHeights: nav.map(rect => rect.height),
        navInside: nav.every(rect => rect.left >= -1 && rect.right <= window.innerWidth + 1),
      };
    }""")
    assert mobile["pageWidth"] <= mobile["viewport"]
    assert mobile["buttonBelowFields"]
    assert all(abs(width - mobile["rowWidth"]) <= 1 for width in mobile["fieldWidths"])
    assert max(mobile["navHeights"]) <= 40
    assert mobile["navInside"]


def test_policy_confirm_checkbox_style_and_submit_gate(browser_page):
    page = browser_page
    page.goto("http://test.invalid/admin/datasources/1/policy")
    form = page.locator("form.policy-action").first
    label = form.locator("label.check")
    button = form.locator('button[type="submit"]')
    assert label.count() == 1
    assert label.evaluate("el => getComputedStyle(el).fontSize") == "12px"
    assert button.is_disabled()
    centers = page.evaluate("""() => {
      const form = document.querySelector('form.policy-action');
      const label = form.querySelector('label.check').getBoundingClientRect();
      const button = form.querySelector('button[type="submit"]').getBoundingClientRect();
      return [Math.abs((label.top + label.bottom) / 2 - (button.top + button.bottom) / 2)];
    }""")
    assert centers[0] <= 3
    form.locator('input[name="confirm"]').check()
    assert button.is_enabled()


def test_join_audit_list_detail_and_narrow_viewport():
    from types import SimpleNamespace
    from urllib.parse import parse_qs

    from app.clock import utcnow

    playwright = pytest.importorskip("playwright.sync_api")
    long_right = "members-readonly-very-long-datasource-name-会员只读源"
    pair = f"orders-ro → {long_right}"
    now = utcnow()
    main = SimpleNamespace(
        id=1,
        request_id="req-join-1",
        event_type="mcp_tool",
        user_name="tester",
        actor_name=None,
        actor_id=None,
        credential_account=None,
        client_ip="127.0.0.1",
        datasource_id=None,
        datasource_name=None,
        database_name=None,
        tool="join_query",
        status="success",
        deny_reason=None,
        duration_ms=25,
        row_count=2,
        created_at=now,
        finished_at=now,
        sql_text="SELECT id FROM orders",
        error_message=None,
        mask_mode="inherit",
        token_prefix="gw_test",
    )
    legs = [
        SimpleNamespace(
            side="left", join_type="left", datasource_name="orders-ro", datasource_id=1,
            database_name="trade", table_name="orders", key_column="user_id", row_count=2,
            batch_count=1, attempted_batch_count=1, batch_key_counts=None, duration_ms=5,
            status="success", failed_stage=None, sql_template="SELECT id FROM orders",
        ),
        SimpleNamespace(
            side="right", join_type="left", datasource_name=long_right, datasource_id=2,
            database_name="crm", table_name="members", key_column="id", row_count=0,
            batch_count=0, attempted_batch_count=0, batch_key_counts=None, duration_ms=None,
            status="skipped", failed_stage=None, sql_template="SELECT `tier` FROM `members` WHERE `id` IN (%s)",
        ),
    ]
    raw = {
        "from": "", "to": "", "user_name": "", "datasource_name": long_right,
        "status": "success", "q": "", "actor": "",
    }

    def list_html(request):
        return render(request, "audit.html", {
            "session": {"username": "admin", "csrf": "c" * 64}, "rows": [main],
            "join_sources": {1: pair}, "total": 1, "page": 1, "pages": 1, "raw": raw,
            "prev_url": None, "next_url": None,
        }).body

    def detail_html(request):
        back = request.query_params.get("back", "")
        if not (back == "/admin/audit" or back.startswith("/admin/audit?")) or "\\" in back:
            back = "/admin/audit"
        return render(request, "audit_detail.html", {
            "session": {"username": "admin", "csrf": "c" * 64}, "row": main,
            "back_url": back, "scope_event": False, "join_legs": legs,
            "detail": None, "page_title": "audit detail",
        }).body

    def serve(route):
        url = urlsplit(route.request.url)
        if url.path.startswith("/admin/static/") and url.path.endswith(".css"):
            route.fulfill(path=BASE_DIR / "static" / url.path.split("/")[-1], content_type="text/css")
        elif url.path.startswith("/admin/static/") and url.path.endswith(".js"):
            route.fulfill(path=BASE_DIR / "static" / url.path.split("/")[-1], content_type="application/javascript")
        elif url.path == "/admin/audit":
            request = Request(dict(
                type="http", method="GET", path=url.path, headers=[],
                query_string=url.query.encode(),
            ))
            route.fulfill(body=list_html(request), content_type="text/html")
        elif url.path == "/admin/static/baseward-logo-reverse.png":
            route.fulfill(path=BASE_DIR / "static" / "baseward-logo-reverse.png", content_type="image/png")
        elif url.path == "/admin/audit/req-join-1":
            request = Request(dict(
                type="http", method="GET", path=url.path, headers=[],
                query_string=url.query.encode(),
            ))
            route.fulfill(body=detail_html(request), content_type="text/html")
        else:
            route.fulfill(status=204)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH"))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        try:
            page.goto(f"http://test.invalid/admin/audit?status=success&datasource_name={long_right}")
            assert page.locator('select[name="status"] option[value="skipped"]').count() == 0
            assert page.locator(".join-sources").inner_text() == pair
            no_page_overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            assert no_page_overflow

            # Keyboard navigation to detail link preserves the active filters via back=.
            page.locator("tbody tr").first.locator("a.link").focus()
            page.keyboard.press("Enter")
            page.wait_for_url(lambda url: "/admin/audit/req-join-1?back=" in url)
            back = parse_qs(urlsplit(page.url).query)["back"][0]
            assert back.startswith("/admin/audit?status=success")
            assert page.locator(".page-actions a.btn").get_attribute("href") == back

            # Detail legs render statuses; narrow 390px scrolls inside the table container only.
            assert page.locator(".badge-skipped").inner_text() != ""
            assert pair in page.locator(".detail-grid").inner_text()
            assert page.locator("pre.sql").count() == 2
            page.set_viewport_size({"width": 390, "height": 844})
            metrics = page.evaluate("""() => {
              const wrap = document.querySelector('.card .table-wrap');
              wrap.scrollLeft = 180;
              return {
                pageWidth: document.documentElement.scrollWidth,
                viewport: window.innerWidth,
                innerScrollable: wrap.scrollWidth > wrap.clientWidth,
                scrolled: wrap.scrollLeft > 0,
              };
            }""")
            assert metrics["pageWidth"] <= metrics["viewport"]
            assert metrics["innerScrollable"] and metrics["scrolled"]

            page.locator(".page-actions a.btn").focus()
            page.keyboard.press("Enter")
            page.wait_for_url(lambda url: "/admin/audit?status=success" in url)
            assert "datasource_name=" in page.url
        finally:
            browser.close()
