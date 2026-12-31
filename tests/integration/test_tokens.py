"""Token lifecycle."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import ApiToken, AuditLog, TokenScopeHistory
from app.errors import NotFound, ValidationError
from app.security.crypto import hash_token, token_prefix
from app.tokens.scope import TokenScope

pytestmark = pytest.mark.integration


async def test_create_authenticate_disable_delete(env):
    with pytest.raises(ValidationError):
        await env.services.tokens.create("tester")

    plaintext, record = await env.services.tokens.create("alice")
    assert plaintext.startswith("gw_")
    assert record.token_prefix == token_prefix(plaintext) == plaintext[:10]
    assert record.token_hash == hash_token(plaintext)
    assert await env.services.tokens.enabled_count() == 2

    principal = await env.services.tokens.authenticate(plaintext)
    assert principal is not None
    assert principal.user_name == "alice"
    assert principal.token_id == record.id
    assert principal.token_prefix == record.token_prefix

    assert await env.services.tokens.authenticate("gw_short") is None
    assert await env.services.tokens.authenticate("not-a-token-but-long-enough") is None
    assert await env.services.tokens.authenticate("gw_" + "x" * 40) is None

    await env.services.tokens.disable(record.id)
    assert await env.services.tokens.authenticate(plaintext) is None
    assert await env.services.tokens.enabled_count() == 1
    async with env.services.session_factory() as session:
        row = await session.scalar(select(ApiToken).where(ApiToken.id == record.id))
    assert row is not None
    assert row.enabled == 0
    assert row.disabled_at is not None

    # After disabling, a new token can be created for the same user.
    new_plaintext, new_record = await env.services.tokens.create("alice")
    assert new_record.id != record.id
    assert await env.services.tokens.authenticate(new_plaintext) is not None

    await env.services.tokens.delete(record.id)
    with pytest.raises(NotFound):
        await env.services.tokens.delete(record.id)


async def test_grant_history_large_snapshots_and_retention(env):
    tokens = env.services.tokens
    ds = await env.services.datasources.get_by_name(env.ds_name)
    table = [ds.id, "warehouse", "ledger"]

    def draft(last):
        return TokenScope.from_dict({
            "datasources": [ds.id], "tables": [table],
            "columns": [[*table, f"column_{n:04}"] for n in range(last)],
            "unrestricted_tables": [], "unrestricted_databases": [],
        })

    before, after = draft(2500), draft(2501)
    assert len(before.to_json()) > 65535
    secret, token = await tokens.create("large-history", before, admin_username="issuer")
    await tokens.update_scope(token.id, after, admin_username="ops", reason="新增一列")
    rows, total, page, first = await tokens.history_page(token.id, 1, 1)
    assert (page, total, first.user_name) == (1, 2, "issuer")
    assert rows[0].added_count == 1 and rows[0].removed_count == 0 and rows[0].expanded
    audit = await env.services.audit.get(rows[0].request_id)
    assert audit.user_name == "ops" and audit.token_id == token.id
    change = await env.services.audit.scope_change(audit.request_id)
    assert change.reason == "新增一列"
    assert change.before_json == before.to_json() and change.after_json == after.to_json()
    assert secret not in str(vars(audit)) + str(vars(change))
    await tokens.delete(token.id)
    assert (await env.services.audit.scope_change(audit.request_id)).token_id is None
    async with env.services.session_factory() as db:
        await db.delete(await db.get(AuditLog, audit.id))
        await db.commit()
    async with env.services.session_factory() as db:
        assert await db.get(TokenScopeHistory, audit.id) is None


async def test_user_name_validation(env):
    with pytest.raises(ValidationError):
        await env.services.tokens.create("")
    with pytest.raises(ValidationError):
        await env.services.tokens.create("u" * 65)
