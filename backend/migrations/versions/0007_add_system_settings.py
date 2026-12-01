"""Migração 0007_add_system_settings."""

from sqlalchemy import inspect, text

version = "0007"
name = "add_system_settings"

operations = [
    {
        "op": "create_table",
        "table": "system_settings",
        "columns": {
            "key": "VARCHAR",
            "value": "VARCHAR",
            "secret_value": "VARCHAR",
            "updated_by": "VARCHAR",
            "updated_at": "TIMESTAMP",
        },
    },
]


def upgrade(conn, db_engine):
    """Cria a tabela system_settings de forma idempotente (SQLite + PostgreSQL 16)."""
    from app.database import Base

    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    if "system_settings" not in existing_tables and "system_settings" in Base.metadata.tables:
        Base.metadata.tables["system_settings"].create(bind=conn, checkfirst=True)
        conn.commit()


def downgrade(conn, db_engine):
    """Reverte a tabela system_settings."""
    try:
        conn.execute(text("DROP TABLE IF EXISTS system_settings"))
        conn.commit()
    except Exception:
        conn.rollback()
