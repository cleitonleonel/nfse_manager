"""Migração 0006_add_email_templates_and_recurring_batches."""

from sqlalchemy import inspect, text

version = "0006"
name = "add_email_templates_and_recurring_batches"

operations = [
    {
        "op": "add_column",
        "table": "clients",
        "column": "email_assunto_template",
        "sql_type": "VARCHAR",
    },
    {
        "op": "add_column",
        "table": "clients",
        "column": "email_corpo_template",
        "sql_type": "VARCHAR",
    },
    {
        "op": "create_table",
        "table": "recurring_batch_templates",
        "columns": {
            "id": "INTEGER",
            "client_id": "INTEGER",
            "nome": "VARCHAR",
            "descricao": "VARCHAR",
            "service_item_id": "INTEGER",
            "ambiente": "VARCHAR",
            "transmitir_padrao": "INTEGER",
            "enviar_email_padrao": "INTEGER",
            "created_by": "VARCHAR",
            "created_at": "TIMESTAMP",
            "updated_at": "TIMESTAMP",
            "last_emitted_at": "TIMESTAMP",
        },
    },
    {
        "op": "create_table",
        "table": "recurring_batch_template_items",
        "columns": {
            "id": "INTEGER",
            "template_id": "INTEGER",
            "customer_id": "INTEGER",
            "service_item_id": "INTEGER",
            "valor_customizado": "DOUBLE PRECISION",
            "descricao_customizada": "VARCHAR",
            "ordem": "INTEGER",
        },
    },
]


def upgrade(conn, db_engine):
    """Aplica colunas de template de e-mail em clients e tabelas de lotes recorrentes (SQLite + PG 16)."""
    from app.database import Base
    from app.models import PG_FK_PARITY_SPECS, ensure_additive_indexes, ensure_pg_fk_ondelete

    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())

    for op in operations:
        if op["op"] == "create_table":
            tname = op["table"]
            if tname not in existing_tables and tname in Base.metadata.tables:
                Base.metadata.tables[tname].create(bind=conn, checkfirst=True)
                conn.commit()
                existing_tables.add(tname)
        elif op["op"] == "add_column":
            tname = op["table"]
            col = op["column"]
            sql_type = op.get("sql_type", "VARCHAR")
            if tname in existing_tables:
                existing_cols = {c["name"] for c in inspect(conn).get_columns(tname)}
                if col not in existing_cols:
                    conn.execute(text(f"ALTER TABLE {tname} ADD COLUMN {col} {sql_type}"))
                    conn.commit()

    ensure_additive_indexes(conn)

    if db_engine.dialect.name == "postgresql":
        for spec in PG_FK_PARITY_SPECS:
            ensure_pg_fk_ondelete(conn, *spec)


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
                conn.rollback()
        elif op["op"] == "create_table":
            tname = op["table"]
            try:
                conn.execute(text(f"DROP TABLE IF EXISTS {tname}"))
                conn.commit()
            except Exception:
                conn.rollback()
