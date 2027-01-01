"""Disposable 025 acceptance. Invoked only via scripts/access_qa.py."""

import asyncio
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from unittest.mock import patch

from sqlalchemy import inspect

from app.access.service import AccessService
from app.clock import utcnow
from app.config import Settings
from app.db import schema
from app.db.models import AdminUser, ApiToken, Base, DataSource
from app.errors import ValidationError
from app.security.crypto import generate_token, hash_password, hash_token, token_prefix
from app.tokens.scope import TokenScope
from app.tokens.service import TokenService


@contextmanager
def management_url(backend):
    if backend == "sqlite":
        yield "sqlite+aiosqlite:///upgrade.db"
        return
    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("Docker CLI missing. No server test was run.")
    # No inherited contexts, registries, bind mounts, host credentials or external DSNs.
    host = (
        "npipe:////./pipe/docker_engine"
        if os.name == "nt"
        else "unix:///var/run/docker.sock"
    )
    config = Path.cwd() / "docker-config"
    config.mkdir()

    def cli(*args):
        return subprocess.run(
            [docker, "--config", str(config), "--host", host, *args],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            timeout=120,
        ).stdout.strip()

    password = secrets.token_hex(24)
    if backend == "mysql":
        image, port, path, driver = (
            "mysql:8.4.13",
            3306,
            "/var/lib/mysql",
            "mysql+aiomysql",
        )
        env = [
            "MYSQL_DATABASE=access_test",
            "MYSQL_USER=runner",
            f"MYSQL_PASSWORD={password}",
            "MYSQL_RANDOM_ROOT_PASSWORD=yes",
        ]
    else:
        image, port, path, driver = (
            "postgres:16.16",
            5432,
            "/var/lib/postgresql/data",
            "postgresql+asyncpg",
        )
        env = [
            "POSTGRES_DB=access_test",
            "POSTGRES_USER=runner",
            f"POSTGRES_PASSWORD={password}",
        ]
    cid = cli(
        "create",
        "--pull=never",
        "--tmpfs",
        path,
        "-p",
        f"127.0.0.1::{port}",
        *[arg for item in env for arg in ("-e", item)],
        image,
    )
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise RuntimeError("Unexpected Docker container id")
    try:
        cli("start", cid)
        address = cli("port", cid, f"{port}/tcp")
        if not re.fullmatch(r"127\.0\.0\.1:\d+", address):
            raise RuntimeError("Expected one private loopback port")
        yield f"{driver}://runner:{password}@{address}/access_test"
    finally:
        cli("rm", "-f", "-v", cid)


async def upgrade(engine):
    await schema.wait_for_db(engine, attempts=60, interval=1)
    if engine.dialect.name == "mysql":
        old = Path("before025")
        old.mkdir()
        for path in schema.MIGRATIONS_DIR.glob("*.sql"):
            if path.name < "025":
                shutil.copyfile(path, old / path.name)
        with patch.object(schema, "MIGRATIONS_DIR", old):
            await schema.ensure_schema(engine)
    else:
        tables = [
            t
            for t in Base.metadata.sorted_tables
            if not t.name.startswith("access_") and t.name != "user_access_token"
        ]
        async with engine.begin() as conn:
            await conn.run_sync(lambda db: Base.metadata.create_all(db, tables=tables))

    async def names():
        async with engine.connect() as conn:
            return set(await conn.run_sync(lambda db: inspect(db).get_table_names()))

    additions = {
        "access_user",
        "access_request",
        "access_catalog",
        "access_grant",
        "user_access_token",
    }
    assert not additions.intersection(await names())
    factory = schema.create_session_factory(engine)
    legacy = generate_token()
    async with factory.begin() as db:
        now = utcnow()
        db.add(
            ApiToken(
                user_name="alice",
                token_hash=hash_token(legacy),
                token_prefix=token_prefix(legacy),
                token_kind="access",
                actor_policy="ignore",
                enabled=1,
                created_at=now,
            )
        )
        admin = AdminUser(
            username="owner",
            role="super_admin",
            enabled=1,
            session_version=0,
            password_hash=hash_password("synthetic-owner-pass"),
            created_at=now,
            updated_at=now,
        )
        source = DataSource(
            name="private",
            host="127.0.0.1",
            port=1,
            username="fixture",
            default_database="orders_db",
            password_cipher="unused",
            enabled=1,
            is_read_only=0,
            created_at=now,
            updated_at=now,
        )
        db.add_all([admin, source])
        await db.flush()
    await schema.ensure_schema(engine)
    await schema.ensure_schema(engine)
    assert additions <= await names()
    service = AccessService(factory)
    tokens = TokenService(factory)
    principal = await tokens.authenticate(legacy)
    assert principal and not principal.user_bound and not principal.scope.restricted
    user = await service.create_user("alice", "temporary-qa-123", admin.id)
    await service.change_password(user.id, "temporary-qa-123", "changed-qa-123")
    assert not await service.list_tokens(user.id)
    ds = source.id
    scope = TokenScope.from_dict(
        dict(
            datasources=[ds],
            tables=[[ds, "orders_db", "sales"]],
            columns=[[ds, "orders_db", "sales", "id"]],
            unrestricted_tables=[],
            unrestricted_databases=[],
        )
    )
    entry = await service.configure_catalog(
        ds, "Sales", "Summary", {"Totals": scope}, True, admin.id
    )
    request = await service.request_access(
        user.id, ds, "QA", 1, revision=entry.revision, choice=0
    )

    async def race(operation):
        results = await asyncio.gather(operation(), operation(), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(
                result, ValidationError
            ):
                raise result
        success = [
            result for result in results if not isinstance(result, ValidationError)
        ]
        assert len(success) == 1
        return success[0]

    await race(lambda: service.decide_request(request.id, admin.id, True, "OK", scope))
    (grant,) = await service.list_grants(user.id)
    plain, token = await race(lambda: service.issue_token(user.id, grant.id))
    await schema.ensure_schema(engine)
    principal = await tokens.authenticate(plain)
    assert principal and principal.user_bound and principal.scope == scope
    await service.revoke_grant(grant.id, admin.id)
    assert not await tokens.authenticate(plain)
    assert await tokens.authenticate(legacy)


def run(backend):
    async def check(url):
        settings = Settings(
            _env_file=None, db_url=url, master_key=base64.b64encode(b"q" * 32).decode()
        )
        engine = schema.create_management_engine(settings)
        try:
            await upgrade(engine)
        finally:
            await engine.dispose()

    with management_url(backend) as url:
        asyncio.run(check(url))
    print(
        f"PASS {backend}: upgrade, reentry, legacy, approval and issue races, revoke, cleanup"
    )
    return 0
