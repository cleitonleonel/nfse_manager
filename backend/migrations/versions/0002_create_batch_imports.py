"""Migração 0002_create_batch_imports gerada automaticamente em 2026-11-17 13:42:27 UTC."""

from sqlalchemy import inspect, text

version = "0002"
name = "create_batch_imports"

operations = [{'op': 'create_table', 'table': 'batch_imports', 'columns': {'id': 'VARCHAR', 'client_id': 'INTEGER', 'filename': 'VARCHAR', 'file_hash': 'VARCHAR', 'ambiente': 'VARCHAR', 'status': 'VARCHAR', 'total_items': 'INTEGER', 'valid_items': 'INTEGER', 'invalid_items': 'INTEGER', 'processed_items': 'INTEGER', 'authorized_items': 'INTEGER', 'rejected_items': 'INTEGER', 'unknown_items': 'INTEGER', 'created_by': 'VARCHAR', 'created_at': 'TIMESTAMP', 'completed_at': 'TIMESTAMP'}}, {'op': 'create_table', 'table': 'batch_import_items', 'columns': {'id': 'VARCHAR', 'batch_id': 'VARCHAR', 'row_number': 'INTEGER', 'raw_data_json': 'VARCHAR', 'payload_json': 'VARCHAR', 'status': 'VARCHAR', 'validation_errors_json': 'VARCHAR', 'invoice_id': 'INTEGER', 'id_dps': 'VARCHAR', 'serie_dps': 'VARCHAR', 'numero_dps': 'INTEGER', 'chave_acesso': 'VARCHAR', 'attempts': 'INTEGER', 'last_error': 'VARCHAR', 'processed_at': 'TIMESTAMP'}}]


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
