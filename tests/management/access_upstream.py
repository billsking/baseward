"""Disposable business MySQL and real user-bound MCP HTTP path.

Invoked via scripts/access_qa.py upstream; uses no environment-provided DSN.
"""

import asyncio
import base64
import json
import re

import httpx
from asgi_lifespan import LifespanManager
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings
from app.main import create_app
from tests.management.access_upgrade import management_url


def csrf(response):
    match = re.search(r'name="_csrf" value="([^"]+)"', response.text)
    assert match, response.status_code
    return match.group(1)


def value(response, field):
    match = re.search(r'name="' + field + r'" value="([^"]+)"', response.text)
    assert match, field
    return match.group(1)


def secret(response):
    match = re.search(r"<pre>([^<]+)</pre>", response.text)
    assert match
    return match.group(1)


def decode_mcp(response):
    assert response.status_code == 200, response.status_code
    if "text/event-stream" in response.headers.get("content-type", ""):
        messages = [
            json.loads(line[6:])
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        payload = next(row for row in messages if row.get("id") == 1)
    else:
        payload = response.json()
    assert payload.get("id") == 1 and "result" in payload
    result = payload["result"]
    failed = result.get("isError", False)
    assert isinstance(failed, bool)
    if result.get("structuredContent") is not None:
        content = result["structuredContent"]
    else:
        text = next(
            item["text"] for item in result["content"] if item.get("type") == "text"
        ).strip()
        try:
            content = json.loads(text)
        except json.JSONDecodeError:
            # FastMCP wraps ToolError JSON; reject other prefixes, malformed JSON or
            # a successful result pretending to be an error.
            wrapped = re.fullmatch(
                r"Error executing tool [A-Za-z0-9_]+: (\{.*\})", text, flags=re.DOTALL
            )
            if not failed or wrapped is None:
                raise
            content = json.loads(wrapped.group(1))
    assert isinstance(content, dict)
    if failed:
        assert isinstance(content.get("error"), dict)
        assert content["error"].get("code")
    return failed, content


async def check(url):
    endpoint = make_url(url)
    engine = create_async_engine(endpoint)
    try:
        # Container startup may not be finished yet.
        from app.db.schema import wait_for_db

        await wait_for_db(engine, attempts=60, interval=1)
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                "CREATE TABLE sales (id INT PRIMARY KEY, amount INT, private_note VARCHAR(32))"
            )
            await conn.exec_driver_sql(
                "INSERT INTO sales VALUES (1, 42, 'secret-fixture')"
            )
            await conn.exec_driver_sql("CREATE TABLE hidden (id INT PRIMARY KEY)")
            await conn.exec_driver_sql("INSERT INTO hidden VALUES (9)")
        settings = Settings(
            _env_file=None,
            master_key=base64.b64encode(b"u" * 32).decode(),
            db_url="sqlite+aiosqlite:///upstream_management.db",
            admin_user="root",
            admin_password="synthetic-owner-123",
            admin_mfa_mode="off",
            cookie_secure=False,
            mysql_export_enabled=False,
            datasource_health_interval_seconds=0,
            log_level="WARNING",
        )
        app = create_app(settings)
        async with LifespanManager(app):
            source = await app.state.services.datasources.create(
                "synthetic_source",
                endpoint.host,
                endpoint.port,
                endpoint.username,
                endpoint.password,
                endpoint.database,
            )
            await app.state.services.datasources.set_read_only(source.id, False)
            transport = httpx.ASGITransport(app=app)
            async with (
                httpx.AsyncClient(transport=transport, base_url="http://test") as admin,
                httpx.AsyncClient(transport=transport, base_url="http://test") as user,
            ):
                assert (
                    await admin.post(
                        "/admin/login",
                        data={
                            "username": "root",
                            "password": "synthetic-owner-123",
                        },
                    )
                ).status_code == 302
                a_csrf = csrf(await admin.get("/admin/access"))
                created = await admin.post(
                    "/admin/access/user-create",
                    data={
                        "_csrf": a_csrf,
                        "username": "ordinary-user",
                    },
                )
                assert created.status_code == 200
                temp = secret(created)
                assert (
                    await user.post(
                        "/portal/login",
                        data={
                            "_csrf": csrf(await user.get("/portal/login")),
                            "username": "ordinary-user",
                            "password": temp,
                        },
                    )
                ).headers["location"] == "/portal/password"
                password = "synthetic-changed-user-123"
                assert (
                    await user.post(
                        "/portal/password",
                        data={
                            "_csrf": csrf(await user.get("/portal/password")),
                            "old_password": temp,
                            "new_password": password,
                            "confirm_password": password,
                        },
                    )
                ).status_code == 303
                assert (
                    await user.post(
                        "/portal/login",
                        data={
                            "_csrf": csrf(await user.get("/portal/login")),
                            "username": "ordinary-user",
                            "password": password,
                        },
                    )
                ).headers["location"] == "/portal"
                page = await user.get("/portal")
                assert 'name="grant_id"' not in page.text
                assert (
                    await user.post(
                        "/portal/token/issue",
                        data={
                            "_csrf": csrf(page),
                            "grant_id": "00000000-0000-0000-0000-000000000000",
                        },
                    )
                ).status_code == 400

                scope = json.dumps(
                    {
                        "datasources": [source.id],
                        "tables": [[source.id, endpoint.database, "sales"]],
                        "columns": [
                            [source.id, endpoint.database, "sales", "id"],
                            [source.id, endpoint.database, "sales", "amount"],
                        ],
                        "unrestricted_tables": [],
                        "unrestricted_databases": [],
                    }
                )
                assert (
                    await admin.post(
                        "/admin/access/catalog",
                        data={
                            "_csrf": a_csrf,
                            "datasource_id": source.id,
                            "title": "Synthetic sales",
                            "summary": "Amount and ID",
                            "scope": scope,
                            "enabled": "1",
                        },
                    )
                ).status_code == 303
                home = await user.get("/portal")
                assert (
                    await user.post(
                        "/portal/request",
                        data={
                            "_csrf": csrf(home),
                            "datasource_id": source.id,
                            "revision": value(home, "revision"),
                            "choice": 0,
                            "purpose": "Synthetic QA",
                            "days": 1,
                        },
                    )
                ).status_code == 303
                pending = await user.get("/portal")
                assert 'name="grant_id"' not in pending.text
                fake_headers = {
                    "Authorization": "Bearer gw_p." + "x" * 40,
                    "Accept": "application/json, text/event-stream",
                }

                def payload(sql):
                    return {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "execute_sql",
                            "arguments": {
                                "datasource": "synthetic_source",
                                "sql": sql,
                            },
                        },
                    }

                assert (
                    await user.post(
                        "/mcp",
                        headers=fake_headers,
                        json=payload("SELECT id, amount FROM sales"),
                    )
                ).status_code == 401
                queue = await admin.get("/admin/access")
                approved = await admin.post(
                    "/admin/access/decide",
                    data={
                        "_csrf": a_csrf,
                        "request_id": value(queue, "request_id"),
                        "decision": "approve",
                        "scope": scope,
                        "reason": "Synthetic QA approved",
                    },
                )
                assert approved.status_code == 303
                home = await user.get("/portal")
                issued = await user.post(
                    "/portal/token/issue",
                    data={
                        "_csrf": csrf(home),
                        "grant_id": value(home, "grant_id"),
                    },
                )
                assert issued.status_code == 200
                headers = {
                    "Authorization": "Bearer " + secret(issued),
                    "Accept": "application/json, text/event-stream",
                }
                assert headers["Authorization"].startswith("Bearer gw_p.")

                async def query(sql):
                    return decode_mcp(
                        await user.post("/mcp", headers=headers, json=payload(sql))
                    )

                failed, result = await query("SELECT id, amount FROM sales")
                assert not failed and result["rows"] == [[1, 42]], result
                for sql in (
                    "SELECT private_note FROM sales",
                    "SELECT id FROM hidden",
                    "UPDATE sales SET amount=99 WHERE id=1",
                ):
                    failed, result = await query(sql)
                    assert failed and "error" in result, result
                revoked = await user.post(
                    "/portal/token/revoke",
                    data={
                        "_csrf": csrf(issued),
                        "token_id": value(issued, "token_id"),
                    },
                )
                assert revoked.status_code == 303
                assert (
                    await user.post(
                        "/mcp",
                        headers=headers,
                        json=payload("SELECT id, amount FROM sales"),
                    )
                ).status_code == 401
        async with engine.connect() as conn:
            assert (
                await conn.exec_driver_sql("SELECT amount FROM sales")
            ).scalar() == 42
    finally:
        await engine.dispose()


def run():
    with management_url("mysql") as url:
        asyncio.run(check(url))
    print(
        "PASS isolated upstream: pre-approval denied, approved read, column/table/write denied, revoke, data unchanged"
    )
    return 0
