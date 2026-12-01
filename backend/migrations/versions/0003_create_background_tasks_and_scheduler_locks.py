"""Migração 0003_create_background_tasks_and_scheduler_locks gerada automaticamente em 2026-11-18 12:24:16 UTC."""

from sqlalchemy import inspect, text

version = "0003"
name = "create_background_tasks_and_scheduler_locks"

operations = [{'op': 'create_table', 'table': 'background_tasks', 'columns': {'id': 'VARCHAR', 'kind': 'VARCHAR', 'status': 'VARCHAR', 'message': 'VARCHAR', 'progress': 'INTEGER', 'result_json': 'VARCHAR', 'created_by': 'VARCHAR', 'created_at': 'TIMESTAMP', 'updated_at': 'TIMESTAMP'}}, {'op': 'create_table', 'table': 'scheduler_locks', 'columns': {'lock_name': 'VARCHAR', 'owner_id': 'VARCHAR', 'locked_until': 'TIMESTAMP', 'updated_at': 'TIMESTAMP'}}]


def upgrade(conn, db_engine):
    """Aplica as operações desta migração no banco de dados."""
    from app.database import Base

    inspector = inspect(db_engine)
    existing_tables = set(inspector.get_table_names())

    for op in operations:
        if op["op"] == "create_table":
            tname = op["table"]
            if tname not in existing_tables and tname in Base.metadata.tables:
                Base.metadata.tables[tname].create(bind=db_engine, checkfirst=True)
                existing_tables.add(tname)
        elif op["op"] == "add_column":
            tname = op["table"]
            col = op["column"]
            sql_type = op.get("sql_type", "VARCHAR")
            if tname in existing_tables:
                existing_cols = {c["name"] for c in inspector.get_columns(tname)}
                if col not in existing_cols:
                    conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {col} {sql_type}"))
                    conn.commit()


def downgrade(conn, db_engine):
    """Reverte as operações desta migração quando suportado pelo banco."""
    for op in reversed(operations):
        if op["op"] == "add_column":
            tname = op["table"]
            col = op["column"]
            try:
                conn.execute(text(f"ALTER TABLE {tname} DROP COLUMN {col}"))
                conn.commit()
            except Exception:
                pass
