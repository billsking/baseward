"""Cross-engine metadata must be sufficient to plan before either business read."""

from datetime import date, datetime, timedelta

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from app.query.join import row_bytes
from app.query.join_plan import (
    ColumnMeta,
    _fetch_index_rows,
    estimate_row_bytes,
    index_supports_unique_key,
)
from tests.unit.test_join_query import FakeResult, _call, error_payload, join_env  # noqa: F401


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("int(11)", ("int", True)),
        ("int unsigned", ("int", False)),
        ("bigint(20) unsigned", ("bigint", False)),
        ("bigint(20) unsigned zerofill", ("bigint", False)),
        ("varchar(20)", None),
        ("decimal(20,0)", None),
    ],
)
def test_key_declaration_keeps_integer_width_and_signedness(declaration, expected):
    base = declaration.split("(")[0].split()[0]
    assert ColumnMeta("id", base, declaration, False).key_type == expected


@pytest.mark.parametrize(
    "rows",
    [
        [("uk", 0, 1, "id", None, "BTREE", "TRUE")],
        [("uk", 0, 1, "id", None, "BTREE", 1)],
        [("uk", 0, 1, "id", 0, "BTREE", "YES")],
        [("", 0, 1, "id", None, "BTREE", "YES")],
        [("uk", 0, 1, "id", None, "BTREE", "YES"), ("uk", 0, 2)],
    ],
)
def test_incomplete_or_ambiguous_unique_index(rows):
    assert not index_supports_unique_key(rows, "id")


@pytest.mark.parametrize("visibility", ["YES", "NO", "no", "NO ", "unknown", None])
async def test_missing_is_visible_requires_mariadb_ignored_no(visibility):
    class Connection:
        async def exec_driver_sql(self, statement, parameters):
            assert parameters == ("crm", "members")
            if "is_visible" in statement:
                raise Exception(1054, "Unknown column 'is_visible'")
            assert "ignored FROM" in statement
            return FakeResult([("uk", 0, 1, "id", None, "BTREE", visibility)])

    rows = await _fetch_index_rows(Connection(), "crm", "members")
    assert index_supports_unique_key(rows, "id") is (visibility == "NO")


@pytest.mark.parametrize("data_type", ["char", "varchar", "enum", "set"])
def test_text_projection_accounts_for_utf8mb4_connection(data_type):
    # The source may report a single storage byte per character.
    column = ColumnMeta(
        "label", data_type, data_type, True, char_max_length=20, char_octet_length=20
    )
    assert estimate_row_bytes([column]) == (64 + 16 + 4 * 20, False)


def test_binary_and_decimal_widths_match_received_values():
    raw = ColumnMeta(
        "raw",
        "varbinary",
        "varbinary(20000)",
        True,
        char_max_length=20000,
        char_octet_length=20000,
    )
    amount = ColumnMeta(
        "amount", "decimal", "decimal(5,5)", False, numeric_precision=5, numeric_scale=5
    )
    # Binary values do not undergo UTF-8 conversion.
    assert estimate_row_bytes([raw, amount]) == (
        64 + 2 * 16 + 20000 + len("-0.12345"),
        False,
    )


@pytest.mark.parametrize(
    ("data_type", "length", "octets"),
    [
        ("unknown_type", 20, 80),
        ("varchar", None, 80),
        ("varchar", 20, None),
        ("varchar", -1, 80),
        ("varchar", 20, -1),
        ("varchar", 20, 19),
        ("varbinary", None, None),
        ("decimal", None, None),
        ("varchar", 32000, 32000),
    ],
)
async def test_unverified_or_oversized_projection_stops_both_reads(
    join_env,  # noqa: F811 - shared fixture
    data_type,
    length,
    octets,
):
    tier = join_env["right_engine"].tables[("crm", "members")]["columns"][1]
    tier.update(
        data_type=data_type,
        column_type=data_type,
        char_max_length=length,
        char_octet_length=octets,
    )
    with pytest.raises(ToolError) as exc:
        await _call(join_env)
    error = error_payload(exc.value)["error"]
    assert error["code"] == "JOIN_LIMIT_EXCEEDED"
    assert (
        not join_env["left_engine"].left_calls
        and not join_env["right_engine"].right_calls
    )
    legs = await join_env["services"].audit.join_legs(error["request_id"])
    assert [leg.attempted_batch_count for leg in legs] == [0, 0]


@pytest.mark.parametrize("errno, missing", [(1054, "other_column"), (1142, "is_visible")])
async def test_unrelated_metadata_errors_do_not_fall_back(errno, missing):
    class Connection:
        async def exec_driver_sql(self, statement, parameters):
            assert "is_visible" in statement
            raise RuntimeError(errno, missing)

    with pytest.raises(RuntimeError):
        await _fetch_index_rows(Connection(), "crm", "members")


async def test_no_visibility_columns_rejects_index():
    class Connection:
        async def exec_driver_sql(self, statement, parameters):
            column = "is_visible" if "is_visible" in statement else "ignored"
            raise RuntimeError(f"Unknown column '{column}'")

    assert await _fetch_index_rows(Connection(), "crm", "members") == ()


@pytest.mark.parametrize(("kind", "value"), [
    ("int", 1), ("float", 2.0), ("date", date(2027, 1, 1)),
    ("timestamp", datetime(2027, 1, 1, microsecond=1)),
    ("time", timedelta(hours=-838, microseconds=-1)),
])
def test_preflight_covers_fixed_value_charges(kind, value):
    binary = ColumnMeta("raw", "varbinary", "varbinary(65434)", True,
                        char_max_length=65434, char_octet_length=65434)
    size, unbounded = estimate_row_bytes([binary, ColumnMeta("v", kind, kind, False)])
    assert not unbounded and size >= row_bytes([bytes(65434), value]) > 65536
