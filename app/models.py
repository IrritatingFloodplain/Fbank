"""Модели базы данных: User, Category, Transaction, Budget, Account, SupportTicket."""
import datetime as dt

from flask import current_app
from flask_login import UserMixin
from sqlalchemy import CheckConstraint, Index, UniqueConstraint, func
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager

INCOME = "income"
EXPENSE = "expense"
KINDS = (INCOME, EXPENSE)
KIND_LABELS = {INCOME: "Доход", EXPENSE: "Расход"}


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(32), nullable=False, unique=True)
    email = db.Column(db.String(254), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    # Текущая валюта всех денежных данных пользователя (код ISO 4217).
    currency = db.Column(db.String(3), nullable=False, default="EUR", server_default="EUR")
    # Тема оформления: white | black. Свои цвета — JSON {тема: {цвет: "#rrggbb"}} (см. app/themes.py).
    theme = db.Column(db.String(16), nullable=False, default="white", server_default="white")
    theme_colors = db.Column(db.Text, nullable=True)
    # Оформление банковской карты на главной: JSON с отличиями от стандартных значений (см. app/card.py).
    card_settings = db.Column(db.Text, nullable=True)
    # Роль и состояние аккаунта. Администратор видит раздел /admin и управляет сервисом.
    is_admin = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    is_blocked = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    # Помощник горячей линии: видит обращения пользователей и отвечает в чате поддержки.
    is_helper = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    categories = db.relationship(
        "Category", back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    transactions = db.relationship(
        "Transaction", back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    budgets = db.relationship(
        "Budget", back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    accounts = db.relationship(
        "Account", back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    support_tickets = db.relationship(
        "SupportTicket",
        foreign_keys="SupportTicket.user_id",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    assigned_tickets = db.relationship(
        "SupportTicket",
        foreign_keys="SupportTicket.assignee_id",
        back_populates="assignee",
        passive_deletes=True,
    )

    def set_password(self, password: str) -> None:
        method = current_app.config.get("PASSWORD_HASH_METHOD", "scrypt")
        self.password_hash = generate_password_hash(password, method=method)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self) -> bool:
        """Flask-Login: заблокированный аккаунт не может войти и теряет сессию."""
        return not self.is_blocked

    def __repr__(self) -> str:  # pragma: no cover - отладочный вывод
        return f"<User {self.username}>"


class Category(db.Model):
    __tablename__ = "categories"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name = db.Column(db.String(40), nullable=False)
    kind = db.Column(db.String(7), nullable=False)
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    user = db.relationship("User", back_populates="categories")
    # Удаление категории с операциями запрещено на уровне БД (RESTRICT),
    # поэтому перед удалением операции переназначаются (см. services.delete_category).
    transactions = db.relationship(
        "Transaction", back_populates="category", passive_deletes=True
    )
    budgets = db.relationship(
        "Budget", back_populates="category", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("user_id", "kind", "name", name="uq_category_user_kind_name"),
        CheckConstraint("kind IN ('income', 'expense')", name="ck_category_kind"),
        Index("ix_categories_user_kind", "user_id", "kind"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Category {self.name} ({self.kind})>"


class Transaction(db.Model):
    __tablename__ = "transactions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    category_id = db.Column(
        db.Integer, db.ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    kind = db.Column(db.String(7), nullable=False)
    # Сумма в центах (целое число) — без ошибок округления.
    amount_cents = db.Column(db.BigInteger, nullable=False)
    date = db.Column(db.Date, nullable=False, default=dt.date.today)
    comment = db.Column(db.String(255), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    user = db.relationship("User", back_populates="transactions")
    category = db.relationship("Category", back_populates="transactions")

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_transaction_amount_positive"),
        CheckConstraint("kind IN ('income', 'expense')", name="ck_transaction_kind"),
        Index("ix_transactions_user_date", "user_id", "date"),
        Index("ix_transactions_user_kind_date", "user_id", "kind", "date"),
        Index("ix_transactions_user_category", "user_id", "category_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Transaction {self.kind} {self.amount_cents} {self.date}>"


class Budget(db.Model):
    __tablename__ = "budgets"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # NULL — общий месячный бюджет расходов, иначе бюджет конкретной категории.
    category_id = db.Column(
        db.Integer, db.ForeignKey("categories.id", ondelete="CASCADE"), nullable=True
    )
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    amount_cents = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    user = db.relationship("User", back_populates="budgets")
    category = db.relationship("Category", back_populates="budgets")

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_budget_amount_positive"),
        CheckConstraint("month BETWEEN 1 AND 12", name="ck_budget_month"),
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_budget_year"),
        Index("ix_budgets_user_period", "user_id", "year", "month"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Budget {self.year}-{self.month:02d} {self.amount_cents}>"


class Account(db.Model):
    """Счёт, карта, вклад, кредит или ипотека пользователя.

    Сумма хранится в центах: для активов это сколько денег на продукте, для
    обязательств — сколько осталось выплатить. Первый продукт становится основным
    и показывается в окне карты на главной.
    """

    __tablename__ = "accounts"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind = db.Column(db.String(16), nullable=False, default="debit", server_default="debit")
    title = db.Column(db.String(60), nullable=False, default="", server_default="")
    institution = db.Column(db.String(60), nullable=False, default="", server_default="")
    balance_cents = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    # Необязательные сведения: кредитный лимит, сумма кредита и процентная ставка.
    limit_cents = db.Column(db.BigInteger, nullable=True)
    rate = db.Column(db.Float, nullable=True)
    opened_at = db.Column(db.Date, nullable=False, default=dt.date.today)
    is_primary = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    user = db.relationship("User", back_populates="accounts")

    __table_args__ = (
        CheckConstraint(
            "kind IN ('debit', 'credit', 'savings', 'deposit', 'loan', 'mortgage', 'investment')",
            name="ck_account_kind",
        ),
        CheckConstraint("balance_cents >= 0", name="ck_account_balance_nonnegative"),
        CheckConstraint("limit_cents IS NULL OR limit_cents >= 0", name="ck_account_limit_nonnegative"),
        CheckConstraint("rate IS NULL OR (rate >= 0 AND rate <= 100)", name="ck_account_rate"),
        Index("ix_accounts_user", "user_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Account {self.kind} {self.title!r} {self.balance_cents}>"


class SupportTicket(db.Model):
    """Обращение в горячую линию: тема, статус, помощник и переписка.

    Статусы: open — ждёт ответа помощника, answered — помощник ответил,
    closed — обращение закрыто. Переписка хранится в SupportMessage.
    """

    __tablename__ = "support_tickets"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Тема обращения (человекочитаемое название выбранного раздела).
    subject = db.Column(db.String(120), nullable=False, default="", server_default="")
    status = db.Column(db.String(10), nullable=False, default="open", server_default="open")
    # Приоритет: обычный или срочный (срочные показываются в очереди первыми).
    priority = db.Column(db.String(8), nullable=False, default="normal", server_default="normal")
    # Оценка помощи после закрытия: 1–5, комментарий и время оценки.
    rating = db.Column(db.Integer, nullable=True)
    rating_comment = db.Column(db.String(280), nullable=True)
    rated_at = db.Column(db.DateTime, nullable=True)
    # Помощник, который взял обращение в работу (NULL — ещё никто).
    assignee_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Прочитал ли автор ответ помощника: для счётчика непрочитанных в меню.
    seen_by_user = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    user = db.relationship("User", foreign_keys=[user_id], back_populates="support_tickets")
    assignee = db.relationship("User", foreign_keys=[assignee_id], back_populates="assigned_tickets")
    messages = db.relationship(
        "SupportMessage",
        back_populates="ticket",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SupportMessage.id",
    )

    __table_args__ = (
        CheckConstraint("status IN ('open', 'answered', 'closed')", name="ck_support_ticket_status"),
        Index("ix_support_tickets_user", "user_id"),
        Index("ix_support_tickets_status", "status"),
        Index("ix_support_tickets_assignee", "assignee_id"),
    )

    def touch(self) -> None:
        """Отмечает обращение как обновлённое (сортировка очереди по свежести)."""
        self.updated_at = _utcnow()

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SupportTicket #{self.id} {self.subject!r} {self.status}>"


class SupportMessage(db.Model):
    """Сообщение в переписке горячей линии."""

    __tablename__ = "support_messages"

    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(
        db.Integer, db.ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False
    )
    # Автор может быть удалён — имя сохраняем снимком, чтобы история не пропадала.
    author_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author_name = db.Column(db.String(32), nullable=False, default="", server_default="")
    is_staff = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    # Внутренняя заметка помощника: автор обращения её не видит.
    is_internal = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    ticket = db.relationship("SupportTicket", back_populates="messages")
    author = db.relationship("User")

    __table_args__ = (
        Index("ix_support_messages_ticket", "ticket_id", "id"),
        Index("ix_support_messages_author", "author_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SupportMessage #{self.id} ticket={self.ticket_id}>"


class Slogan(db.Model):
    """Короткая фраза о деньгах и порядке. Показывается на главной «лозунгом дня»."""

    __tablename__ = "slogans"

    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(80), nullable=False, default="", server_default="")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Slogan {self.text[:24]!r}>"


class SiteSetting(db.Model):
    """Тексты лендинга и другие настройки содержимого (ключ — значение)."""

    __tablename__ = "site_settings"

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text, nullable=False, default="")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SiteSetting {self.key}>"


class AdminLog(db.Model):
    """Журнал действий администраторов: кто, что и когда сделал."""

    __tablename__ = "admin_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action = db.Column(db.String(64), nullable=False)
    target = db.Column(db.String(255), nullable=False, default="", server_default="")
    detail = db.Column(db.Text, nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)

    actor = db.relationship("User")

    __table_args__ = (Index("ix_admin_logs_created", "created_at"),)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<AdminLog {self.action} {self.target}>"


# --- Функциональные уникальные индексы -------------------------------------
# Регистр не учитывается для латинских имён (SQLite lower() работает только с ASCII;
# для кириллических названий категорий регистр дополнительно проверяется в Python).
_users = User.__table__
Index("uq_users_username_lower", func.lower(_users.c.username), unique=True)
Index("uq_users_email_lower", func.lower(_users.c.email), unique=True)

# Бюджет «на всё» (category_id IS NULL) тоже должен быть уникален в месяце:
# в SQLite NULL в обычном UNIQUE считаются различными, поэтому coalesce().
_budgets = Budget.__table__
Index(
    "uq_budget_scope_period",
    _budgets.c.user_id,
    func.coalesce(_budgets.c.category_id, 0),
    _budgets.c.year,
    _budgets.c.month,
    unique=True,
)


@login_manager.user_loader
def load_user(user_id: str):
    try:
        user = db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None
    return user if user is not None and not user.is_blocked else None


# --- FinanceTracker 2.0: финансовые планы и журнал событий ------------------
class Goal(db.Model):
    __tablename__ = "goals"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(100), nullable=False)
    target_cents = db.Column(db.BigInteger, nullable=False)
    current_cents = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    target_date = db.Column(db.Date, nullable=True)
    color = db.Column(db.String(16), nullable=False, default="blue", server_default="blue")
    is_completed = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)
    __table_args__ = (CheckConstraint("target_cents > 0", name="ck_goal_target_positive"), CheckConstraint("current_cents >= 0", name="ck_goal_current_nonnegative"))


class GoalContribution(db.Model):
    __tablename__ = "goal_contributions"
    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(db.Integer, db.ForeignKey("goals.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_cents = db.Column(db.BigInteger, nullable=False)
    note = db.Column(db.String(180), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)


class RecurringPayment(db.Model):
    __tablename__ = "recurring_payments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(100), nullable=False)
    amount_cents = db.Column(db.BigInteger, nullable=False)
    kind = db.Column(db.String(7), nullable=False, default="expense", server_default="expense")
    frequency = db.Column(db.String(12), nullable=False, default="monthly", server_default="monthly")
    next_date = db.Column(db.Date, nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    note = db.Column(db.String(180), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)
    __table_args__ = (CheckConstraint("amount_cents > 0", name="ck_recurring_amount_positive"), CheckConstraint("kind IN ('income','expense')", name="ck_recurring_kind"), CheckConstraint("frequency IN ('weekly','monthly','quarterly','yearly')", name="ck_recurring_frequency"))


class PlannedEvent(db.Model):
    __tablename__ = "planned_events"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    event_date = db.Column(db.Date, nullable=False, index=True)
    amount_cents = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    kind = db.Column(db.String(7), nullable=False, default="expense", server_default="expense")
    note = db.Column(db.String(255), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)


class FinancialSnapshot(db.Model):
    __tablename__ = "financial_snapshots"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    snapshot_date = db.Column(db.Date, nullable=False)
    assets_cents = db.Column(db.BigInteger, nullable=False, default=0)
    liabilities_cents = db.Column(db.BigInteger, nullable=False, default=0)
    net_worth_cents = db.Column(db.BigInteger, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("user_id", "snapshot_date", name="uq_snapshot_user_date"),)


class AccountEntry(db.Model):
    """Запись журнала движения по счёту; сумма со знаком плюс/минус."""
    __tablename__ = "account_entries"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_cents = db.Column(db.BigInteger, nullable=False)
    entry_type = db.Column(db.String(16), nullable=False, default="adjustment", server_default="adjustment")
    reference_id = db.Column(db.Integer, nullable=True)
    entry_date = db.Column(db.Date, nullable=False, default=dt.date.today)
    note = db.Column(db.String(180), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)


class Transfer(db.Model):
    __tablename__ = "transfers"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    to_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    amount_cents = db.Column(db.BigInteger, nullable=False)
    transfer_date = db.Column(db.Date, nullable=False, default=dt.date.today)
    note = db.Column(db.String(180), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow)
    __table_args__ = (CheckConstraint("amount_cents > 0", name="ck_transfer_amount_positive"), CheckConstraint("from_account_id != to_account_id", name="ck_transfer_distinct_accounts"))
