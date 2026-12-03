"""Migração 0010_add_emission_queue."""

from sqlalchemy import inspect, text

version = "0010"
name = "add_emission_queue"

operations = [
    {
        "op": "create_table",
        "table": "emission_queue",
        "columns": {
            "id": "INTEGER",
            "client_id": "INTEGER",
            "created_by_user_id": "INTEGER",
            "channel": "VARCHAR",
            "ambiente": "VARCHAR",
            "status": "VARCHAR",
            "idempotency_key": "VARCHAR",
            "payload_json": "VARCHAR",
            "tomador_nome": "VARCHAR",
            "tomador_documento": "VARCHAR",
            "valor_servicos": "FLOAT",
            "descricao_resumo": "VARCHAR",
            "serie_dps": "VARCHAR",
            "dps_number": "INTEGER",
            "id_dps": "VARCHAR",
            "xml_dps_path": "VARCHAR",
            "portal_idr": "VARCHAR",
            "requires_reconciliation": "INTEGER",
            "attempt_count": "INTEGER",
            "max_attempts": "INTEGER",
            "next_retry_at": "TIMESTAMP",
            "last_error": "VARCHAR",
            "last_http_status": "INTEGER",
            "invoice_id": "INTEGER",
            "locked_by": "VARCHAR",
            "locked_at": "TIMESTAMP",
            "created_at": "TIMESTAMP",
            "updated_at": "TIMESTAMP",
            "sent_at": "TIMESTAMP",
        },
    },
]


def upgrade(conn, db_engine):
    """Cria a tabela emission_queue com índices compostos de forma idempotente (SQLite + PostgreSQL 16)."""
    from app.database import Base

    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    if "emission_queue" not in existing_tables and "emission_queue" in Base.metadata.tables:
        Base.metadata.tables["emission_queue"].create(bind=conn, checkfirst=True)
        conn.commit()
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_emission_queue_status_next_retry "
            "ON emission_queue (status, next_retry_at)"
        )
    )
    conn.commit()


def downgrade(conn, db_engine):
    """Reverte a tabela emission_queue."""
    try:
        conn.execute(text("DROP TABLE IF EXISTS emission_queue"))
        conn.commit()
    except Exception:
        conn.rollback()
