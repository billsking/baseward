#!/usr/bin/env python
"""Zero-config demo bootstrap for docker-compose.demo.yml.

Runs inside the gateway container before uvicorn:
1. Generates GATEWAY_MASTER_KEY and a strong admin password on first run and persists them
   in /data/demo-secrets.env on the writable data volume (restarts reuse the same key).
2. Waits for the management MySQL, runs migrations, and seeds the initial super admin.
3. Registers the sample shop, the original demo agent and two scoped payment roles.
4. Prints local entry points and starts uvicorn. Credentials stay on the demo volume.

For docker-compose.demo.yml only. Never use these sample accounts in production.
"""

from __future__ import annotations

import asyncio
import base64
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import aiomysql  # noqa: E402
from sqlalchemy import or_, select  # noqa: E402

from app.clock import utcnow  # noqa: E402
from app.config import Settings  # noqa: E402
from app.datasources import databases as databases_module  # noqa: E402
from app.db.models import ApiToken, DataSource, DataSourceDatabase  # noqa: E402
from app.db.schema import (  # noqa: E402
    create_management_engine,
    create_session_factory,
    ensure_schema,
    seed_admin,
    wait_for_db,
)
from app.security.crypto import encrypt_secret  # noqa: E402
from app.tokens.scope import ColumnRef, TableRef, TokenScope  # noqa: E402
from app.tokens.service import TokenService  # noqa: E402

DEMO_DS_NAME = "demo-shop"
DEMO_DS_REMARK = "Demo shop / 客户、订单与支付流水（模拟数据）"
DEMO_DB_NAME = "demo_shop"
DEMO_BIZ_USER = "demo_reader"
DEMO_BIZ_PASSWORD = "demo-reader-local-pw"
DEMO_TOKEN_USER = "demo-agent"
PAYMENT_ROLES = {
    "pay-oncall": (
        "GATEWAY_DEMO_ONCALL_TOKEN",
        ("order_no", "channel", "status", "attempted_at"),
    ),
    "pay-support": ("GATEWAY_DEMO_SUPPORT_TOKEN", ("order_no", "phone")),
}
SECRETS_FILE_NAME = "demo-secrets.env"


def generate_demo_secrets() -> dict[str, str]:
    return {
        "GATEWAY_MASTER_KEY": base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
        "GATEWAY_ADMIN_PASSWORD": secrets.token_urlsafe(18),
    }


def _read_kv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                if value:
                    values[key.strip()] = value
    return values


def _write_kv_atomic(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Create a private file in the destination directory so replacement stays atomic.
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", delete=False
    )
    tmp = Path(handle.name)
    try:
        with handle:
            handle.write("".join(f"{key}={value}\n" for key, value in sorted(values.items())))
        # Windows may briefly deny replacement while another process holds the file.
        # Keep the old file intact even when the destination stays locked.
        for delay in (0.01, 0.04, 0.1, 0.2, None):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:
                if delay is None or getattr(exc, "winerror", None) not in (5, 32):
                    raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def load_or_create_secrets(path: Path) -> dict[str, str]:
    """Load persisted secrets, generating and atomically saving only the missing ones."""
    values = _read_kv(path)
    changed = False
    generated: dict[str, str] | None = None
    for key in ("GATEWAY_MASTER_KEY", "GATEWAY_ADMIN_PASSWORD"):
        if key not in values:
            if generated is None:
                generated = generate_demo_secrets()
            values[key] = generated[key]
            changed = True
    if changed or not path.exists():
        _write_kv_atomic(path, values)
    return values


def save_demo_token(path: Path, token: str, key: str = "GATEWAY_DEMO_TOKEN") -> None:
    values = _read_kv(path)
    values[key] = token
    _write_kv_atomic(path, values)


def build_banner(*, public_url: str, admin_user: str) -> str:
    base = public_url.rstrip("/")
    return "\n".join(
        [
            "BaseWard 一键演示 / BaseWard demo",
            f"管理后台 Admin UI  {base}/admin ({admin_user})",
            f"MCP                {base}/mcp",
            "支付排障 Payment triage",
            "  docker compose -f docker-compose.demo.yml exec gateway python scripts/demo_payment.py",
            f"客户示例 Customers   SELECT * FROM {DEMO_DB_NAME}.customers LIMIT 5",
        ]
    )


def demo_scopes(ds_id: int) -> dict[str, tuple[str, TokenScope]]:
    scopes = {
        DEMO_TOKEN_USER: (
            "GATEWAY_DEMO_TOKEN",
            TokenScope(
                datasources=frozenset({ds_id}),
                unrestricted_tables=frozenset(),
                unrestricted_databases=frozenset({(ds_id, DEMO_DB_NAME)}),
            ),
        )
    }
    for label, (key, columns) in PAYMENT_ROLES.items():
        scopes[label] = (
            key,
            TokenScope(
                datasources=frozenset({ds_id}),
                tables=frozenset({TableRef(ds_id, DEMO_DB_NAME, "pay_attempt")}),
                columns=frozenset(
                    ColumnRef(ds_id, DEMO_DB_NAME, "pay_attempt", col)
                    for col in columns
                ),
                unrestricted_tables=frozenset(),
                unrestricted_databases=frozenset(),
            ),
        )
    return scopes


async def _wait_for_business_db(
    host: str, port: int, timeout_seconds: int = 120
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    attempt = 0
    while True:
        attempt += 1
        conn = None
        try:
            conn = await aiomysql.connect(
                host=host,
                port=port,
                user=DEMO_BIZ_USER,
                password=DEMO_BIZ_PASSWORD,
                db=DEMO_DB_NAME,
                connect_timeout=5,
            )
            async with conn.cursor() as cur:
                await cur.execute("SELECT COUNT(*) FROM customers")
                await cur.fetchone()
            conn.close()
            conn = None
            return
        except Exception as exc:  # noqa: BLE001 - MySQL initdb scripts may still be running
            if conn is not None:
                conn.close()
            if asyncio.get_running_loop().time() >= deadline:
                raise RuntimeError(
                    "演示业务库等待超时，请查看 demo-db 容器日志"
                ) from exc
            print(f"[demo] 等待演示业务库就绪（第 {attempt} 次）：{exc}", flush=True)
            await asyncio.sleep(2)


async def prepare_demo_data(
    settings: Settings,
    mgmt_engine,
    secrets_path: Path,
    persisted: dict[str, str],
) -> None:
    factory = create_session_factory(mgmt_engine)
    await ensure_schema(mgmt_engine)
    async with factory() as session:
        await seed_admin(session, settings)

    biz_host = os.environ.get("DEMO_BUSINESS_HOST", "demo-db")
    biz_port = int(os.environ.get("DEMO_BUSINESS_PORT", "3306"))
    await _wait_for_business_db(biz_host, biz_port)

    async with factory() as session:
        ds_id = await session.scalar(
            select(DataSource.id).where(DataSource.name == DEMO_DS_NAME)
        )

    if ds_id is None:
        now = utcnow()
        async with factory() as session:
            row = DataSource(
                name=DEMO_DS_NAME,
                host=biz_host,
                port=biz_port,
                username=DEMO_BIZ_USER,
                password_cipher=encrypt_secret(
                    DEMO_BIZ_PASSWORD, settings.master_key_bytes
                ),
                default_database=DEMO_DB_NAME,
                is_read_only=1,
                enabled=1,
                tls_mode="disable",
                remark=DEMO_DS_REMARK,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.flush()
            session.add(
                DataSourceDatabase(
                    datasource_id=row.id,
                    name=DEMO_DB_NAME,
                    is_read_only=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.commit()
            ds_id = row.id
        await databases_module.sync_on_save(
            factory, ds_id, [DEMO_DB_NAME], DEMO_DB_NAME
        )

    token_service = TokenService(factory)
    # A valid shop token may predate this demo. Seed the two payment roles independently.
    for label, (key, scope) in demo_scopes(ds_id).items():
        existing = persisted.get(key)
        # Payment grants are editable. Never replace a deliberately revoked role on restart.
        if existing and (
            label in PAYMENT_ROLES
            or await token_service.authenticate(existing) is not None
        ):
            continue
        now = utcnow()
        async with factory() as session:
            clash = await session.scalar(
                select(ApiToken.id).where(
                    ApiToken.user_name == label,
                    ApiToken.enabled == 1,
                    or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
                )
            )
        name = label if clash is None else f"{label}-{secrets.token_hex(3)}"
        token_plain, _ = await token_service.create(name, scope)
        save_demo_token(secrets_path, token_plain, key)


async def amain() -> None:
    data_dir = Path(os.environ.get("GATEWAY_DATA_DIR", "/data"))
    secrets_path = data_dir / SECRETS_FILE_NAME

    os.environ.setdefault("GATEWAY_DB_HOST", "demo-db")
    os.environ.setdefault("GATEWAY_DB_PORT", "3306")
    os.environ.setdefault("GATEWAY_DB_NAME", "db_gateway")
    os.environ.setdefault("GATEWAY_DB_USER", "dbgw")
    os.environ.setdefault("GATEWAY_DB_PASSWORD", "dbgw-demo-local-pw")
    os.environ.setdefault("GATEWAY_ADMIN_USER", "admin")

    persisted = load_or_create_secrets(secrets_path)
    os.environ["GATEWAY_MASTER_KEY"] = persisted["GATEWAY_MASTER_KEY"]
    os.environ["GATEWAY_ADMIN_PASSWORD"] = persisted["GATEWAY_ADMIN_PASSWORD"]

    settings = Settings()
    mgmt_engine = create_management_engine(settings)
    try:
        await wait_for_db(mgmt_engine, attempts=60, interval=2)
        await prepare_demo_data(settings, mgmt_engine, secrets_path, persisted)
    finally:
        await mgmt_engine.dispose()

    admin_user = os.environ.get("GATEWAY_ADMIN_USER", "admin")
    public_url = os.environ.get(
        "DEMO_PUBLIC_URL",
        f"http://{os.environ.get('DEMO_BIND', '127.0.0.1')}:{os.environ.get('DEMO_HTTP_PORT', '8080')}",
    )
    print(build_banner(public_url=public_url, admin_user=admin_user), flush=True)

    port = os.environ.get("GATEWAY_PORT", "8080")
    os.execvp(
        "uvicorn", ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", port]
    )


if __name__ == "__main__":
    asyncio.run(amain())
