"""Проверки совместимости с PostgreSQL и готовности к облачному запуску."""
from sqlalchemy.dialects import postgresql, sqlite

from app.db_init import _adapt_statement
from app.models import Transaction
from app.services import month_key
from config import normalize_database_url


def test_normalize_database_url_for_render():
    assert (
        normalize_database_url("postgres://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://u:p@host/db")
        == "postgresql+psycopg://u:p@host/db"
    )
    # Уже готовые URL и SQLite не меняются.
    ready = "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url(ready) == ready
    sqlite_url = "sqlite:///C:/data/finance.db"
    assert normalize_database_url(sqlite_url) == sqlite_url
    assert normalize_database_url("") == ""


def test_migration_sql_is_adapted_for_postgres():
    boolean = "ALTER TABLE users ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0"
    assert _adapt_statement(boolean, "postgresql").endswith("DEFAULT FALSE")
    assert _adapt_statement(boolean, "sqlite") == boolean

    quoted = "ALTER TABLE users ADD COLUMN is_helper BOOLEAN NOT NULL DEFAULT '1'"
    assert _adapt_statement(quoted, "postgresql").endswith("DEFAULT TRUE")

    created = "CREATE TABLE t (created_at DATETIME NOT NULL)"
    assert "TIMESTAMP" in _adapt_statement(created, "postgresql")
    assert _adapt_statement(created, "sqlite") == created

    # Обычные целочисленные значения по умолчанию не трогаем.
    integer = "ALTER TABLE accounts ADD COLUMN balance BIGINT NOT NULL DEFAULT 0"
    assert _adapt_statement(integer, "postgresql") == integer


def test_month_key_uses_dialect_specific_function():
    pg_sql = str(month_key(Transaction.date, "postgresql").compile(
        dialect=postgresql.dialect()
    ))
    sqlite_sql = str(month_key(Transaction.date, "sqlite").compile(
        dialect=sqlite.dialect()
    ))
    assert "to_char" in pg_sql
    assert "strftime" in sqlite_sql


def test_healthcheck_returns_ok(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
