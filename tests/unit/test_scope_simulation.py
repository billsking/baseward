"""Draft scope checks use policy and masking without an execution-capable engine."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.masking.rules import ManualRule
from app.query.simulation import simulate
from app.tokens.scope import UNRESTRICTED, TokenScope


@pytest.fixture
def context():
    source = SimpleNamespace(id=7, name="warehouse", default_database="sales", enabled=True, is_read_only=True)
    rules = [
        ManualRule(1, 7, "sales", "users", "phone", "off"),
        ManualRule(2, 7, "sales", "users", "note", "hash"),
    ]
    services = SimpleNamespace(
        pool=SimpleNamespace(get=AsyncMock(return_value=object())),
        masking=SimpleNamespace(list_rules=AsyncMock(return_value=rules)),
    )
    return services, source


async def test_simulation_respects_manual_overrides_and_positions(context):
    result = await simulate(*context, UNRESTRICTED, "", "SELECT phone, note AS label, password FROM users")
    assert result["allowed"] and result["masking_complete"]
    assert result["masked"] == [
        dict(position=2, name="label", strategy="hash"),
        dict(position=3, name="password", strategy="null"),
    ]
    union = await simulate(*context, UNRESTRICTED, "", "SELECT 1 AS x, 2 AS y UNION ALL SELECT 1, email FROM users")
    assert union["masked"] == [dict(position=2, name="y", strategy="mask")]


async def test_simulation_denial_before_upstream_access(context):
    services, source = context
    source.enabled = False
    result = await simulate(*context, UNRESTRICTED, "", "SELECT 1")
    assert result["code"] == "DATASOURCE_DISABLED"
    source.enabled = True
    for database, query, code in [
        ("bad`db", "SELECT 1", "INVALID_ARGUMENT"),
        ("other", "SELECT 1", "DATABASE_NOT_EXPOSED"),
        ("sales", "DELETE FROM users WHERE id=3", "WRITE_ON_READONLY"),
    ]:
        result = await simulate(*context, UNRESTRICTED, database, query)
        assert not result["allowed"] and result["code"] == code
    services.pool.get.assert_not_awaited()


async def test_simulation_fails_closed_when_metadata_unavailable(context):
    scope = TokenScope.from_dict(dict(datasources=[7], tables=[[7, "sales", "users"]],
                                      columns=[[7, "sales", "users", "id"]]))
    result = await simulate(*context, scope, "sales", "SELECT * FROM users")
    assert not result["allowed"] and result["code"] == "FIELD_SCOPE_CHECK_FAILED"
