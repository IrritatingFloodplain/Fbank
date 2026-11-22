"""Бизнес-логика FinanceTracker.

Все расчёты (баланс, бюджеты, аналитика), фильтры операций и правила для
категорий находятся здесь, а маршруты (routes/*) только вызывают эти функции.
Функции записи не делают commit — это делает вызывающий код (см. utils.commit_session),
чтобы несколько изменений сохранялись одной транзакцией.
"""
import calendar
import csv
import datetime as dt
import io
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select, update
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy.orm import joinedload

from .extensions import db
from .models import (
    EXPENSE, INCOME, KIND_LABELS, KINDS, Account, AccountEntry, Budget,
    Category, FinancialSnapshot, Goal, GoalContribution, PlannedEvent,
    RecurringPayment, Transaction, Transfer,
)
from .money import MAX_AMOUNT_CENTS, cents_to_float, format_amount
from .rates import convert_cents

DEFAULT_INCOME_CATEGORIES = ["Зарплата", "Подработка", "Подарки", "Прочие доходы"]
DEFAULT_EXPENSE_CATEGORIES = [
    "Продукты",
    "Транспорт",
    "Жильё",
    "Коммунальные услуги",
    "Развлечения",
    "Здоровье",
    "Покупки",
    "Образование",
    "Прочее",
]

WARNING_THRESHOLD_PERCENT = 80
MAX_PERIOD_DAYS = 3660

MONTH_NAMES = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]
MONTH_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]


class ServiceError(Exception):
    """Нарушение бизнес-правила; текст сообщения можно показывать пользователю."""


# --------------------------------------------------------------------------
# Счета и карты
# --------------------------------------------------------------------------
def list_accounts(user_id: int) -> list[Account]:
    """Продукты пользователя: основной — первым, остальные — в порядке добавления."""
    return list(
        db.session.scalars(
            select(Account)
            .where(Account.user_id == user_id)
            .order_by(Account.is_primary.desc(), Account.created_at, Account.id)
        )
    )


# --------------------------------------------------------------------------
# Даты и месяцы
# --------------------------------------------------------------------------
def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    last_day = calendar.monthrange(year, month)[1]
    return dt.date(year, month, 1), dt.date(year, month, last_day)


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def month_value(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def month_key(column, dialect_name: str | None = None):
    """SQL-выражение «ГГГГ-ММ» для группировки по месяцам.

    strftime() есть только в SQLite, поэтому для PostgreSQL используется to_char().
    """
    if dialect_name is None:
        dialect_name = db.session.get_bind().dialect.name
    if dialect_name == "postgresql":
        return func.to_char(column, "YYYY-MM")
    return func.strftime("%Y-%m", column)


def month_title(year: int, month: int) -> str:
    return f"{MONTH_NAMES[month - 1].capitalize()} {year}"


def parse_month_string(value) -> tuple[int, int] | None:
    """«2026-10» -> (2026, 10); при ошибке None."""
    if not value:
        return None
    try:
        year_s, month_s = str(value).strip().split("-")
        year, month = int(year_s), int(month_s)
    except (ValueError, TypeError):
        return None
    if 2000 <= year <= 2100 and 1 <= month <= 12:
        return year, month
    return None


def parse_month(value, default: dt.date) -> tuple[int, int]:
    return parse_month_string(value) or (default.year, default.month)


def months_between(start: dt.date, end: dt.date) -> list[tuple[int, int]]:
    result = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        result.append((year, month))
        year, month = shift_month(year, month, 1)
    return result


# --------------------------------------------------------------------------
# Категории
# --------------------------------------------------------------------------
def create_default_categories(user_id: int) -> None:
    for names, kind in ((DEFAULT_INCOME_CATEGORIES, INCOME), (DEFAULT_EXPENSE_CATEGORIES, EXPENSE)):
        for name in names:
            db.session.add(Category(user_id=user_id, name=name, kind=kind, is_default=True))


def list_categories(user_id: int, kind: str | None = None) -> list[Category]:
    stmt = select(Category).where(Category.user_id == user_id)
    if kind:
        stmt = stmt.where(Category.kind == kind)
    stmt = stmt.order_by(Category.kind.desc(), Category.name)
    return list(db.session.scalars(stmt))


def get_user_category(user_id: int, category_id) -> Category | None:
    if category_id is None:
        return None
    return db.session.scalar(
        select(Category).where(Category.id == category_id, Category.user_id == user_id)
    )


def category_name_taken(user_id: int, kind: str, name: str, exclude_id: int | None = None) -> bool:
    """Регистронезависимая проверка (в Python — корректно и для кириллицы)."""
    wanted = name.strip().casefold()
    for category in list_categories(user_id, kind):
        if category.id != exclude_id and category.name.casefold() == wanted:
            return True
    return False


def create_category(user_id: int, name: str, kind: str) -> Category:
    name = name.strip()
    if kind not in KINDS:
        raise ServiceError("Неизвестный тип категории.")
    if not name:
        raise ServiceError("Введите название категории.")
    if category_name_taken(user_id, kind, name):
        raise ServiceError("Категория с таким названием уже существует.")
    category = Category(user_id=user_id, name=name, kind=kind, is_default=False)
    db.session.add(category)
    return category


def rename_category(category: Category, name: str) -> None:
    name = name.strip()
    if not name:
        raise ServiceError("Введите название категории.")
    if category_name_taken(category.user_id, category.kind, name, exclude_id=category.id):
        raise ServiceError("Категория с таким названием уже существует.")
    category.name = name


def category_transaction_counts(user_id: int) -> dict[int, int]:
    rows = db.session.execute(
        select(Transaction.category_id, func.count(Transaction.id))
        .where(Transaction.user_id == user_id)
        .group_by(Transaction.category_id)
    )
    return {category_id: count for category_id, count in rows}


def delete_category(category: Category, reassign_to_id: int | None = None) -> tuple[int, int]:
    """Удаляет категорию, не теряя операции.

    * Стандартные категории удалять нельзя.
    * Если у категории есть операции, нужно выбрать другую категорию того же типа,
      куда они будут перенесены.
    * Бюджеты удаляемой категории удаляются вместе с ней.

    Возвращает (перенесено операций, удалено бюджетов). Commit делает вызывающий код.
    """
    if category.is_default:
        raise ServiceError("Стандартные категории удалить нельзя — их можно только переименовать.")

    tx_count = db.session.scalar(
        select(func.count(Transaction.id)).where(
            Transaction.user_id == category.user_id, Transaction.category_id == category.id
        )
    )
    moved = 0
    if tx_count:
        if not reassign_to_id:
            raise ServiceError(
                f"В категории {tx_count} операций. Выберите категорию, в которую их перенести, "
                "иначе удаление невозможно."
            )
        target = get_user_category(category.user_id, reassign_to_id)
        if target is None or target.id == category.id:
            raise ServiceError("Выбрана недопустимая категория для переноса операций.")
        if target.kind != category.kind:
            raise ServiceError("Операции можно перенести только в категорию того же типа.")
        db.session.execute(
            update(Transaction)
            .where(Transaction.user_id == category.user_id, Transaction.category_id == category.id)
            .values(category_id=target.id)
        )
        moved = tx_count

    budgets_removed = db.session.execute(
        delete(Budget).where(Budget.user_id == category.user_id, Budget.category_id == category.id)
    ).rowcount or 0
    db.session.expire_all()
    db.session.delete(category)
    return moved, budgets_removed


# --------------------------------------------------------------------------
# Операции
# --------------------------------------------------------------------------
def validate_category_for_kind(user_id: int, category_id, kind: str) -> Category:
    if kind not in KINDS:
        raise ServiceError("Неизвестный тип операции.")
    category = get_user_category(user_id, category_id)
    if category is None:
        raise ServiceError("Категория не найдена.")
    if category.kind != kind:
        raise ServiceError("Тип категории не совпадает с типом операции.")
    return category


def create_transaction(user_id, kind, amount_cents, category_id, date, comment="") -> Transaction:
    validate_category_for_kind(user_id, category_id, kind)
    if amount_cents is None or amount_cents <= 0:
        raise ServiceError("Сумма должна быть больше нуля.")
    tx = Transaction(
        user_id=user_id,
        kind=kind,
        amount_cents=amount_cents,
        category_id=category_id,
        date=date,
        comment=(comment or "").strip(),
    )
    db.session.add(tx)
    return tx


def update_transaction(tx: Transaction, kind, amount_cents, category_id, date, comment="") -> None:
    validate_category_for_kind(tx.user_id, category_id, kind)
    if amount_cents is None or amount_cents <= 0:
        raise ServiceError("Сумма должна быть больше нуля.")
    tx.kind = kind
    tx.amount_cents = amount_cents
    tx.category_id = category_id
    tx.date = date
    tx.comment = (comment or "").strip()


SORTS = {
    "date_desc": lambda: (Transaction.date.desc(), Transaction.id.desc()),
    "date_asc": lambda: (Transaction.date.asc(), Transaction.id.asc()),
    "amount_desc": lambda: (Transaction.amount_cents.desc(), Transaction.date.desc(), Transaction.id.desc()),
    "amount_asc": lambda: (Transaction.amount_cents.asc(), Transaction.date.desc(), Transaction.id.desc()),
}
DEFAULT_SORT = "date_desc"


@dataclass
class TransactionFilters:
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    kind: str | None = None
    category_id: int | None = None
    sort: str = DEFAULT_SORT
    page: int = 1

    def query_args(self, **overrides) -> dict:
        """Параметры URL для текущих фильтров (пустые значения опускаются)."""
        data = {
            "date_from": self.date_from.isoformat() if self.date_from else None,
            "date_to": self.date_to.isoformat() if self.date_to else None,
            "kind": self.kind,
            "category_id": self.category_id,
            "sort": self.sort if self.sort != DEFAULT_SORT else None,
            "page": self.page if self.page > 1 else None,
        }
        data.update(overrides)
        return {key: value for key, value in data.items() if value not in (None, "")}

    @property
    def is_active(self) -> bool:
        return any([self.date_from, self.date_to, self.kind, self.category_id])


def _parse_date(value) -> dt.date | None:
    if not value:
        return None
    try:
        parsed = dt.date.fromisoformat(str(value).strip())
    except ValueError:
        return None
    return parsed if 2000 <= parsed.year <= 2100 else None


def parse_transaction_filters(args) -> tuple[TransactionFilters, list[str]]:
    """Разбирает параметры запроса. Некорректные значения игнорируются, а пользователю
    возвращается список предупреждений."""
    errors: list[str] = []
    filters = TransactionFilters()

    for name, attr in (("date_from", "date_from"), ("date_to", "date_to")):
        raw = (args.get(name) or "").strip()
        if raw:
            parsed = _parse_date(raw)
            if parsed is None:
                errors.append("Некорректная дата в фильтре — она проигнорирована.")
            setattr(filters, attr, parsed)
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        errors.append("Дата начала позже даты окончания — фильтр по датам сброшен.")
        filters.date_from = filters.date_to = None

    kind = (args.get("kind") or "").strip()
    if kind in KINDS:
        filters.kind = kind

    raw_category = (args.get("category_id") or "").strip()
    if raw_category:
        try:
            filters.category_id = int(raw_category)
        except ValueError:
            errors.append("Некорректная категория в фильтре — она проигнорирована.")

    sort = (args.get("sort") or DEFAULT_SORT).strip()
    filters.sort = sort if sort in SORTS else DEFAULT_SORT

    try:
        filters.page = max(1, int(args.get("page") or 1))
    except ValueError:
        filters.page = 1
    return filters, errors


def transaction_conditions(user_id, date_from=None, date_to=None, kind=None, category_id=None) -> list:
    """Условия WHERE; user_id присутствует всегда, поэтому чужие данные недоступны."""
    conditions = [Transaction.user_id == user_id]
    if date_from:
        conditions.append(Transaction.date >= date_from)
    if date_to:
        conditions.append(Transaction.date <= date_to)
    if kind:
        conditions.append(Transaction.kind == kind)
    if category_id:
        conditions.append(Transaction.category_id == category_id)
    return conditions


def _filter_conditions(user_id: int, filters: TransactionFilters) -> list:
    return transaction_conditions(
        user_id, filters.date_from, filters.date_to, filters.kind, filters.category_id
    )


def transactions_select(user_id: int, filters: TransactionFilters):
    return (
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(*_filter_conditions(user_id, filters))
        .order_by(*SORTS[filters.sort]())
    )


# --------------------------------------------------------------------------
# Суммы, баланс, аналитика
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Totals:
    income: int = 0
    expense: int = 0

    @property
    def balance(self) -> int:
        return self.income - self.expense


def _sum_by_kind(conditions: list) -> Totals:
    rows = db.session.execute(
        select(Transaction.kind, func.coalesce(func.sum(Transaction.amount_cents), 0))
        .where(*conditions)
        .group_by(Transaction.kind)
    )
    sums = {kind: int(total) for kind, total in rows}
    return Totals(income=sums.get(INCOME, 0), expense=sums.get(EXPENSE, 0))


def get_totals(user_id: int, start: dt.date | None = None, end: dt.date | None = None) -> Totals:
    return _sum_by_kind(transaction_conditions(user_id, start, end))


def get_filtered_totals(user_id: int, filters: TransactionFilters) -> Totals:
    return _sum_by_kind(_filter_conditions(user_id, filters))


def expense_by_category(user_id: int, start: dt.date | None, end: dt.date | None) -> list[dict]:
    total = func.sum(Transaction.amount_cents)
    rows = db.session.execute(
        select(Category.id, Category.name, total)
        .select_from(Transaction)
        .join(Category, Category.id == Transaction.category_id)
        .where(*transaction_conditions(user_id, start, end, kind=EXPENSE))
        .group_by(Category.id, Category.name)
        .order_by(total.desc(), Category.name)
    )
    return [{"category_id": cid, "name": name, "cents": int(cents)} for cid, name, cents in rows]


def monthly_series(user_id: int, start: dt.date, end: dt.date) -> list[dict]:
    """Доходы и расходы по каждому месяцу периода [start, end] (включительно)."""
    ym = month_key(Transaction.date)
    rows = db.session.execute(
        select(ym, Transaction.kind, func.sum(Transaction.amount_cents))
        .where(*transaction_conditions(user_id, start, end))
        .group_by(ym, Transaction.kind)
    )
    sums: dict[tuple[str, str], int] = {(key, kind): int(total) for key, kind, total in rows}
    series = []
    for year, month in months_between(start, end):
        key = month_value(year, month)
        series.append(
            {
                "year": year,
                "month": month,
                "label": f"{MONTH_SHORT[month - 1]} {year}",
                "income": sums.get((key, INCOME), 0),
                "expense": sums.get((key, EXPENSE), 0),
            }
        )
    return series


def chart_monthly(series: list[dict]) -> dict:
    return {
        "labels": [item["label"] for item in series],
        "income": [cents_to_float(item["income"]) for item in series],
        "expense": [cents_to_float(item["expense"]) for item in series],
    }


def chart_expense(by_category: list[dict]) -> dict:
    return {
        "labels": [item["name"] for item in by_category],
        "values": [cents_to_float(item["cents"]) for item in by_category],
    }


# --------------------------------------------------------------------------
# Бюджеты
# --------------------------------------------------------------------------
@dataclass
class BudgetStatus:
    budget: Budget
    title: str
    amount: int
    spent: int
    remaining: int
    percent: float
    bar_width: float
    state: str  # ok | warning | over

    @property
    def over_by(self) -> int:
        return max(0, self.spent - self.amount)


def evaluate_budget(amount_cents: int, spent_cents: int) -> tuple[float, str]:
    """Возвращает (процент использования, состояние).

    over — потрачено больше бюджета; warning — использовано 80% и более (но не больше 100%).
    Сравнения целочисленные, без погрешностей float.
    """
    percent = round(spent_cents * 100 / amount_cents, 1) if amount_cents else 0.0
    if spent_cents > amount_cents:
        state = "over"
    elif spent_cents * 100 >= amount_cents * WARNING_THRESHOLD_PERCENT:
        state = "warning"
    else:
        state = "ok"
    return percent, state


def budget_statuses(user_id: int, year: int, month: int) -> list[BudgetStatus]:
    start, end = month_bounds(year, month)
    budgets = list(
        db.session.scalars(
            select(Budget)
            .options(joinedload(Budget.category))
            .where(Budget.user_id == user_id, Budget.year == year, Budget.month == month)
        )
    )
    spent_by_category = {
        item["category_id"]: item["cents"] for item in expense_by_category(user_id, start, end)
    }
    total_spent = sum(spent_by_category.values())

    statuses = []
    for budget in budgets:
        if budget.category_id is None:
            title, spent = "Общий бюджет на месяц", total_spent
        else:
            title = budget.category.name
            spent = spent_by_category.get(budget.category_id, 0)
        percent, state = evaluate_budget(budget.amount_cents, spent)
        statuses.append(
            BudgetStatus(
                budget=budget,
                title=title,
                amount=budget.amount_cents,
                spent=spent,
                remaining=budget.amount_cents - spent,
                percent=percent,
                bar_width=min(percent, 100.0),
                state=state,
            )
        )
    # Общий бюджет первым, затем категории по алфавиту.
    statuses.sort(key=lambda s: (s.budget.category_id is not None, s.title.casefold()))
    return statuses


def set_budget(user_id: int, category_id: int | None, year: int, month: int, amount_cents: int):
    """Создаёт бюджет или обновляет существующий для той же области и месяца.

    Возвращает (бюджет, создан_ли_новый).
    """
    if amount_cents is None or amount_cents <= 0:
        raise ServiceError("Сумма бюджета должна быть больше нуля.")
    if category_id is not None:
        category = get_user_category(user_id, category_id)
        if category is None or category.kind != EXPENSE:
            raise ServiceError("Бюджет можно задать только для своей категории расходов.")
    scope = Budget.category_id.is_(None) if category_id is None else Budget.category_id == category_id
    existing = db.session.scalar(
        select(Budget).where(
            Budget.user_id == user_id, Budget.year == year, Budget.month == month, scope
        )
    )
    if existing:
        existing.amount_cents = amount_cents
        return existing, False
    budget = Budget(
        user_id=user_id, category_id=category_id, year=year, month=month, amount_cents=amount_cents
    )
    db.session.add(budget)
    return budget, True


# --------------------------------------------------------------------------
# Главная страница и аналитика
# --------------------------------------------------------------------------
def build_dashboard(user_id: int, year: int, month: int) -> dict:
    start, end = month_bounds(year, month)
    first_month = shift_month(year, month, -5)
    series_start = dt.date(first_month[0], first_month[1], 1)

    by_category = expense_by_category(user_id, start, end)
    series = monthly_series(user_id, series_start, end)
    prev_year, prev_month = shift_month(year, month, -1)
    next_year, next_month = shift_month(year, month, 1)

    recent = list(
        db.session.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(Transaction.user_id == user_id)
            .order_by(Transaction.date.desc(), Transaction.id.desc())
            .limit(8)
        )
    )
    alerts = [s for s in budget_statuses(user_id, year, month) if s.state != "ok"]
    return {
        "year": year,
        "month": month,
        "month_title": month_title(year, month),
        "month_value": month_value(year, month),
        "prev_month_value": month_value(prev_year, prev_month),
        "next_month_value": month_value(next_year, next_month),
        "all_totals": get_totals(user_id),
        "month_totals": get_totals(user_id, start, end),
        "recent": recent,
        "alerts": alerts,
        "has_transactions": bool(recent),
        "chart_data": {"expense": chart_expense(by_category), "monthly": chart_monthly(series)},
    }


def default_period(today: dt.date) -> tuple[dt.date, dt.date]:
    year, month = shift_month(today.year, today.month, -5)
    return dt.date(year, month, 1), today


def parse_period(args, today: dt.date) -> tuple[dt.date, dt.date, list[str]]:
    errors: list[str] = []
    default_start, default_end = default_period(today)
    start = _parse_date(args.get("date_from"))
    end = _parse_date(args.get("date_to"))
    if (args.get("date_from") and start is None) or (args.get("date_to") and end is None):
        errors.append("Некорректная дата периода — использованы значения по умолчанию.")
        start = end = None
    start = start or default_start
    end = end or default_end
    if start > end:
        errors.append("Дата начала позже даты окончания — использован период по умолчанию.")
        start, end = default_start, default_end
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        errors.append("Период не может быть длиннее 10 лет — использован период по умолчанию.")
        start, end = default_start, default_end
    return start, end, errors


def _comparison(current: int, previous: int) -> dict:
    delta = current - previous
    percent = None if previous == 0 else round(delta * 100 / abs(previous), 1)
    return {"current": current, "previous": previous, "delta": delta, "percent": percent}


def analytics_report(user_id: int, start: dt.date, end: dt.date) -> dict:
    days = (end - start).days + 1
    totals = get_totals(user_id, start, end)
    prev_end = start - dt.timedelta(days=1)
    prev_start = prev_end - dt.timedelta(days=days - 1)
    prev_totals = get_totals(user_id, prev_start, prev_end)

    by_category = expense_by_category(user_id, start, end)
    total_expense = totals.expense
    for item in by_category:
        item["share"] = round(item["cents"] * 100 / total_expense, 1) if total_expense else 0.0
    series = monthly_series(user_id, start, end)
    return {
        "start": start,
        "end": end,
        "days": days,
        "prev_start": prev_start,
        "prev_end": prev_end,
        "totals": totals,
        "prev_totals": prev_totals,
        "avg_daily_expense": round(totals.expense / days),
        "top_category": by_category[0] if by_category else None,
        "by_category": by_category,
        "comparison": {
            "income": _comparison(totals.income, prev_totals.income),
            "expense": _comparison(totals.expense, prev_totals.expense),
            "balance": _comparison(totals.balance, prev_totals.balance),
        },
        "chart_data": {"expense": chart_expense(by_category), "monthly": chart_monthly(series)},
    }


# --------------------------------------------------------------------------
# Пересчёт сумм при смене валюты
# --------------------------------------------------------------------------
def convert_user_amounts(user_id: int, rate) -> tuple[int, int, int]:
    """Пересчитывает все денежные поля пользователя по одному курсу.

    Включает счета (и оба поля ипотеки: остаток и первоначальную сумму кредита),
    операции, бюджеты, цели, регулярные и планируемые платежи, переводы,
    журнал движений и исторические снимки капитала. Изменения выполняются
    вызывающим кодом в одной транзакции.
    """
    def converted(value):
        if value is None:
            return None
        result = int((Decimal(int(value)) * rate).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        ))
        if abs(result) > MAX_AMOUNT_CENTS:
            raise ServiceError(
                "После пересчёта одна из сумм превысила допустимый максимум. Валюта не изменена."
            )
        # Положительные денежные значения не должны стать нулём из-за округления.
        if value > 0:
            return max(1, result)
        if value < 0:
            return min(-1, result)
        return 0

    # (Модель, условие принадлежности пользователю, поля для пересчёта)
    plans = [
        (Transaction, Transaction.user_id == user_id, ("amount_cents",)),
        (Budget, Budget.user_id == user_id, ("amount_cents",)),
        (Account, Account.user_id == user_id, ("balance_cents", "limit_cents")),
        (Goal, Goal.user_id == user_id, ("target_cents", "current_cents")),
        (RecurringPayment, RecurringPayment.user_id == user_id, ("amount_cents",)),
        (PlannedEvent, PlannedEvent.user_id == user_id, ("amount_cents",)),
        (FinancialSnapshot, FinancialSnapshot.user_id == user_id,
         ("assets_cents", "liabilities_cents", "net_worth_cents")),
        (AccountEntry, AccountEntry.user_id == user_id, ("amount_cents",)),
        (Transfer, Transfer.user_id == user_id, ("amount_cents",)),
        (GoalContribution,
         GoalContribution.goal_id.in_(select(Goal.id).where(Goal.user_id == user_id)),
         ("amount_cents",)),
    ]

    pending = []
    counts = {}
    for model, condition, fields in plans:
        columns = [getattr(model, field) for field in fields]
        rows = db.session.execute(
            select(model.id, *columns).where(condition)
        ).all()
        updates = []
        for row in rows:
            values = {"id": row[0]}
            for index, field in enumerate(fields, start=1):
                values[field] = converted(row[index])
            updates.append(values)
        pending.append((model, updates))
        counts[model.__tablename__] = len(updates)

    # Только после проверки всех значений применяем UPDATE — при ошибке не будет
    # частично пересчитанных таблиц.
    for model, updates in pending:
        if updates:
            db.session.execute(update(model), updates)

    return (
        counts.get("transactions", 0),
        counts.get("budgets", 0),
        sum(count for table, count in counts.items() if table not in {"transactions", "budgets"}),
    )


# --------------------------------------------------------------------------
# Экспорт CSV
# --------------------------------------------------------------------------
def _csv_safe(text: str) -> str:
    """Защита от CSV-инъекций: ячейки, начинающиеся с = + - @, Excel счёл бы формулой."""
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def transactions_to_csv(transactions, currency: str = "EUR") -> bytes:
    """CSV в UTF-8 с BOM и разделителем «;» — корректно открывается в Excel (RU)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Дата", "Тип", "Категория", f"Сумма ({currency})", "Комментарий"])
    for tx in transactions:
        writer.writerow(
            [
                tx.date.strftime("%d.%m.%Y"),
                KIND_LABELS[tx.kind],
                _csv_safe(tx.category.name),
                format_amount(tx.amount_cents).replace(" ", ""),
                _csv_safe(tx.comment or ""),
            ]
        )
    return ("﻿" + buffer.getvalue()).encode("utf-8")


# --------------------------------------------------------------------------
# Демонстрационные данные (только по явной CLI-команде demo-data)
# --------------------------------------------------------------------------
def build_demo_rows(today: dt.date) -> list[tuple]:
    """Детерминированный набор операций за 6 месяцев: (дней назад от начала месяца, тип,
    категория, центы, комментарий) в виде (дата, тип, категория, центы, комментарий)."""
    plan = [
        (1, INCOME, "Зарплата", 250000, "Зарплата за месяц"),
        (3, EXPENSE, "Жильё", 70000, "Аренда квартиры"),
        (5, EXPENSE, "Коммунальные услуги", 8500, "Электричество и вода"),
        (6, EXPENSE, "Продукты", 6420, "Супермаркет"),
        (9, EXPENSE, "Транспорт", 3000, "Проездной"),
        (12, EXPENSE, "Продукты", 5875, "Рынок"),
        (14, INCOME, "Подработка", 30000, "Фриланс-заказ"),
        (16, EXPENSE, "Развлечения", 4500, "Кино и ужин"),
        (19, EXPENSE, "Здоровье", 2990, "Аптека"),
        (21, EXPENSE, "Покупки", 7990, "Одежда"),
        (23, EXPENSE, "Образование", 4900, "Онлайн-курс"),
        (25, EXPENSE, "Продукты", 7110, "Супермаркет"),
    ]
    rows = []
    for back in range(5, -1, -1):
        year, month = shift_month(today.year, today.month, -back)
        for day, kind, category, cents, comment in plan:
            date = dt.date(year, month, day)
            if date <= today:
                rows.append((date, kind, category, cents + back * 137, comment))
    return rows
