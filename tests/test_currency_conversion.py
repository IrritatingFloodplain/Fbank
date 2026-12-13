"""Пересчёт сумм по актуальному курсу при смене валюты (сеть подменяется)."""
import pytest

from app import rates
from app.extensions import db
from app.models import Budget, Transaction, User
from app.rates import RateError

from .conftest import add_tx

PAYLOAD = {
    "result": "success",
    "time_last_update_unix": 1761350400,
    "rates": {"EUR": 1, "RUB": 100.0, "USD": 1.25, "KRW": 1500},
}


@pytest.fixture()
def fake_rates(monkeypatch):
    calls = []

    def fake(base):
        calls.append(base)
        return PAYLOAD

    rates._cache.clear()
    monkeypatch.setattr(rates, "_download", fake)
    yield calls
    rates._cache.clear()


def _amounts(app, username=None):
    with app.app_context():
        query = db.session.query(Transaction)
        return sorted(t.amount_cents for t in query.all())


def _currency(app, name="alice"):
    with app.app_context():
        return db.session.query(User).filter_by(username=name).one().currency


def test_convert_eur_to_rub_updates_transactions_and_budgets(app, user_client, fake_rates):
    add_tx(user_client, app, "alice", "expense", "10,00", "Продукты")
    add_tx(user_client, app, "alice", "income", "1234,56", "Зарплата")
    user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-10", "amount": "200"})

    r = user_client.post("/settings/currency", data={"currency": "RUB", "convert": "y"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Суммы пересчитаны по курсу 1 EUR = 100 RUB" in html and "операций — 2, бюджетов — 1" in html
    assert _currency(app) == "RUB"
    assert _amounts(app) == [100000, 12345600]
    with app.app_context():
        assert db.session.query(Budget).one().amount_cents == 2000000
    assert fake_rates == ["EUR"]
    assert "1\u00a0000,00\u00a0₽" in user_client.get("/transactions/").get_data(as_text=True)


def test_cross_conversion_uses_old_currency_as_base(app, user_client, fake_rates):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты")
    user_client.post("/settings/currency", data={"currency": "USD", "convert": "y"})
    assert _amounts(app) == [1250]  # 10 EUR * 1.25
    assert fake_rates == ["EUR"]


def test_currency_change_always_converts_even_without_checkbox(app, user_client, fake_rates):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты")
    r = user_client.post("/settings/currency", data={"currency": "RUB"}, follow_redirects=True)
    assert "Суммы пересчитаны по курсу 1 EUR = 100 RUB" in r.get_data(as_text=True)
    assert _amounts(app) == [100000] and _currency(app) == "RUB"
    assert fake_rates == ["EUR"]


def test_same_currency_is_noop(app, user_client, fake_rates):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты")
    user_client.post("/settings/currency", data={"currency": "EUR", "convert": "y"})
    assert _amounts(app) == [1000] and fake_rates == []


def test_rate_failure_changes_nothing(app, user_client, monkeypatch):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты")

    def broken(base):
        raise RateError("Не удалось получить курс валют: нет связи с сервисом.")

    rates._cache.clear()
    monkeypatch.setattr(rates, "_download", broken)
    r = user_client.post("/settings/currency", data={"currency": "RUB", "convert": "y"})
    assert "нет связи с сервисом" in r.get_data(as_text=True)
    assert _amounts(app) == [1000] and _currency(app) == "EUR"


def test_unknown_pair_rate_changes_nothing(app, user_client, fake_rates):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты")
    user_client.post("/settings/currency", data={"currency": "BYN", "convert": "y"})  # BYN нет в ответе
    assert _amounts(app) == [1000] and _currency(app) == "EUR"


def test_other_users_amounts_untouched(app, user_client, other_client, fake_rates):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты")
    add_tx(other_client, app, "bob", "expense", "20", "Продукты")
    user_client.post("/settings/currency", data={"currency": "RUB", "convert": "y"})
    assert _amounts(app) == [2000, 100000]
    assert _currency(app, "bob") == "EUR"


def test_tiny_amounts_never_become_zero(app, user_client, monkeypatch):
    payload = {"result": "success", "rates": {"KRW": 0.001}}
    rates._cache.clear()
    monkeypatch.setattr(rates, "_download", lambda base: payload)
    add_tx(user_client, app, "alice", "expense", "0,01", "Продукты")
    user_client.post("/settings/currency", data={"currency": "KRW", "convert": "y"})
    assert _amounts(app) == [1]
    rates._cache.clear()


def test_currency_converter_lists_all_project_currencies(user_client):
    response = user_client.get('/converter/')
    html = response.get_data(as_text=True)
    for code in ('EUR', 'USD', 'RUB', 'KZT', 'BYN', 'CNY', 'UAH', 'KRW'):
        assert f'value="{code}"' in html
    assert 'Конвертер валют' in html


def test_currency_converter_calculates_and_shows_rate(user_client, monkeypatch):
    from decimal import Decimal
    from app.rates import Rate
    import datetime as dt

    monkeypatch.setattr(
        "app.routes.currency_converter.get_rate",
        lambda source, target: Rate(source, target, Decimal('1.25'), dt.date(2026, 11, 20)),
    )
    response = user_client.post('/converter/', data={
        'amount': '100,50', 'source': 'EUR', 'target': 'USD'
    })
    html = response.get_data(as_text=True)
    assert '125,63 $' in html
    assert '1 EUR = 1.25 USD' in html


def test_currency_change_converts_both_mortgage_amounts(app, user_client, fake_rates):
    from app.models import Account, User
    from app.extensions import db

    with app.app_context():
        user = db.session.query(User).filter_by(username="alice").one()
        mortgage = Account(
            user_id=user.id,
            kind="mortgage",
            title="Ипотека",
            institution="Банк",
            balance_cents=100,       # остаток долга: 1 EUR
            limit_cents=1111100,     # сумма ипотеки: 11 111 EUR
        )
        db.session.add(mortgage)
        db.session.commit()
        account_id = mortgage.id

    response = user_client.post(
        "/settings/currency", data={"currency": "RUB"}, follow_redirects=True
    )
    assert "Суммы пересчитаны по курсу" in response.get_data(as_text=True)
    with app.app_context():
        mortgage = db.session.get(Account, account_id)
        assert mortgage.balance_cents == 10000
        assert mortgage.limit_cents == 111110000
