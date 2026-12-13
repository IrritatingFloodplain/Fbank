"""Импорт истории операций из CSV-выписок других банков.

Модуль содержит только разбор файла и не зависит от Flask и базы данных, поэтому его
легко тестировать отдельно. Работа с базой (категории, поиск дубликатов, запись)
находится в app/import_service.py.

Что умеет разбор:
* определяет кодировку (UTF-8 / UTF-16 / Windows-1251) и разделитель (; , табуляция |);
* находит строку заголовков, даже если перед ней есть служебные строки банка;
* сам подбирает колонки по названиям на русском, английском, французском и немецком;
* понимает суммы со знаком, в скобках, с пробелами-разделителями, «1 234,56» и «1,234.56»;
* понимает схему «две колонки» (списание / зачисление);
* понимает даты ГГГГ-ММ-ДД, ДД.ММ.ГГГГ, ДД/ММ/ГГГГ (и ММ/ДД/ГГГГ по выбору) со временем и без.

Автоподбор — эвристика: колонки всегда можно поправить вручную на экране импорта.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_IMPORT_ROWS = 5000
MAX_COMMENT_LEN = 255
MAX_CATEGORY_LEN = 40
MAX_ERRORS_SHOWN = 30
MAX_AMOUNT_CENTS = 99_999_999_999  # как в app/money.py
MIN_YEAR, MAX_YEAR = 2000, 2100

AMOUNT_SIGNED = "signed"  # одна колонка с суммой: минус — расход, плюс — доход
AMOUNT_SPLIT = "split"  # две колонки: списание и зачисление
DATE_DMY = "dmy"
DATE_MDY = "mdy"

FIELDS = ("date", "amount", "debit", "credit", "description", "category", "type")

INCOME = "income"
EXPENSE = "expense"


class ImportFormatError(ValueError):
    """Файл нельзя разобрать (сообщение пригодно для показа пользователю)."""


class RowError(ValueError):
    """Строку нельзя разобрать (сообщение без номера строки)."""


# --------------------------------------------------------------------------
# Названия колонок
# --------------------------------------------------------------------------
# Порядок важен: более точные названия идут раньше.
HEADER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "date": (
        "дата операции", "дата транзакции", "дата платежа", "дата проводки", "дата",
        "transaction date", "booking date", "posting date", "completed date", "started date", "date",
        "date opération", "date operation", "date de l'opération", "date de valeur",
        "buchungstag", "buchungsdatum", "datum",
    ),
    "amount": (
        "сумма операции", "сумма платежа", "сумма в валюте счета", "сумма в валюте счёта", "сумма",
        "amount", "montant", "betrag", "value",
    ),
    "debit": (
        "расход", "списание", "дебет", "debit", "débit", "withdrawal", "withdrawals",
        "paid out", "money out", "soll",
    ),
    "credit": (
        "приход", "зачисление", "кредит", "credit", "crédit", "deposit", "deposits",
        "paid in", "money in", "haben",
    ),
    "description": (
        "назначение платежа", "описание операции", "описание", "назначение", "комментарий", "детали",
        "description", "details", "merchant", "payee", "memo", "note", "reference",
        "libellé", "libelle", "verwendungszweck",
    ),
    "category": ("категория", "category", "catégorie", "categorie", "kategorie"),
    "type": ("тип операции", "вид операции", "тип", "type"),
}

_EXPENSE_WORDS = {"расход", "списание", "дебет", "debit", "débit", "expense", "withdrawal", "soll"}
_INCOME_WORDS = {"доход", "приход", "зачисление", "пополнение", "кредит", "credit", "crédit", "income", "deposit", "haben"}


def normalize_header(value: str) -> str:
    text = (value or "").replace("\ufeff", "").strip().strip("\"'").casefold()
    return re.sub(r"\s+", " ", text)


def _contains_word(haystack: str, needle: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def guess_mapping(headers: list[str]) -> dict[str, int | None]:
    """Подбирает индекс колонки для каждого поля по названиям заголовков."""
    normalized = [normalize_header(h) for h in headers]
    used: set[int] = set()
    mapping: dict[str, int | None] = {name: None for name in FIELDS}
    for name in FIELDS:
        synonyms = HEADER_SYNONYMS[name]
        found = None
        for synonym in synonyms:  # сначала точные совпадения
            for index, header in enumerate(normalized):
                if index not in used and header == synonym:
                    found = index
                    break
            if found is not None:
                break
        if found is None:
            for synonym in synonyms:  # затем вхождение слова
                for index, header in enumerate(normalized):
                    if index not in used and header and _contains_word(header, synonym):
                        found = index
                        break
                if found is not None:
                    break
        if found is not None:
            mapping[name] = found
            used.add(found)
    return mapping


def guess_amount_mode(mapping: dict[str, int | None]) -> str:
    """Две колонки (списание/зачисление) — только если нет единой колонки суммы."""
    if mapping.get("amount") is None and (mapping.get("debit") is not None or mapping.get("credit") is not None):
        return AMOUNT_SPLIT
    return AMOUNT_SIGNED


# --------------------------------------------------------------------------
# Чтение файла
# --------------------------------------------------------------------------
def decode_bytes(raw: bytes) -> str:
    if not raw or not raw.strip():
        raise ImportFormatError("Файл пустой.")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = raw.decode("cp1251")
            except UnicodeDecodeError:
                raise ImportFormatError(
                    "Не удалось определить кодировку. Сохраните выписку как CSV в UTF-8."
                ) from None
    if "\x00" in text:
        raise ImportFormatError("Это не текстовый CSV-файл (похоже на Excel или PDF). Экспортируйте выписку в CSV.")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def detect_delimiter(text: str) -> str:
    sample = "\n".join(text.split("\n")[:60])
    best, best_score = ";", (0, 0)
    for delimiter in (";", "\t", ",", "|"):
        try:
            rows = [r for r in csv.reader(io.StringIO(sample), delimiter=delimiter) if r]
        except csv.Error:
            continue
        counts = [len(r) for r in rows]
        if not counts:
            continue
        common = max(set(counts), key=lambda c: (counts.count(c), c))
        if common < 2:
            continue
        score = (counts.count(common), common)
        if score > best_score:
            best, best_score = delimiter, score
    if best_score == (0, 0):
        raise ImportFormatError("Не удалось найти колонки: в файле нет разделителей (; , табуляция).")
    return best


@dataclass
class ParsedFile:
    text: str
    delimiter: str
    header_index: int
    headers: list[str]
    rows: list[tuple[int, list[str]]]  # (номер записи в файле, ячейки)

    @property
    def width(self) -> int:
        return len(self.headers)


def _find_header_index(records: list[list[str]]) -> int:
    best_index, best_score = 0, 0
    for index, record in enumerate(records[:30]):
        mapped = guess_mapping(record)
        score = sum(1 for value in mapped.values() if value is not None)
        if score > best_score:
            best_index, best_score = index, score
    return best_index if best_score >= 2 else 0


def read_statement(raw: bytes) -> ParsedFile:
    text = decode_bytes(raw)
    delimiter = detect_delimiter(text)
    try:
        records = [[cell.strip() for cell in rec] for rec in csv.reader(io.StringIO(text), delimiter=delimiter)]
    except csv.Error as exc:
        raise ImportFormatError(f"Файл не похож на корректный CSV: {exc}") from None
    numbered = [(i + 1, rec) for i, rec in enumerate(records) if any(rec)]
    if len(numbered) < 2:
        raise ImportFormatError("В файле нет строк с операциями (нужны заголовок и хотя бы одна строка).")
    header_pos = _find_header_index([rec for _, rec in numbered])
    headers = numbered[header_pos][1]
    rows = numbered[header_pos + 1:]
    if len(rows) > MAX_IMPORT_ROWS:
        raise ImportFormatError(f"В файле больше {MAX_IMPORT_ROWS} строк. Разделите выписку на части по периодам.")
    return ParsedFile(text=text, delimiter=delimiter, header_index=header_pos, headers=headers, rows=rows)


# --------------------------------------------------------------------------
# Разбор значений
# --------------------------------------------------------------------------
_DATE_RE = re.compile(r"^(\d{1,4})[./\-](\d{1,2})[./\-](\d{1,4})$")


def parse_date(raw: str, order: str = DATE_DMY) -> dt.date:
    text = (raw or "").strip()
    if not text:
        raise RowError("не указана дата")
    token = text.replace("T", " ").split()[0]
    match = _DATE_RE.match(token)
    if not match:
        raise RowError(f"не удалось разобрать дату «{text[:30]}»")
    a, b, c = match.group(1), match.group(2), match.group(3)
    try:
        if len(a) == 4:
            year, month, day = int(a), int(b), int(c)
        elif len(c) in (2, 4):
            year = int(c) + (2000 if len(c) == 2 else 0)
            day, month = (int(a), int(b)) if order == DATE_DMY else (int(b), int(a))
        else:
            raise RowError(f"не удалось разобрать дату «{text[:30]}»")
        value = dt.date(year, month, day)
    except ValueError:
        raise RowError(f"несуществующая дата «{text[:30]}»") from None
    if not (MIN_YEAR <= value.year <= MAX_YEAR):
        raise RowError(f"дата вне диапазона {MIN_YEAR}–{MAX_YEAR}: «{text[:30]}»")
    return value


def parse_signed_amount(raw: str) -> int:
    """«-1 234,56» -> -123456; «(12.50)» -> -1250; «1,234.50» -> 123450. Возвращает центы со знаком."""
    text = (raw or "").strip()
    if not text:
        raise RowError("пустая сумма")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    text = text.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    if "-" in text:
        negative = True
    cleaned = re.sub(r"[^\d.,]", "", text)  # убираем пробелы любого вида, знаки валют, буквы
    if not re.search(r"\d", cleaned):
        raise RowError(f"в сумме нет числа: «{(raw or '')[:30]}»")

    dots, commas = cleaned.count("."), cleaned.count(",")
    if dots and commas:
        decimal_sep = "." if cleaned.rfind(".") > cleaned.rfind(",") else ","
        thousands = "," if decimal_sep == "." else "."
        cleaned = cleaned.replace(thousands, "").replace(decimal_sep, ".")
    elif dots + commas:
        sep = "." if dots else ","
        count = dots or commas
        if count > 1:
            cleaned = cleaned.replace(sep, "")
        else:
            integer, fraction = cleaned.split(sep)
            if len(fraction) == 3 and integer not in ("", "0"):
                cleaned = integer + fraction  # «12,345» — тысячи, а не три знака после запятой
            else:
                cleaned = (integer or "0") + "." + fraction
    try:
        value = Decimal(cleaned).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise RowError(f"не удалось разобрать сумму «{(raw or '')[:30]}»") from None
    cents = int(value * 100)
    if abs(cents) > MAX_AMOUNT_CENTS:
        raise RowError("слишком большая сумма")
    return -cents if negative else cents


def classify_kind(raw: str) -> str | None:
    word = normalize_header(raw)
    if word in _EXPENSE_WORDS:
        return EXPENSE
    if word in _INCOME_WORDS:
        return INCOME
    return None


def _clean_text(value: str, limit: int) -> str:
    return re.sub(r"\s+", " ", value or "").strip()[:limit]


# --------------------------------------------------------------------------
# Разбор строк
# --------------------------------------------------------------------------
@dataclass
class ImportOptions:
    mapping: dict[str, int | None]
    amount_mode: str = AMOUNT_SIGNED
    date_order: str = DATE_DMY
    flip_sign: bool = False


@dataclass
class ParsedRow:
    line: int
    date: dt.date
    kind: str
    cents: int  # всегда > 0
    comment: str
    bank_category: str


@dataclass
class ParseResult:
    rows: list[ParsedRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    error_count: int = 0
    skipped_zero: int = 0
    total: int = 0


def validate_options(options: ImportOptions, width: int) -> list[str]:
    """Проверка выбранных колонок; возвращает список понятных пользователю ошибок."""
    problems = []
    mapping = options.mapping
    for name, index in mapping.items():
        if index is not None and not (0 <= index < width):
            problems.append("Выбрана несуществующая колонка.")
            break
    if mapping.get("date") is None:
        problems.append("Укажите колонку с датой.")
    if options.amount_mode == AMOUNT_SIGNED:
        if mapping.get("amount") is None:
            problems.append("Укажите колонку с суммой.")
    elif options.amount_mode == AMOUNT_SPLIT:
        if mapping.get("debit") is None and mapping.get("credit") is None:
            problems.append("Укажите колонку списаний и/или зачислений.")
    else:
        problems.append("Неизвестная схема сумм.")
    if options.date_order not in (DATE_DMY, DATE_MDY):
        problems.append("Неизвестный порядок даты.")
    return problems


def _cell(cells: list[str], index: int | None) -> str:
    if index is None or index >= len(cells):
        return ""
    return cells[index]


def _amount_or_zero(text: str) -> int:
    return parse_signed_amount(text) if text.strip() else 0


def _parse_row(cells: list[str], options: ImportOptions) -> tuple[str, int] | None:
    """Возвращает (тип, центы>0) или None, если сумма нулевая."""
    mapping = options.mapping
    if options.amount_mode == AMOUNT_SPLIT:
        debit = abs(_amount_or_zero(_cell(cells, mapping.get("debit"))))
        credit = abs(_amount_or_zero(_cell(cells, mapping.get("credit"))))
        if debit and credit:
            raise RowError("заполнены и списание, и зачисление")
        if debit:
            return (INCOME, debit) if options.flip_sign else (EXPENSE, debit)
        if credit:
            return (EXPENSE, credit) if options.flip_sign else (INCOME, credit)
        return None

    signed = parse_signed_amount(_cell(cells, mapping.get("amount")))
    if signed == 0:
        return None
    declared = classify_kind(_cell(cells, mapping.get("type"))) if mapping.get("type") is not None else None
    if declared and signed > 0:
        kind = declared  # знака нет — тип берём из колонки «Тип»
    else:
        kind = INCOME if signed > 0 else EXPENSE
    if options.flip_sign:
        kind = INCOME if kind == EXPENSE else EXPENSE
    return kind, abs(signed)


def parse_rows(parsed: ParsedFile, options: ImportOptions) -> ParseResult:
    problems = validate_options(options, parsed.width)
    if problems:
        raise ImportFormatError(" ".join(problems))
    result = ParseResult()
    mapping = options.mapping
    for line, cells in parsed.rows:
        result.total += 1
        try:
            date = parse_date(_cell(cells, mapping.get("date")), options.date_order)
            parsed_amount = _parse_row(cells, options)
        except RowError as exc:
            result.error_count += 1
            if len(result.errors) < MAX_ERRORS_SHOWN:
                result.errors.append(f"Строка {line}: {exc}.")
            continue
        if parsed_amount is None:
            result.skipped_zero += 1
            continue
        kind, cents = parsed_amount
        result.rows.append(
            ParsedRow(
                line=line,
                date=date,
                kind=kind,
                cents=cents,
                comment=_clean_text(_cell(cells, mapping.get("description")), MAX_COMMENT_LEN),
                bank_category=_clean_text(_cell(cells, mapping.get("category")), MAX_CATEGORY_LEN),
            )
        )
    return result
