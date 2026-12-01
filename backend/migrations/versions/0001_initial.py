"""Migração 0001_initial gerada automaticamente em 2026-11-16 15:17:18 UTC."""

from sqlalchemy import inspect, text

version = "0001"
name = "initial"

operations = [
    {
        "op": "create_table",
        "table": "users",
        "columns": {
            "id": "INTEGER",
            "username": "VARCHAR",
            "email": "VARCHAR",
            "full_name": "VARCHAR",
            "password_hash": "VARCHAR",
            "role": "VARCHAR",
            "is_active": "INTEGER",
            "created_at": "TIMESTAMP",
        },
    },
    {
        "op": "create_table",
        "table": "clients",
        "columns": {
            "id": "INTEGER",
            "cnpj": "VARCHAR",
            "razao_social": "VARCHAR",
            "username": "VARCHAR",
            "password": "VARCHAR",
            "cert_path": "VARCHAR",
            "cert_password": "VARCHAR",
            "description": "VARCHAR",
            "save_path": "VARCHAR",
            "path_structure": "VARCHAR",
            "inscricao_municipal": "VARCHAR",
            "codigo_municipio": "VARCHAR",
            "uf": "VARCHAR",
            "cep": "VARCHAR",
            "logradouro": "VARCHAR",
            "numero": "VARCHAR",
            "complemento": "VARCHAR",
            "bairro": "VARCHAR",
            "telefone": "VARCHAR",
            "email": "VARCHAR",
            "regime_tributario": "VARCHAR",
            "regime_apuracao_sn": "VARCHAR",
            "regime_especial": "VARCHAR",
            "serie_dps_padrao": "VARCHAR",
            "ultimo_numero_dps": "INTEGER",
            "ambiente_padrao": "VARCHAR",
            "ultimo_nsu_adn": "INTEGER",
            "smtp_host": "VARCHAR",
            "smtp_port": "INTEGER",
            "smtp_user": "VARCHAR",
            "smtp_password": "VARCHAR",
            "smtp_from": "VARCHAR",
            "smtp_tls": "INTEGER",
            "enviar_email_automatico": "INTEGER",
            "cert_valid_until": "TIMESTAMP",
            "cert_subject": "VARCHAR",
        },
    },
    {
        "op": "create_table",
        "table": "customers",
        "columns": {
            "id": "INTEGER",
            "client_id": "INTEGER",
            "documento": "VARCHAR",
            "razao_social": "VARCHAR",
            "inscricao_municipal": "VARCHAR",
            "email": "VARCHAR",
            "telefone": "VARCHAR",
            "cep": "VARCHAR",
            "logradouro": "VARCHAR",
            "numero": "VARCHAR",
            "complemento": "VARCHAR",
            "bairro": "VARCHAR",
            "codigo_municipio": "VARCHAR",
            "uf": "VARCHAR",
        },
    },
    {
        "op": "create_table",
        "table": "service_items",
        "columns": {
            "id": "INTEGER",
            "client_id": "INTEGER",
            "codigo_interno": "VARCHAR",
            "titulo": "VARCHAR",
            "descricao": "VARCHAR",
            "valor_unitario": "DOUBLE PRECISION",
            "c_trib_nac": "VARCHAR",
            "c_nbs": "VARCHAR",
            "c_class_trib": "VARCHAR",
            "cst_ibscbs": "VARCHAR",
            "c_ind_op": "VARCHAR",
            "aliquota_iss": "DOUBLE PRECISION",
            "iss_retido": "INTEGER",
            "reter_federais": "INTEGER",
        },
    },
    {
        "op": "create_table",
        "table": "invoices",
        "columns": {
            "id": "INTEGER",
            "client_id": "INTEGER",
            "data_emissao": "TIMESTAMP",
            "numero": "VARCHAR",
            "chave": "VARCHAR",
            "status": "VARCHAR",
            "tipo": "VARCHAR",
            "valor": "DOUBLE PRECISION",
            "xml_path": "VARCHAR",
            "pdf_path": "VARCHAR",
            "download_url_xml": "VARCHAR",
            "download_url_pdf": "VARCHAR",
            "id_dps": "VARCHAR",
            "serie_dps": "VARCHAR",
            "numero_dps": "INTEGER",
            "chave_substituida": "VARCHAR",
            "chave_substituta": "VARCHAR",
            "motivo_cancelamento": "VARCHAR",
            "data_cancelamento": "TIMESTAMP",
            "xml_dps_path": "VARCHAR",
            "xml_evento_path": "VARCHAR",
            "valor_iss": "DOUBLE PRECISION",
            "valor_ibs": "DOUBLE PRECISION",
            "valor_cbs": "DOUBLE PRECISION",
            "valor_liquido": "DOUBLE PRECISION",
            "c_trib_nac": "VARCHAR",
            "c_nbs": "VARCHAR",
            "c_class_trib": "VARCHAR",
            "cst_ibscbs": "VARCHAR",
            "tomador_documento": "VARCHAR",
            "tomador_nome": "VARCHAR",
            "tomador_email": "VARCHAR",
            "tentativas_envio": "INTEGER",
            "ultimo_erro_envio": "VARCHAR",
            "payload_dps_json": "VARCHAR",
        },
    },
]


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
