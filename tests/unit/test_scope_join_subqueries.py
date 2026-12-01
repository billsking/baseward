"""UPDATE/DELETE join predicates must pass through the same scope checks as WHERE subqueries."""

import pytest
from sqlglot import parse_one

from app.policy.scope import TABLE_DENIED, ScopeViolation, enforce
from app.tokens.scope import TableRef, build_scope


def _orders_only():
    return build_scope([1], [TableRef(1, "db", "orders")], [])


async def _enforce_table_scope(sql: str) -> None:
    stmt = parse_one(sql, read="mysql")
    # A table-level scope has no column rules, so enforce() returns before loading metadata.
    await enforce(stmt, _orders_only(), 1, "db", None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE orders o JOIN orders x ON x.id=(SELECT max(id) FROM secret) SET o.amount=1",
        "DELETE o FROM orders o JOIN orders x ON x.id=(SELECT max(id) FROM secret) WHERE o.amount=1",
        "DELETE FROM orders USING orders JOIN orders x ON x.id=(SELECT max(id) FROM secret) WHERE orders.id=1",
    ],
)
async def test_join_on_subquery_to_unauthorized_table_is_denied(sql: str) -> None:
    with pytest.raises(ScopeViolation) as excinfo:
        await _enforce_table_scope(sql)
    assert excinfo.value.code == TABLE_DENIED


async def test_join_on_subquery_to_authorized_table_is_allowed() -> None:
    await _enforce_table_scope(
        "UPDATE orders o JOIN orders x ON x.id=(SELECT max(id) FROM orders) SET o.amount=1"
    )