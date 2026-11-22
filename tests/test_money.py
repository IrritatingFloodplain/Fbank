import pytest

from app.money import AmountError, format_amount, format_eur, parse_amount


@pytest.mark.parametrize(
    "raw, cents",
    [("12", 1200), ("12,5", 1250), ("12.50", 1250), ("0,01", 1), (" 1 234,56 ", 123456), ("1234.5€", 123450)],
)
def test_parse_amount_valid(raw, cents):
    assert parse_amount(raw) == cents


@pytest.mark.parametrize(
    "raw", ["", None, "abc", "0", "0,00", "-5", "-0,01", "1,234", "1e3", "12,", ",5", "1,2,3", "99999999999"]
)
def test_parse_amount_invalid(raw):
    with pytest.raises(AmountError):
        parse_amount(raw)


def test_no_float_rounding_errors():
    # 0.1 + 0.2 в float даёт 0.30000000000000004; в центах — ровно 30.
    assert parse_amount("0,1") + parse_amount("0,2") == parse_amount("0,3") == 30


def test_formatting():
    assert format_amount(123456) == "1 234,56"
    assert format_eur(5) == "0,05 €"
    assert format_amount(-250) == "-2,50"
