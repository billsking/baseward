"""Exercise the same 0.2.0 database policy upgrade on all three management stores."""

from sqlalchemy import text

from app.db.schema import ensure_schema


async def check_remark_upgrade(engine):
    await ensure_schema(engine)
    async with engine.begin() as conn:
        await conn.exec_driver_sql("ALTER TABLE datasource_database DROP COLUMN remark")
        await conn.execute(text(
            "INSERT INTO datasource (name, host, port, username, password_cipher, default_database, "
            "is_read_only, enabled, created_at, updated_at) VALUES "
            "('remark_upgrade', 'localhost', 3306, 'u', 'cipher', 'sales', 0, 1, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ))
        ds_id = await conn.scalar(text("SELECT id FROM datasource WHERE name='remark_upgrade'"))
        await conn.execute(text(
            "INSERT INTO datasource_database (datasource_id, name, is_read_only, created_at, updated_at) "
            "VALUES (:ds, :name, :ro, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ), [{"ds": ds_id, "name": "sales", "ro": 0}, {"ds": ds_id, "name": "warehouse", "ro": 1}])

    query = text(
        "SELECT name, is_read_only, remark FROM datasource_database WHERE datasource_id=:ds ORDER BY name"
    )
    await ensure_schema(engine)
    async with engine.begin() as conn:
        assert (await conn.execute(query, {"ds": ds_id})).all() == [
            ("sales", 0, None), ("warehouse", 1, None)
        ]
        await conn.execute(
            text("UPDATE datasource_database SET remark=:note WHERE datasource_id=:ds AND name='sales'"),
            {"note": "销售月报", "ds": ds_id},
        )
    await ensure_schema(engine)
    async with engine.connect() as conn:
        assert (await conn.execute(query, {"ds": ds_id})).all() == [
            ("sales", 0, "销售月报"), ("warehouse", 1, None)
        ]
