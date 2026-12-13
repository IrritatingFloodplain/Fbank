"""Курсы валют и пересчёт сумм (чистая логика, сеть подменяется)."""
from decimal import Decimal

from app import rates
from app.rates import RateError, convert_cents, get_rate

PAYLOAD = {"result": "success", "base_code": "EUR", "time_last_update_unix": 1761350400,
           "rates": {"EUR": 1, "RUB": 100.5, "USD": 1.1, "BAD": 0, "TXT": "x"}}


class fake_download:
    """Подмена сетевого запроса на время теста."""

    def __init__(self, payload=None, error=None):
        self.payload, self.error, self.calls = payload, error, []

    def __enter__(self):
        self.original = rates._download
        rates._cache.clear()

        def fake(base):
            self.calls.append(base)
            if self.error:
                raise self.error
            return self.payload

        rates._download = fake
        return self

    def __exit__(self, *exc):
        rates._download = self.original
        rates._cache.clear()


def _raises(func, *args):
    try:
        func(*args)
    except RateError:
        return True
    return False


def test_get_rate_parses_value_and_date():
    with fake_download(PAYLOAD):
        rate = get_rate("eur", "rub")
    assert (rate.base, rate.target, rate.value) == ("EUR", "RUB", Decimal("100.5"))
    assert str(rate.updated) == "2025-10-25" and rate.value_text == "100.5"


def test_same_currency_needs_no_network():
    with fake_download(error=RateError("no net")) as fake:
        assert get_rate("USD", "USD").value == 1 and fake.calls == []


def test_rates_are_cached_for_an_hour():
    with fake_download(PAYLOAD) as fake:
        get_rate("EUR", "RUB", now=1000.0)
        get_rate("EUR", "USD", now=1000.0 + 3599)
        assert fake.calls == ["EUR"]
        get_rate("EUR", "USD", now=1000.0 + 3601)
        assert fake.calls == ["EUR", "EUR"]


def test_errors_are_reported():
    with fake_download(PAYLOAD):
        for target in ("BAD", "TXT", "XXX"):
            assert _raises(get_rate, "EUR", target), target
    with fake_download({"result": "error"}):
        assert _raises(get_rate, "EUR", "RUB")
    with fake_download(["not", "a", "dict"]):
        assert _raises(get_rate, "EUR", "RUB")
    with fake_download(error=RateError("нет связи")):
        assert _raises(get_rate, "EUR", "RUB")


def test_convert_cents_rounding_and_minimum():
    assert convert_cents(1000, Decimal("100.5")) == 100500
    assert convert_cents(333, Decimal("0.5")) == 167      # 166.5 -> 167 (половина вверх)
    assert convert_cents(1, Decimal("0.001")) == 1        # не меньше одного цента
    assert convert_cents(123456, Decimal("1")) == 123456
    assert convert_cents(5, Decimal("0.0001")) == 1
