"""Cross-backend checks for populated join audit tables from before migration 024."""

from sqlalchemy import text

from app.audit.service import AuditService
from app.db.schema import create_session_factory, ensure_schema


async def check_join_upgrade(engine):
    audit = AuditService(create_session_factory(engine))
    for request_id in ("legacy", "recent"):
        await audit.start_join(
            request_id, "mcp_tool", None, "join_query", None, "127.0.0.1",
            join_type="left", legs={"right": {"datasource_name": "members"}},
        )
    await audit.mark_join_success(
        "legacy", 25, 500, {
            "left": {"batch_count": 1, "row_count": 5, "duration_ms": 4, "sql_template": "SELECT id FROM orders"},
            "right": {
                "batch_count": 3, "row_count": 5, "duration_ms": 15,
                "batch_key_counts": [2, 2, 1], "sql_template": "SELECT id FROM members WHERE id IN (?)",
            },
        }
    )
    async with engine.begin() as conn:
        await conn.exec_driver_sql("ALTER TABLE audit_join_leg DROP COLUMN attempted_batch_count")

    await ensure_schema(engine)
    await audit.mark_join_failure(
        "recent", "error", "DB_ERROR", "failed", 30, best_effort=False,
        legs={"right": {"batch_count": 1, "attempted_batch_count": 2}},
    )
    await ensure_schema(engine)
    legs = await audit.join_legs("legacy")
    assert [(leg.side, leg.batch_count, leg.attempted_batch_count) for leg in legs] == [
        ("left", 1, 1), ("right", 3, 3)
    ]
    left_legacy, right_legacy = legs
    assert left_legacy.sql_template == "SELECT id FROM orders"
    assert (left_legacy.row_count, left_legacy.duration_ms) == (5, 4)
    assert right_legacy.datasource_name == "members" and right_legacy.status == "success"
    assert right_legacy.sql_template == "SELECT id FROM members WHERE id IN (?)"
    assert (right_legacy.row_count, right_legacy.duration_ms, right_legacy.batch_key_counts) == (5, 15, "[2,2,1]")
    async with engine.begin() as conn:
        assert await conn.scalar(
            text("SELECT attempted_batch_count FROM audit_join_leg WHERE audit_id = :id AND side = 'right'"),
            {"id": legs[0].audit_id},
        ) == 0
        await conn.execute(text("DELETE FROM audit_log WHERE request_id = 'legacy'"))
        # Check the child table directly. An inner join would hide any orphans.
        assert await conn.scalar(
            text("SELECT COUNT(*) FROM audit_join_leg WHERE audit_id = :id"),
            {"id": legs[0].audit_id},
        ) == 0
    left, right = await audit.join_legs("recent")
    assert left.attempted_batch_count == 0
    assert (right.batch_count, right.attempted_batch_count) == (1, 2)
    async with engine.begin() as conn:
        assert await conn.scalar(
            text("SELECT COUNT(*) FROM audit_join_leg WHERE audit_id = :id"),
            {"id": left.audit_id},
        ) == 2
