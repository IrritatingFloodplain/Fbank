"""Разбор CSV-выписок других банков (чистая логика, без базы данных)."""
import datetime as dt

from app.importer import (
    AMOUNT_SPLIT,
    DATE_MDY,
    ImportFormatError,
    ImportOptions,
    RowError,
    classify_kind,
    decode_bytes,
    detect_delimiter,
    guess_amount_mode,
    guess_mapping,
    parse_date,
    parse_rows,
    parse_signed_amount,
    read_statement,
)


def _raises(exc_type, func, *args):
    try:
        func(*args)
    except exc_type:
        return True
    return False


def test_amount_formats():
    cases = {
        "123,45": 12345,
        "123.45": 12345,
        "-1 234,56": -123456,
        "1\u00a0234,56": 123456,
        "1,234.56": 123456,
        "1.234,56": 123456,
        "(12.50)": -1250,
        "\u221212,5": -1250,
        "12,345": 1234500,   # три знака после единственного разделителя — это тысячи
        "0,125": 13,         # а здесь — дробная часть, округление до центов
        "-45.00 EUR": -4500,
        "€ 7": 700,
        "1'234.50": 123450,
        "1.234.567,89": 123456789,
        "+10": 1000,
    }
    for raw, expected in cases.items():
        assert parse_signed_amount(raw) == expected, raw


def test_amount_errors():
    for raw in ("", "abc", "   ", "-", "99999999999999"):
        assert _raises(RowError, parse_signed_amount, raw), raw


def test_date_formats():
    assert parse_date("2026-10-24") == dt.date(2026, 10, 24)
    assert parse_date("24.10.2026") == dt.date(2026, 10, 24)
    assert parse_date("24/10/2026") == dt.date(2026, 10, 24)
    assert parse_date("24.10.26") == dt.date(2026, 10, 24)
    assert parse_date("24.10.2026 13:45:10") == dt.date(2026, 10, 24)
    assert parse_date("2026-10-24T13:45:10") == dt.date(2026, 10, 24)
    assert parse_date("03/04/2026") == dt.date(2026, 4, 3)
    assert parse_date("03/04/2026", DATE_MDY) == dt.date(2026, 3, 4)


def test_date_errors():
    for raw in ("", "вчера", "31.02.2026", "01.01.1999", "2026-13-01"):
        assert _raises(RowError, parse_date, raw), raw


def test_decode_and_delimiter():
    text = "Дата;Сумма;Описание\n01.10.2026;-100,00;Кофе\n"
    assert decode_bytes(text.encode("utf-8-sig")) == text
    assert decode_bytes(text.encode("cp1251")) == text
    assert decode_bytes(text.encode("utf-16")) == text
    assert detect_delimiter(text) == ";"
    assert detect_delimiter("a,b,c\n1,2,3\n4,5,6\n") == ","
    assert detect_delimiter("a\tb\tc\n1\t2\t3\n") == "\t"


def test_bad_files_rejected():
    assert _raises(ImportFormatError, decode_bytes, b"")
    assert _raises(ImportFormatError, decode_bytes, b"PK\x03\x04\x00\x00binary")
    assert _raises(ImportFormatError, read_statement, b"just one line without columns")
    assert _raises(ImportFormatError, read_statement, "Дата;Сумма\n".encode("utf-8"))


def test_guess_mapping_ru_and_en():
    ru = guess_mapping(["Дата операции", "Сумма операции", "Валюта", "Категория", "Описание"])
    assert (ru["date"], ru["amount"], ru["category"], ru["description"]) == (0, 1, 3, 4)
    en = guess_mapping(["Type", "Started Date", "Completed Date", "Description", "Amount", "Fee", "Currency"])
    assert (en["type"], en["date"], en["description"], en["amount"]) == (0, 2, 3, 4)
    fr = guess_mapping(["Date opération", "Libellé", "Débit", "Crédit"])
    assert (fr["date"], fr["description"], fr["debit"], fr["credit"]) == (0, 1, 2, 3)
    assert guess_amount_mode(fr) == AMOUNT_SPLIT
    assert guess_amount_mode(ru) == "signed"


def test_read_statement_skips_preamble_lines():
    text = (
        "Выписка по счёту 40817...\n"
        "Период: 01.10.2026 - 31.10.2026\n"
        "Дата операции;Сумма;Описание\n"
        "02.10.2026;-250,00;Супермаркет\n"
        "05.10.2026;1 000,00;Возврат\n"
    )
    parsed = read_statement(text.encode("utf-8"))
    assert parsed.headers == ["Дата операции", "Сумма", "Описание"]
    assert len(parsed.rows) == 2


def test_parse_signed_statement():
    text = (
        "Дата;Сумма;Описание;Категория\n"
        "02.10.2026;-250,00;Супермаркет;Продукты\n"
        "05.10.2026;1 000,00;Возврат;\n"
        "07.10.2026;0,00;Нулевая;\n"
        "badдата;-5;Ошибка;\n"
    )
    parsed = read_statement(text.encode("utf-8"))
    options = ImportOptions(mapping=guess_mapping(parsed.headers))
    result = parse_rows(parsed, options)
    assert result.total == 4
    assert result.skipped_zero == 1
    assert result.error_count == 1 and "Строка 5" in result.errors[0]
    first, second = result.rows
    assert (first.kind, first.cents, first.bank_category, first.comment) == ("expense", 25000, "Продукты", "Супермаркет")
    assert (second.kind, second.cents) == ("income", 100000)


def test_parse_split_columns_and_flip():
    text = "Date;Description;Debit;Credit\n2026-10-01;Rent;700,00;\n2026-10-02;Salary;;2500,00\n"
    parsed = read_statement(text.encode("utf-8"))
    mapping = guess_mapping(parsed.headers)
    options = ImportOptions(mapping=mapping, amount_mode=guess_amount_mode(mapping))
    rent, salary = parse_rows(parsed, options).rows
    assert (rent.kind, rent.cents) == ("expense", 70000)
    assert (salary.kind, salary.cents) == ("income", 250000)

    flipped = parse_rows(parsed, ImportOptions(mapping=mapping, amount_mode=AMOUNT_SPLIT, flip_sign=True)).rows
    assert flipped[0].kind == "income" and flipped[1].kind == "expense"


def test_type_column_decides_kind_for_unsigned_amounts():
    text = "Дата;Тип;Сумма\n01.10.2026;Списание;100,00\n02.10.2026;Зачисление;50,00\n03.10.2026;Перевод;10,00\n"
    parsed = read_statement(text.encode("utf-8"))
    rows = parse_rows(parsed, ImportOptions(mapping=guess_mapping(parsed.headers))).rows
    assert [r.kind for r in rows] == ["expense", "income", "income"]  # неизвестный тип — по знаку (плюс = доход)
    assert classify_kind("DEBIT") == "expense" and classify_kind("что-то") is None


def test_options_validation_and_limits():
    parsed = read_statement("Дата;Сумма\n01.10.2026;1\n".encode("utf-8"))
    assert _raises(ImportFormatError, parse_rows, parsed, ImportOptions(mapping={"date": None, "amount": 1}))
    assert _raises(ImportFormatError, parse_rows, parsed, ImportOptions(mapping={"date": 0, "amount": 9}))
    big = "Дата;Сумма\n" + "01.10.2026;1\n" * 5001
    assert _raises(ImportFormatError, read_statement, big.encode("utf-8"))


def test_long_text_is_trimmed_and_whitespace_collapsed():
    text = "Дата;Сумма;Описание;Категория\n01.10.2026;-1;" + ("слово   " * 100) + ";" + ("К" * 100) + "\n"
    parsed = read_statement(text.encode("utf-8"))
    row = parse_rows(parsed, ImportOptions(mapping=guess_mapping(parsed.headers))).rows[0]
    assert len(row.comment) <= 255 and "  " not in row.comment
    assert len(row.bank_category) == 40
