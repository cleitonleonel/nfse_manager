"""Migração 0009_add_customer_group."""

from sqlalchemy import inspect, text

version = "0009"
name = "add_customer_group"

operations = [
    {
        "op": "add_column",
        "table": "customers",
        "column": "grupo",
        "sql_type": "VARCHAR",
    },
]


def upgrade(conn, db_engine):
    """Adiciona `customers.grupo` e índice `ix_customers_grupo` (SQLite + PostgreSQL 16)."""
    inspector = inspect(conn)
    if "customers" not in set(inspector.get_table_names()):
        return
    cols = {c["name"] for c in inspector.get_columns("customers")}
    if "grupo" not in cols:
        conn.execute(text("ALTER TABLE customers ADD COLUMN grupo VARCHAR"))
        conn.commit()
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_customers_grupo ON customers (grupo)"))
    conn.commit()


def downgrade(conn, db_engine):
    """No-op seguro em SQLite/PostgreSQL para manter compatibilidade retroativa."""
    pass
