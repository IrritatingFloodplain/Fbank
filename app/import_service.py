"""Импорт операций в базу: сопоставление категорий, поиск дубликатов, запись.

Разбор самого файла — в app/importer.py. Функции записи не делают commit
(как и остальные в services.py) — это делает вызывающий код.
"""
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select

from .extensions import db
from .importer import ParsedRow
from .models import EXPENSE, INCOME, Category, Transaction
from .services import ServiceError, get_user_category, list_categories

MAX_NEW_CATEGORIES = 50
FALLBACK_NAMES = {EXPENSE: "Прочее", INCOME: "Прочие доходы"}


@dataclass
class PlannedItem:
    row: ParsedRow
    category_id: int | None  # None — категория будет создана при импорте
    category_name: str
    is_new_category: bool
    duplicate: bool


@dataclass
class ImportPlan:
    items: list[PlannedItem] = field(default_factory=list)

    @property
    def to_import(self) -> list[PlannedItem]:
        return [item for item in self.items if not item.duplicate]

    @property
    def duplicates(self) -> int:
        return sum(1 for item in self.items if item.duplicate)

    @property
    def income_cents(self) -> int:
        return sum(i.row.cents for i in self.to_import if i.row.kind == INCOME)

    @property
    def expense_cents(self) -> int:
        return sum(i.row.cents for i in self.to_import if i.row.kind == EXPENSE)

    @property
    def new_categories(self) -> list[tuple[str, str]]:
        """Категории, которые будут созданы: [(тип, название)] без повторов."""
        seen: dict[tuple[str, str], str] = {}
        for item in self.to_import:
            if item.is_new_category:
                seen.setdefault((item.row.kind, item.category_name.casefold()), item.category_name)
        return [(kind, name) for (kind, _), name in seen.items()]


@dataclass
class ImportSummary:
    imported: int
    duplicates: int
    categories_created: int


def default_fallbacks(categories: list[Category]) -> dict[str, int | None]:
    """Категория «по умолчанию» для операций без категории: «Прочее» / «Прочие доходы»
    (если переименованы или удалены — первая подходящая по типу)."""
    result: dict[str, int | None] = {}
    for kind in (EXPENSE, INCOME):
        of_kind = [c for c in categories if c.kind == kind]
        wanted = FALLBACK_NAMES[kind].casefold()
        chosen = next((c for c in of_kind if c.name.casefold() == wanted), None) or (of_kind[0] if of_kind else None)
        result[kind] = chosen.id if chosen else None
    return result


def _resolve_fallback(user_id: int, kind: str, category_id) -> Category | None:
    if not category_id:
        return None
    category = get_user_category(user_id, category_id)
    if category is None or category.kind != kind:
        raise ServiceError("Выбрана недопустимая категория для операций без категории.")
    return category


def plan_import(
    user_id: int,
    rows: list[ParsedRow],
    *,
    skip_duplicates: bool,
    create_categories: bool,
    fallback_expense_id,
    fallback_income_id,
) -> ImportPlan:
    """Строит план импорта, ничего не записывая (используется и для предпросмотра)."""
    fallbacks = {
        EXPENSE: _resolve_fallback(user_id, EXPENSE, fallback_expense_id),
        INCOME: _resolve_fallback(user_id, INCOME, fallback_income_id),
    }
    by_name = {(c.kind, c.name.casefold()): c for c in list_categories(user_id)}

    existing: Counter = Counter()
    if skip_duplicates and rows:
        dates = [row.date for row in rows]
        stmt = select(
            Transaction.date, Transaction.kind, Transaction.amount_cents, Transaction.comment
        ).where(
            Transaction.user_id == user_id,
            Transaction.date >= min(dates),
            Transaction.date <= max(dates),
        )
        for date, kind, cents, comment in db.session.execute(stmt):
            existing[(date, kind, cents, (comment or "").casefold())] += 1

    plan = ImportPlan()
    for row in rows:
        category = by_name.get((row.kind, row.bank_category.casefold())) if row.bank_category else None
        if category is not None:
            item_category = (category.id, category.name, False)
        elif row.bank_category and create_categories:
            item_category = (None, row.bank_category, True)
        else:
            fallback = fallbacks[row.kind]
            if fallback is None:
                label = "расходов" if row.kind == EXPENSE else "доходов"
                raise ServiceError(f"Выберите категорию для операций {label} без категории.")
            item_category = (fallback.id, fallback.name, False)

        duplicate = False
        if skip_duplicates:
            key = (row.date, row.kind, row.cents, row.comment.casefold())
            if existing[key] > 0:
                existing[key] -= 1
                duplicate = True
        plan.items.append(
            PlannedItem(
                row=row,
                category_id=item_category[0],
                category_name=item_category[1],
                is_new_category=item_category[2],
                duplicate=duplicate,
            )
        )

    if len(plan.new_categories) > MAX_NEW_CATEGORIES:
        raise ServiceError(
            f"В файле больше {MAX_NEW_CATEGORIES} разных категорий. "
            "Отключите автосоздание категорий — операции попадут в выбранную категорию."
        )
    return plan


def execute_import(user_id: int, plan: ImportPlan) -> ImportSummary:
    """Создаёт недостающие категории и добавляет операции (без commit)."""
    created: dict[tuple[str, str], int] = {}
    for kind, name in plan.new_categories:
        category = Category(user_id=user_id, name=name, kind=kind, is_default=False)
        db.session.add(category)
        db.session.flush()
        created[(kind, name.casefold())] = category.id

    transactions = []
    for item in plan.to_import:
        category_id = item.category_id
        if category_id is None:
            category_id = created[(item.row.kind, item.category_name.casefold())]
        transactions.append(
            Transaction(
                user_id=user_id,
                kind=item.row.kind,
                amount_cents=item.row.cents,
                category_id=category_id,
                date=item.row.date,
                comment=item.row.comment,
            )
        )
    db.session.add_all(transactions)
    return ImportSummary(
        imported=len(transactions), duplicates=plan.duplicates, categories_created=len(created)
    )
