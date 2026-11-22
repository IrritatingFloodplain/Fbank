"""Счета и карты пользователя: виды продуктов и данные для шаблонов.

Модуль не зависит от Flask и базы данных (как card.py и themes.py). Пользователь
заводит карты, счета, вклады, кредиты и ипотеку; активы (деньги у пользователя) и
обязательства (долги) считаются по одним и тем же правилам, поэтому сводка всегда
сходится с карточками на странице.

Суммы хранятся в центах, как и у операций, — без ошибок округления.
"""
from __future__ import annotations

# Виды продуктов. group: asset — деньги пользователя, liability — его долг.
KIND_DEBIT = "debit"
KIND_CREDIT = "credit"
KIND_SAVINGS = "savings"
KIND_DEPOSIT = "deposit"
KIND_LOAN = "loan"
KIND_MORTGAGE = "mortgage"
KIND_INVESTMENT = "investment"

KINDS: dict[str, dict[str, str]] = {
    KIND_DEBIT: {
        "label": "Дебетовая карта",
        "short": "Карта",
        "note": "Повседневные покупки",
        "icon": "bi-credit-card-2-front",
        "group": "asset",
        "hue": "#cfc4aa",
        "balance_label": "Сумма на счёте",
        "limit_label": "Лимит",
    },
    KIND_CREDIT: {
        "label": "Кредитная карта",
        "short": "Кредитка",
        "note": "Кредитная линия банка",
        "icon": "bi-credit-card",
        "group": "liability",
        "hue": "#d49a8c",
        "balance_label": "Остаток долга",
        "limit_label": "Кредитный лимит",
    },
    KIND_SAVINGS: {
        "label": "Накопительный счёт",
        "short": "Счёт",
        "note": "Резерв на каждый день",
        "icon": "bi-safe2",
        "group": "asset",
        "hue": "#93b59b",
        "balance_label": "Сумма на счёте",
        "limit_label": "Лимит",
    },
    KIND_DEPOSIT: {
        "label": "Вклад",
        "short": "Вклад",
        "note": "Деньги под процентом",
        "icon": "bi-piggy-bank",
        "group": "asset",
        "hue": "#c8b184",
        "balance_label": "Сумма вклада",
        "limit_label": "Лимит",
    },
    KIND_LOAN: {
        "label": "Кредит",
        "short": "Кредит",
        "note": "Потребительский кредит",
        "icon": "bi-cash-coin",
        "group": "liability",
        "hue": "#c98f7e",
        "balance_label": "Остаток долга",
        "limit_label": "Сумма кредита",
    },
    KIND_MORTGAGE: {
        "label": "Ипотека",
        "short": "Ипотека",
        "note": "Кредит на жильё",
        "icon": "bi-house-door",
        "group": "liability",
        "hue": "#8fa3b3",
        "balance_label": "Остаток долга",
        "limit_label": "Сумма кредита",
    },
    KIND_INVESTMENT: {
        "label": "Инвестиции",
        "short": "Инвестиции",
        "note": "Акции и фонды",
        "icon": "bi-graph-up-arrow",
        "group": "asset",
        "hue": "#a99bb0",
        "balance_label": "Стоимость портфеля",
        "limit_label": "Лимит",
    },
}

KIND_CHOICES = [(key, meta["label"]) for key, meta in KINDS.items()]
DEFAULT_KIND = KIND_DEBIT
LIABILITY_KINDS = {key for key, meta in KINDS.items() if meta["group"] == "liability"}


def kind_meta(kind: str) -> dict[str, str]:
    """Описание вида продукта; неизвестный вид показываем как дебетовую карту."""
    return KINDS.get(kind, KINDS[DEFAULT_KIND])


def is_liability(kind: str) -> bool:
    return kind in LIABILITY_KINDS


def rate_text(rate) -> str:
    """12.5 -> «12,5»; None -> пустая строка."""
    if rate is None:
        return ""
    text = f"{float(rate):.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def build_view(account) -> dict:
    """Данные одной карточки продукта для шаблона."""
    meta = kind_meta(account.kind)
    return {
        "id": account.id,
        "kind": account.kind,
        "kind_label": meta["label"],
        "kind_short": meta["short"],
        "note": meta["note"],
        "icon": meta["icon"],
        "group": meta["group"],
        "hue": meta["hue"],
        "title": account.title,
        "institution": account.institution,
        "balance_cents": account.balance_cents,
        "limit_cents": account.limit_cents,
        "rate": account.rate,
        "rate_text": rate_text(account.rate),
        "opened_at": account.opened_at,
        "is_primary": account.is_primary,
        "is_liability": meta["group"] == "liability",
        "balance_label": meta["balance_label"],
    }


def view_all(accounts) -> list[dict]:
    return [build_view(account) for account in accounts]


def summarize(items) -> dict:
    """Итоги по продуктам: активы, обязательства и чистый капитал."""
    assets = sum(item["balance_cents"] for item in items if item["group"] == "asset")
    debts = sum(item["balance_cents"] for item in items if item["group"] == "liability")
    count = len(items)
    if count % 10 == 1 and count % 100 != 11:
        count_word = "продукт"
    elif 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        count_word = "продукта"
    else:
        count_word = "продуктов"
    return {"assets": assets, "debts": debts, "net": assets - debts, "count": count, "count_word": count_word}
