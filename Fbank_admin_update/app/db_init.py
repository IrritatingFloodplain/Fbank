"""Инициализация и обновление схемы базы данных, CLI-команды.

Механизм для учебного проекта:
* db.create_all() создаёт недостающие таблицы и индексы при каждом запуске;
* версия схемы хранится в SQLite в PRAGMA user_version, а в PostgreSQL — в
  таблице schema_version (в облаке PRAGMA недоступна);
* чтобы изменить существующую таблицу, увеличьте SCHEMA_VERSION и добавьте в
  MIGRATIONS кортеж (версия, [SQL-команды]) — он выполнится один раз для старых баз.
  Пример: (2, ["ALTER TABLE transactions ADD COLUMN note VARCHAR(100)"]).

SQLite-специфичные типы в миграциях автоматически переводятся в синтаксис
PostgreSQL (DATETIME -> TIMESTAMP, DEFAULT 0/1 для BOOLEAN -> FALSE/TRUE).
"""
import datetime as dt
import re

import click
from flask import Flask, current_app
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .extensions import db
from .models import Category, User
from .services import build_demo_rows, create_default_categories, create_transaction
from .site_content import seed_defaults

SCHEMA_VERSION = 10
MIGRATIONS: list[tuple[int, list[str]]] = [
    (2, ["ALTER TABLE users ADD COLUMN currency VARCHAR(3) NOT NULL DEFAULT 'EUR'"]),
    (
        3,
        [
            "ALTER TABLE users ADD COLUMN theme VARCHAR(16) NOT NULL DEFAULT 'white'",
            "ALTER TABLE users ADD COLUMN theme_colors TEXT",
        ],
    ),
    (4, ["ALTER TABLE users ADD COLUMN card_settings TEXT"]),
    (
        5,
        [
            "ALTER TABLE users ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN is_blocked BOOLEAN NOT NULL DEFAULT 0",
        ],
    ),
    (
        6,
        [
            # На старых базах таблицу уже могла создать db.create_all(), поэтому IF NOT EXISTS.
            "CREATE TABLE IF NOT EXISTS accounts ("
            "id INTEGER NOT NULL PRIMARY KEY, "
            "user_id INTEGER NOT NULL, "
            "kind VARCHAR(16) NOT NULL DEFAULT 'debit', "
            "title VARCHAR(60) NOT NULL DEFAULT '', "
            "institution VARCHAR(60) NOT NULL DEFAULT '', "
            "balance_cents BIGINT NOT NULL DEFAULT 0, "
            "limit_cents BIGINT, "
            "rate FLOAT, "
            "opened_at DATE NOT NULL, "
            "is_primary BOOLEAN NOT NULL DEFAULT 0, "
            "created_at DATETIME NOT NULL, "
            "CONSTRAINT ck_account_kind CHECK (kind IN "
            "('debit', 'credit', 'savings', 'deposit', 'loan', 'mortgage', 'investment')), "
            "CONSTRAINT ck_account_balance_nonnegative CHECK (balance_cents >= 0), "
            "CONSTRAINT ck_account_limit_nonnegative CHECK (limit_cents IS NULL OR limit_cents >= 0), "
            "CONSTRAINT ck_account_rate CHECK (rate IS NULL OR (rate >= 0 AND rate <= 100)), "
            "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE)",
            "CREATE INDEX IF NOT EXISTS ix_accounts_user ON accounts (user_id)",
        ],
    ),
    (
        7,
        [
            "ALTER TABLE users ADD COLUMN is_helper BOOLEAN NOT NULL DEFAULT 0",
            "CREATE TABLE IF NOT EXISTS support_tickets ("
            "id INTEGER NOT NULL PRIMARY KEY, "
            "user_id INTEGER NOT NULL, "
            "subject VARCHAR(120) NOT NULL DEFAULT '', "
            "status VARCHAR(10) NOT NULL DEFAULT 'open', "
            "assignee_id INTEGER, "
            "seen_by_user BOOLEAN NOT NULL DEFAULT 1, "
            "created_at DATETIME NOT NULL, "
            "updated_at DATETIME NOT NULL, "
            "CONSTRAINT ck_support_ticket_status CHECK (status IN ('open', 'answered', 'closed')), "
            "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, "
            "FOREIGN KEY(assignee_id) REFERENCES users (id) ON DELETE SET NULL)",
            "CREATE INDEX IF NOT EXISTS ix_support_tickets_user ON support_tickets (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_support_tickets_status ON support_tickets (status)",
            "CREATE INDEX IF NOT EXISTS ix_support_tickets_assignee ON support_tickets (assignee_id)",
            "CREATE TABLE IF NOT EXISTS support_messages ("
            "id INTEGER NOT NULL PRIMARY KEY, "
            "ticket_id INTEGER NOT NULL, "
            "author_id INTEGER, "
            "author_name VARCHAR(32) NOT NULL DEFAULT '', "
            "is_staff BOOLEAN NOT NULL DEFAULT 0, "
            "body TEXT NOT NULL, "
            "created_at DATETIME NOT NULL, "
            "FOREIGN KEY(ticket_id) REFERENCES support_tickets (id) ON DELETE CASCADE, "
            "FOREIGN KEY(author_id) REFERENCES users (id) ON DELETE SET NULL)",
            "CREATE INDEX IF NOT EXISTS ix_support_messages_ticket ON support_messages (ticket_id, id)",
            "CREATE INDEX IF NOT EXISTS ix_support_messages_author ON support_messages (author_id)",
        ],
    ),
    (
        8,
        [
            "ALTER TABLE support_tickets ADD COLUMN priority VARCHAR(8) NOT NULL DEFAULT 'normal'",
            "ALTER TABLE support_tickets ADD COLUMN rating INTEGER",
            "ALTER TABLE support_tickets ADD COLUMN rating_comment VARCHAR(280)",
            "ALTER TABLE support_tickets ADD COLUMN rated_at DATETIME",
            "ALTER TABLE support_messages ADD COLUMN is_internal BOOLEAN NOT NULL DEFAULT 0",
        ],
    ),
    (10, [
        "DROP TABLE IF EXISTS ai_messages",
        "DROP TABLE IF EXISTS ai_conversations",
    ]),
]

DEMO_USERNAME = "demo"
DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "Demo12345"


def _is_sqlite(connection) -> bool:
    return connection.dialect.name == "sqlite"


def _table_exists(connection, table: str) -> bool:
    return inspect(connection).has_table(table)


def _column_exists(connection, table: str, column: str) -> bool:
    """Проверяет столбец через SQLAlchemy Inspector (работает и с SQLite, и с PostgreSQL)."""
    inspector = inspect(connection)
    if not inspector.has_table(table):
        return False
    return any(item["name"] == column for item in inspector.get_columns(table))


def _adapt_statement(statement: str, dialect_name: str) -> str:
    """Переводит SQLite-синтаксис миграций в синтаксис целевой СУБД."""
    if not dialect_name.startswith("postgresql"):
        return statement
    adapted = re.sub(r"\bDATETIME\b", "TIMESTAMP", statement)
    adapted = re.sub(
        r"(BOOLEAN\s+NOT\s+NULL\s+DEFAULT\s+)'?0'?",
        r"\1FALSE",
        adapted,
        flags=re.IGNORECASE,
    )
    adapted = re.sub(
        r"(BOOLEAN\s+NOT\s+NULL\s+DEFAULT\s+)'?1'?",
        r"\1TRUE",
        adapted,
        flags=re.IGNORECASE,
    )
    return adapted


def _run_statement(connection, statement: str) -> None:
    """Выполняет SQL миграции, пропуская уже добавленные столбцы.

    db.create_all() работает до миграций и на новой базе сразу создаёт таблицы
    с актуальными полями. Поэтому ALTER TABLE ADD COLUMN для такой базы нужно
    пропустить, иначе СУБД вернёт «duplicate column name».
    """
    prefix = "ALTER TABLE "
    marker = " ADD COLUMN "
    if statement.startswith(prefix) and marker in statement:
        table, _, rest = statement[len(prefix):].partition(marker)
        column = rest.split(maxsplit=1)[0]
        if _column_exists(connection, table.strip(), column):
            return
    connection.exec_driver_sql(
        _adapt_statement(statement, connection.dialect.name)
    )


def _get_schema_version(connection) -> int:
    if _is_sqlite(connection):
        return int(connection.exec_driver_sql("PRAGMA user_version").scalar() or 0)
    if not _table_exists(connection, "schema_version"):
        return 0
    value = connection.execute(text("SELECT version FROM schema_version LIMIT 1")).scalar()
    return int(value or 0)


def _set_schema_version(connection, version: int) -> None:
    if _is_sqlite(connection):
        connection.exec_driver_sql(f"PRAGMA user_version = {int(version)}")
        return
    connection.execute(text("DELETE FROM schema_version"))
    connection.execute(
        text("INSERT INTO schema_version (version) VALUES (:version)"),
        {"version": int(version)},
    )


def init_db() -> None:
    """Создаёт таблицы и применяет миграции схемы."""
    db.create_all()
    with db.engine.begin() as connection:
        if not _is_sqlite(connection):
            connection.execute(
                text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            )
        current = _get_schema_version(connection)
        if current == 0 and _is_sqlite(connection):
            # Новая база SQLite: create_all уже создал актуальную схему.
            current = SCHEMA_VERSION
        else:
            # Миграции идемпотентны: уже существующие столбцы пропускаются.
            for version, statements in sorted(MIGRATIONS):
                if version > current:
                    for statement in statements:
                        _run_statement(connection, statement)
                    current = version
        _set_schema_version(connection, current)
    seed_defaults()
    ensure_admin()
    db.session.commit()


def ensure_admin() -> bool:
    """Создаёт администратора из ADMIN_USERNAME / ADMIN_PASSWORD / ADMIN_EMAIL.

    Нужна там, где база может оказаться пустой (бесплатный тариф Render: база истекает,
    SQLite на эфемерном диске стирается): после очередного запуска вход снова работает
    без ручной регистрации. Правила:

    * если пользователь с таким именем уже есть, ничего не меняется (пароль, права и
      данные сохраняются), а при отсутствии у него прав в журнал пишется подсказка;
    * неверные настройки не останавливают запуск, а только пишутся в журнал;
    * пароль нигде не выводится.

    Возвращает True, если администратор был создан.
    """
    username = (current_app.config.get("ADMIN_USERNAME") or "").strip()
    password = current_app.config.get("ADMIN_PASSWORD") or ""
    if not username or not password:
        return False
    log = current_app.logger
    if not 3 <= len(username) <= 32:
        log.warning("ADMIN_USERNAME должен быть от 3 до 32 символов: администратор не создан.")
        return False
    if not 8 <= len(password) <= 128:
        log.warning("ADMIN_PASSWORD должен быть от 8 до 128 символов: администратор не создан.")
        return False

    existing = db.session.scalar(select(User).where(func.lower(User.username) == username.lower()))
    if existing is not None:
        if not existing.is_admin:
            log.warning(
                "Пользователь %s уже существует, но не администратор. Выдайте права: "
                "flask --app run make-admin %s", existing.username, existing.username,
            )
        return False

    email = (current_app.config.get("ADMIN_EMAIL") or "").strip().lower() or f"{username.lower()}@admin.local"
    try:
        with db.session.begin_nested():
            user = User(username=username, email=email, currency="EUR", is_admin=True)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
            create_default_categories(user.id)
    except IntegrityError:
        # Параллельный процесс успел создать пользователя раньше или e-mail уже занят.
        log.warning("Администратор не создан: имя или e-mail уже заняты.")
        return False
    log.info("Создан администратор %s.", username)
    return True


def register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db_command():
        """Создать таблицы базы данных (если их ещё нет)."""
        init_db()
        click.echo("База данных готова.")

    @app.cli.command("make-admin")
    @click.argument("username")
    def make_admin_command(username):
        """Выдать пользователю права администратора: flask make-admin ИМЯ."""
        user = db.session.scalar(
            select(User).where(func.lower(User.username) == username.strip().lower())
        )
        if user is None:
            raise click.ClickException(f"Пользователь «{username}» не найден.")
        user.is_admin = True
        db.session.commit()
        click.echo(f"Пользователь {user.username} теперь администратор.")

    @app.cli.command("make-helper")
    @click.argument("username")
    def make_helper_command(username):
        """Выдать пользователю права помощника горячей линии: flask make-helper ИМЯ."""
        user = db.session.scalar(
            select(User).where(func.lower(User.username) == username.strip().lower())
        )
        if user is None:
            raise click.ClickException(f"Пользователь «{username}» не найден.")
        user.is_helper = True
        db.session.commit()
        click.echo(f"Пользователь {user.username} теперь помощник горячей линии.")

    @app.cli.command("demo-data")
    def demo_data_command():
        """Создать демо-пользователя с операциями за последние 6 месяцев."""
        if db.session.scalar(select(User).where(User.username == DEMO_USERNAME)):
            click.echo("Демо-пользователь уже существует.")
            return
        try:
            user = User(username=DEMO_USERNAME, email=DEMO_EMAIL)
            user.set_password(DEMO_PASSWORD)
            db.session.add(user)
            db.session.flush()
            create_default_categories(user.id)
            db.session.flush()
            by_name = {
                (c.kind, c.name): c.id
                for c in db.session.scalars(select(Category).where(Category.user_id == user.id))
            }
            for date, kind, category, cents, comment in build_demo_rows(dt.date.today()):
                create_transaction(user.id, kind, cents, by_name[(kind, category)], date, comment)
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            raise click.ClickException(f"Не удалось создать демо-данные: {exc}") from exc
        click.echo(f"Создан пользователь {DEMO_USERNAME} / пароль {DEMO_PASSWORD}")
