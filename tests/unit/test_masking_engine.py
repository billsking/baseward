"""AST result mapping and masking execution unit tests."""

from datetime import date

import pytest
from sqlglot import parse_one

from app.masking.engine import MaskingPlanUnresolved, apply, build_plan
from app.masking.rules import ManualRule
from app.security.crypto import mask_hmac

KEY = b"k" * 32
DS_ID = 1


def rule(table: str, column: str, strategy: str, pattern: str | None = None, database: str = "db") -> ManualRule:
    return ManualRule(
        id=None,
        datasource_id=DS_ID,
        database=database,
        table=table,
        column=column,
        strategy=strategy,
        pattern=pattern,
    )


def plan_for(sql: str, rules: list[ManualRule] | None = None, default_database: str = "db"):
    return build_plan(parse_one(sql, read="mysql"), DS_ID, default_database, rules or [])


def test_simple_column_phone() -> None:
    plan = plan_for("SELECT phone FROM users")
    rows, masked = apply(plan, ["phone"], [("13812341234",), (None,)], KEY)
    assert rows == [["138****1234"], [None]]
    assert masked == ["phone"]


def test_alias_and_qualified_column() -> None:
    plan = plan_for("SELECT u.phone AS p FROM users u")
    rows, masked = apply(plan, ["p"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["p"]


def test_wildcard_uses_result_column_names() -> None:
    plan = plan_for("SELECT * FROM users")
    rows, masked = apply(
        plan,
        ["id", "phone", "email"],
        [(1, "13812341234", "alice@example.com")],
        KEY,
    )
    assert rows == [[1, "138****1234", "a***@example.com"]]
    assert masked == ["phone", "email"]


def test_qualified_star() -> None:
    plan = plan_for("SELECT users.* FROM users")
    rows, masked = apply(plan, ["phone"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["phone"]


def test_join_same_column_uses_each_table_rule() -> None:
    rules = [rule("users", "phone", "off"), rule("orders", "phone", "mask", "phone")]
    plan = plan_for(
        "SELECT u.phone, o.phone FROM users u JOIN orders o ON o.user_id = u.id",
        rules,
    )
    rows, masked = apply(plan, ["phone", "phone"], [("13812341234", "13900001111")], KEY)
    assert rows == [["13812341234", "139****1111"]]
    assert masked == ["phone"]


def test_count_is_not_masked_but_max_and_expressions_are() -> None:
    count_plan = plan_for("SELECT COUNT(phone) FROM users")
    rows, masked = apply(count_plan, ["count"], [(10,)], KEY)
    assert rows == [[10]]
    assert masked == []

    max_plan = plan_for("SELECT MAX(phone) FROM users")
    rows, masked = apply(max_plan, ["max"], [("13900001111",)], KEY)
    assert rows == [["139****1111"]]
    assert masked == ["max"]

    concat_plan = plan_for("SELECT CONCAT(phone, 'x') FROM users")
    rows, masked = apply(concat_plan, ["concat"], [("13900001111x",)], KEY)
    assert rows == [["139*****111x"]]
    assert masked == ["concat"]

    bool_plan = plan_for("SELECT phone = '13900001111' FROM users")
    rows, masked = apply(bool_plan, ["expr"], [(1,)], KEY)
    assert rows == [["*"]]
    assert masked == ["expr"]


def test_manual_off_overrides_auto() -> None:
    plan = plan_for("SELECT phone FROM users", [rule("users", "phone", "off")])
    rows, masked = apply(plan, ["phone"], [("13812341234",)], KEY)
    assert rows == [["13812341234"]]
    assert masked == []


def test_manual_hash_and_null() -> None:
    hash_plan = plan_for("SELECT phone FROM users", [rule("users", "phone", "hash")])
    rows, _ = apply(hash_plan, ["phone"], [("13812341234",)], KEY)
    assert rows == [[mask_hmac("13812341234", KEY)]]

    null_plan = plan_for("SELECT phone FROM users", [rule("users", "phone", "null")])
    rows, masked = apply(null_plan, ["phone"], [("13812341234",)], KEY)
    assert rows == [[None]]
    assert masked == ["phone"]


def test_unqualified_multi_table_takes_strictest() -> None:
    rules = [
        rule("users", "phone", "mask", "phone"),
        rule("orders", "phone", "null"),
    ]
    plan = plan_for(
        "SELECT phone FROM users u JOIN orders o ON o.user_id = u.id",
        rules,
    )
    rows, masked = apply(plan, ["phone"], [("13812341234",)], KEY)
    assert rows == [[None]]
    assert masked == ["phone"]


def test_case_insensitive_rules() -> None:
    rules = [rule("USERS", "PHONE", "mask", "phone")]
    plan = plan_for("SELECT PHONE FROM USERS", rules)
    rows, masked = apply(plan, ["PHONE"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["PHONE"]


def test_no_rule_keeps_values() -> None:
    plan = plan_for("SELECT id, created_at FROM users")
    rows, masked = apply(plan, ["id", "created_at"], [(1, date(2026, 1, 2))], KEY)
    assert rows == [[1, date(2026, 1, 2)]]
    assert masked == []


def test_values_of_other_types_do_not_break_rows() -> None:
    plan = plan_for("SELECT phone FROM users")
    rows, masked = apply(plan, ["phone"], [(None,), (123,), (b"abc",)], KEY)
    assert rows[0] == [None]
    assert isinstance(rows[1][0], str)
    assert isinstance(rows[2][0], str)
    assert masked == ["phone"]


def test_union_ignores_unprojected_nested_columns() -> None:
    plan = plan_for("SELECT 1 AS n FROM (SELECT email FROM customers) d UNION ALL SELECT 2 AS n")
    assert apply(plan, ["n"], [(1,), (2,)], KEY) == ([[1], [2]], [])


def test_union_tracks_nested_output_by_position_through_cte_and_parentheses() -> None:
    plan = plan_for(
        "WITH c AS (SELECT email AS contact FROM customers) "
        "SELECT 1 AS n, 'x' AS value UNION ALL "
        "(SELECT 2, contact AS n FROM c UNION ALL SELECT 3, phone FROM users)",
        [rule("customers", "email", "null")],
    )
    rows, masked = apply(plan, ["n", "value"], [(2, "alice@example.com")], KEY)
    assert rows == [[2, None]]
    assert masked == ["value"]


def test_union_scalar_subquery_uses_cte_lineage_at_output_position() -> None:
    plan = plan_for(
        "WITH c AS (SELECT phone AS contact FROM users) "
        "SELECT 1 AS n, (SELECT contact FROM c LIMIT 1) AS value UNION ALL SELECT 2, NULL"
    )
    rows, masked = apply(plan, ["n", "value"], [(1, "13812341234")], KEY)
    assert rows == [[1, "138****1234"]]
    assert masked == ["value"]


def test_union_is_conservatively_masked() -> None:
    plan = plan_for("SELECT phone FROM users UNION SELECT email FROM admins")
    rows, masked = apply(plan, ["phone"], [("13812341234",)], KEY)
    assert masked == ["phone"]
    assert rows[0][0] != "13812341234"


def test_derived_table_alias_is_masked() -> None:
    rules = [rule("users", "phone", "mask", "phone")]
    plan = plan_for("SELECT * FROM (SELECT phone AS p FROM users) x", rules)
    rows, masked = apply(plan, ["p"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["p"]


def test_qualified_star_over_derived_table_is_masked() -> None:
    rules = [rule("users", "phone", "mask", "phone")]
    plan = plan_for("SELECT x.* FROM (SELECT phone AS p FROM users) x", rules)
    rows, masked = apply(plan, ["p"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["p"]


def test_derived_alias_selected_directly() -> None:
    rules = [rule("users", "phone", "null")]
    plan = plan_for("SELECT p FROM (SELECT phone AS p FROM users) x", rules)
    rows, masked = apply(plan, ["p"], [("13812341234",)], KEY)
    assert rows == [[None]]
    assert masked == ["p"]


def test_nested_derived_tables_and_cte() -> None:
    rules = [rule("users", "phone", "mask", "phone")]
    sql = "WITH c AS (SELECT phone AS p FROM users) SELECT * FROM (SELECT p AS q FROM c) y"
    plan = plan_for(sql, rules)
    rows, masked = apply(plan, ["q"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["q"]


def test_explicit_cte_column_list_is_masked() -> None:
    rules = [rule("users", "phone", "mask", "phone")]
    plan = plan_for("WITH c(p) AS (SELECT phone FROM users) SELECT * FROM c", rules)
    rows, masked = apply(plan, ["p"], [("13812341234",)], KEY)
    assert rows == [["138****1234"]]
    assert masked == ["p"]


def test_alias_with_outer_star_is_masked() -> None:
    rules = [rule("users", "phone", "mask", "phone")]
    plan = plan_for("SELECT phone AS p, * FROM users", rules)
    rows, masked = apply(
        plan,
        ["p", "id", "phone"],
        [("13812341234", 1, "13900001111")],
        KEY,
    )
    assert rows == [["138****1234", 1, "139****1111"]]
    assert masked == ["p", "phone"]


def test_derived_aggregate_is_not_masked() -> None:
    plan = plan_for("SELECT * FROM (SELECT COUNT(phone) AS c FROM users) x")
    rows, masked = apply(plan, ["c"], [(10,)], KEY)
    assert rows == [[10]]
    assert masked == []


def test_union_derived_uses_strictest_branch() -> None:
    rules = [rule("users", "phone", "mask", "phone"), rule("admins", "email", "null")]
    sql = "SELECT * FROM (SELECT phone AS p FROM users UNION ALL SELECT email AS p FROM admins) x"
    plan = plan_for(sql, rules)
    rows, masked = apply(plan, ["p"], [("13812341234",)], KEY)
    assert rows == [[None]]
    assert masked == ["p"]


def test_cte_physical_star_preserves_manual_rule_for_aliased_column() -> None:
    plan = plan_for(
        "WITH a AS (SELECT * FROM users) SELECT a.secret_token AS safe_name FROM a",
        [rule("users", "secret_token", "null")],
    )
    assert apply(plan, ["safe_name"], [("tok_live_secret",)], KEY) == ([[None]], ["safe_name"])


def test_cte_physical_star_union_branches_masked_by_position() -> None:
    plan = plan_for(
        "WITH a AS (SELECT * FROM users) "
        "SELECT a.secret_token AS safe_name FROM a UNION ALL SELECT a.secret_token AS safe_name FROM a",
        [rule("users", "secret_token", "null")],
    )
    assert apply(plan, ["safe_name"], [("tok_live_secret",)], KEY) == ([[None]], ["safe_name"])


def test_derived_and_chained_cte_physical_star_lineage() -> None:
    rules = [rule("users", "secret_token", "null")]
    derived = plan_for(
        "SELECT a.secret_token AS safe_name FROM (SELECT u.* FROM users u) a",
        rules,
    )
    assert apply(derived, ["safe_name"], [("tok_live_secret",)], KEY) == ([[None]], ["safe_name"])

    chained = plan_for(
        "WITH a AS (SELECT * FROM users), b AS (SELECT * FROM a) "
        "SELECT b.secret_token AS safe_name FROM b",
        rules,
    )
    assert apply(chained, ["safe_name"], [("tok_live_secret",)], KEY) == ([[None]], ["safe_name"])


def test_cte_physical_star_manual_null_not_downgraded_to_auto_mask() -> None:
    plan = plan_for(
        "WITH a AS (SELECT * FROM users) SELECT a.phone AS safe_name FROM a",
        [rule("users", "phone", "null")],
    )
    assert apply(plan, ["safe_name"], [("13812341234",)], KEY) == ([[None]], ["safe_name"])


def test_cte_physical_star_keeps_unrelated_columns_unmasked_and_outer_star_works() -> None:
    rules = [rule("users", "secret_token", "null")]
    explicit = plan_for(
        "WITH a AS (SELECT 1 AS id, * FROM users) SELECT a.secret_token AS s, a.id AS uid FROM a",
        rules,
    )
    assert apply(explicit, ["s", "uid"], [("tok_live_secret", 7)], KEY) == ([[None, 7]], ["s"])

    outer_star = plan_for("WITH a AS (SELECT * FROM users) SELECT * FROM a", rules)
    assert apply(
        outer_star,
        ["secret_token", "city_name"],
        [("tok_live_secret", "Hangzhou")],
        KEY,
    ) == ([[None, "Hangzhou"]], ["secret_token"])


def test_cte_physical_star_cross_database_and_scalar_subquery() -> None:
    plan = plan_for(
        "WITH a AS (SELECT * FROM otherdb.users) "
        "SELECT (SELECT a.secret_token FROM a LIMIT 1) AS safe_name UNION ALL SELECT 'plain'",
        [rule("users", "secret_token", "null", database="otherdb")],
    )
    assert apply(plan, ["safe_name"], [("tok_live_secret",)], KEY) == ([[None]], ["safe_name"])


def test_declared_alias_over_physical_star_still_fails_closed() -> None:
    with pytest.raises(MaskingPlanUnresolved):
        plan_for("SELECT x FROM (SELECT * FROM users) a(x, y)")
