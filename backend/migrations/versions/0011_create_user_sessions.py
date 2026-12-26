"""Migração 0011_create_user_sessions gerada automaticamente em 2026-12-26 04:19:29 UTC."""

from sqlalchemy import inspect, text

version = "0011"
name = "create_user_sessions"

operations = [{'op': 'create_table', 'table': 'user_sessions', 'columns': {'id': 'INTEGER', 'user_id': 'INTEGER', 'jti': 'VARCHAR', 'ip_address': 'VARCHAR', 'user_agent': 'VARCHAR', 'device_label': 'VARCHAR', 'is_revoked': 'INTEGER', 'created_at': 'TIMESTAMP', 'last_seen_at': 'TIMESTAMP', 'revoked_at': 'TIMESTAMP'}}, {'op': 'create_table', 'table': 'receivable_titles', 'columns': {'id': 'INTEGER', 'client_id': 'INTEGER', 'invoice_id': 'INTEGER', 'customer_id': 'INTEGER', 'descricao': 'VARCHAR', 'tomador_nome': 'VARCHAR', 'tomador_documento': 'VARCHAR', 'meio_pagamento': 'VARCHAR', 'data_emissao': 'VARCHAR', 'data_vencimento': 'VARCHAR', 'data_liquidacao': 'VARCHAR', 'parcela_numero': 'INTEGER', 'parcela_total': 'INTEGER', 'valor_bruto': 'DOUBLE PRECISION', 'valor_retencoes': 'DOUBLE PRECISION', 'valor_split_ibscbs': 'DOUBLE PRECISION', 'valor_recebido': 'DOUBLE PRECISION', 'valor_em_aberto': 'DOUBLE PRECISION', 'status': 'VARCHAR', 'conciliado_extrato': 'INTEGER', 'referencia_extrato': 'VARCHAR', 'observacoes': 'VARCHAR', 'created_at': 'TIMESTAMP', 'updated_at': 'TIMESTAMP'}}, {'op': 'create_table', 'table': 'customer_advances', 'columns': {'id': 'INTEGER', 'client_id': 'INTEGER', 'tomador_nome': 'VARCHAR', 'tomador_documento': 'VARCHAR', 'origem_title_id': 'INTEGER', 'valor_original': 'DOUBLE PRECISION', 'valor_disponivel': 'DOUBLE PRECISION', 'status': 'VARCHAR', 'observacoes': 'VARCHAR', 'created_at': 'TIMESTAMP'}}, {'op': 'create_table', 'table': 'treasury_events', 'columns': {'id': 'INTEGER', 'title_id': 'INTEGER', 'tipo': 'VARCHAR', 'valor': 'DOUBLE PRECISION', 'meio_pagamento': 'VARCHAR', 'ator_username': 'VARCHAR', 'detalhes': 'VARCHAR', 'created_at': 'TIMESTAMP'}}]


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
