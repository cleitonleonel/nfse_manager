"""Migração 0008_add_user_token_version."""

from sqlalchemy import inspect, text

version = "0008"
name = "add_user_token_version"

operations = [
    {
        "op": "add_column",
        "table": "users",
        "column": "token_version",
        "sql_type": "INTEGER",
    },
]


def upgrade(conn, db_engine):
    """Adiciona `users.token_version` para revogação imediata de sessões JWT (SQLite + PostgreSQL 16)."""
    inspector = inspect(conn)
    if "users" not in set(inspector.get_table_names()):
        return
    cols = {c["name"] for c in inspector.get_columns("users")}
    if "token_version" not in cols:
        conn.execute(text("ALTER TABLE users ADD COLUMN token_version INTEGER DEFAULT 1"))
        conn.execute(text("UPDATE users SET token_version = 1 WHERE token_version IS NULL"))
        conn.commit()


def downgrade(conn, db_engine):
    """No-op seguro em SQLite/PostgreSQL para manter compatibilidade retroativa."""
    pass
