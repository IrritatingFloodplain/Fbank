"""Работа с денежными суммами.

Суммы хранятся в базе как целое число центов (amount_cents), поэтому
накопления ошибок округления, свойственных float, не возникает.
"""
import re
from decimal import Decimal

# Максимальная сумма одной операции: 999 999 999,99 €.
MAX_AMOUNT_CENTS = 99_999_999_999

# Допускаются только ASCII-цифры и не более двух знаков после разделителя.
_AMOUNT_RE = re.compile(r"^[0-9]+(?:[.,][0-9]{1,2})?$")


class AmountError(ValueError):
    """Некорректная денежная сумма (сообщение пригодно для показа пользователю)."""


def parse_amount(raw) -> int:
    """Преобразует строку вида «1 234,56» или «12.5» в количество центов.

    Бросает AmountError, если сумма пустая, не число, не больше нуля,
    содержит больше двух знаков после запятой или слишком велика.
    """
    if raw is None:
        raise AmountError("Введите сумму.")
    text = str(raw).strip()
    for junk in (" ", " ", " ", "€", "$", "₽", "₸", "₴", "₩", "¥"):
        text = text.replace(junk, "")
    if not text:
        raise AmountError("Введите сумму.")
    if text.startswith("-"):
        raise AmountError("Сумма должна быть больше нуля.")
    if not _AMOUNT_RE.match(text):
        raise AmountError(
            "Введите сумму числом, например 1234,56 (не более двух знаков после запятой)."
        )
    value = Decimal(text.replace(",", "."))
    cents = int(value * 100)  # знаков после запятой не более двух — потерь нет
    if cents <= 0:
        raise AmountError("Сумма должна быть больше нуля.")
    if cents > MAX_AMOUNT_CENTS:
        raise AmountError("Слишком большая сумма.")
    return cents


def parse_amount_or_zero(raw) -> int:
    """Как parse_amount, но пустое значение и ноль допустимы.

    Используется для остатков на счетах: новая карта может быть с нулевым балансом.
    """
    if raw is None:
        return 0
    text = str(raw).strip()
    if not text:
        return 0
    cleaned = text
    for junk in (" ", " ", " ", "€", "$", "₽", "₸", "₴", "₩", "¥"):
        cleaned = cleaned.replace(junk, "")
    if cleaned in {"0", "0,0", "0,00", "0.0", "0.00"}:
        return 0
    return parse_amount(raw)


def format_amount(cents) -> str:
    """12345 -> «123,45»; тысячи разделяются неразрывным пробелом."""
    cents = int(cents or 0)
    sign = "-" if cents < 0 else ""
    euros, rest = divmod(abs(cents), 100)
    grouped = f"{euros:,}".replace(",", " ")
    return f"{sign}{grouped},{rest:02d}"


# Валюты, доступные пользователю: код -> (название, символ).
# Суммы не конвертируются: валюта лишь определяет, как показываются цифры.
CURRENCIES = {
    "EUR": ("Евро", "€"),
    "USD": ("Доллар США", "$"),
    "RUB": ("Российский рубль", "₽"),
    "KZT": ("Казахстанский тенге", "₸"),
    "BYN": ("Белорусский рубль", "Br"),
    "CNY": ("Китайский юань", "¥"),
    "UAH": ("Украинская гривна", "₴"),
    "KRW": ("Южнокорейская вона", "₩"),
}
DEFAULT_CURRENCY = "EUR"


def currency_symbol(code) -> str:
    return CURRENCIES.get(code, CURRENCIES[DEFAULT_CURRENCY])[1]


def currency_choices() -> list[tuple[str, str]]:
    """Для выпадающих списков: [(код, «Евро (EUR, €)»), ...]."""
    return [(code, f"{name} ({code}, {symbol})") for code, (name, symbol) in CURRENCIES.items()]


def format_money(cents, code=DEFAULT_CURRENCY) -> str:
    """12345, 'USD' -> «123,45 $» (перед символом неразрывный пробел)."""
    return f"{format_amount(cents)}\u00a0{currency_symbol(code)}"


def format_eur(cents) -> str:
    """12345 -> «123,45 €»."""
    return format_money(cents, "EUR")


def amount_for_input(cents) -> str:
    """Значение для поля формы: 12345 -> «123,45» (без пробелов)."""
    cents = int(cents or 0)
    euros, rest = divmod(abs(cents), 100)
    return f"{euros},{rest:02d}"


def cents_to_float(cents) -> float:
    """Только для графиков Chart.js: 12345 -> 123.45."""
    return float(Decimal(int(cents or 0)) / 100)
