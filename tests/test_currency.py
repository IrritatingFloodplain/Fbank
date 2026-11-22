import pytest

from app.extensions import db
from app.models import User
from app.money import CURRENCIES, format_money

from .conftest import add_tx, register


def test_all_requested_currencies_available():
    assert set(CURRENCIES) == {"EUR", "USD", "RUB", "KZT", "BYN", "CNY", "UAH", "KRW"}


@pytest.mark.parametrize(
    "code, expected",
    [("EUR", "1 234,50 €"), ("USD", "1 234,50 $"), ("RUB", "1 234,50 ₽"),
     ("KZT", "1 234,50 ₸"), ("BYN", "1 234,50 Br"), ("CNY", "1 234,50 ¥"),
     ("UAH", "1 234,50 ₴"), ("KRW", "1 234,50 ₩")],
)
def test_format_money(code, expected):
    assert format_money(123450, code) == expected


def test_unknown_currency_falls_back_to_euro():
    assert format_money(100, "XXX").endswith("€")


def test_default_currency_is_euro(app, user_client):
    with app.app_context():
        assert db.session.query(User).filter_by(username="alice").one().currency == "EUR"


def test_register_with_currency(app, client):
    client.post(
        "/register",
        data={"username": "ivan", "email": "ivan@example.com", "password": "Passw0rd123",
              "confirm": "Passw0rd123", "currency": "RUB"},
    )
    with app.app_context():
        assert db.session.query(User).filter_by(username="ivan").one().currency == "RUB"


def test_register_with_invalid_currency_rejected(app, client):
    r = client.post(
        "/register",
        data={"username": "ivan", "email": "ivan@example.com", "password": "Passw0rd123",
              "confirm": "Passw0rd123", "currency": "BTC"},
    )
    assert "Выберите значение из списка" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(User).count() == 0


def test_change_currency_updates_display_and_csv(app, user_client, monkeypatch):
    from decimal import Decimal
    import datetime as dt

    from app.rates import Rate
    from app.routes import settings as settings_routes

    monkeypatch.setattr(
        settings_routes,
        "get_rate",
        lambda source, target: Rate(source, target, Decimal("1.25"), dt.date(2026, 11, 20)),
    )
    add_tx(user_client, app, "alice", "expense", "1234,5", "Продукты", comment="milk")
    assert "1\u00a0234,50\u00a0€" in user_client.get("/transactions/").get_data(as_text=True)

    r = user_client.post("/settings/currency", data={"currency": "USD"}, follow_redirects=True)
    assert "Валюта изменена" in r.get_data(as_text=True)

    page = user_client.get("/transactions/").get_data(as_text=True)
    assert "1\u00a0543,13\u00a0$" in page and "€" not in page.split("<main")[1]
    assert 'data-currency="USD"' in page
    csv_text = user_client.get("/transactions/export.csv").get_data(as_text=True)
    assert "Сумма (USD)" in csv_text
    # Суммы пересчитаны по курсу 1,25.
    assert "1543,13" in csv_text


def test_form_label_shows_currency_sign(app, user_client):
    user_client.post("/settings/currency", data={"currency": "KZT"})
    assert "Сумма, ₸" in user_client.get("/transactions/add").get_data(as_text=True)
    assert "Сумма бюджета, ₸" in user_client.get("/budgets/").get_data(as_text=True)


def test_invalid_currency_in_settings_rejected(app, user_client):
    r = user_client.post("/settings/currency", data={"currency": "BTC"})
    assert "Выберите значение из списка" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(User).filter_by(username="alice").one().currency == "EUR"


def test_currency_is_per_user(app, user_client, other_client):
    user_client.post("/settings/currency", data={"currency": "CNY"})
    with app.app_context():
        assert db.session.query(User).filter_by(username="bob").one().currency == "EUR"
    add_tx(other_client, app, "bob", "expense", "10", "Продукты")
    assert "10,00 €" in other_client.get("/transactions/").get_data(as_text=True)


def test_amount_input_tolerates_currency_symbols(app, user_client):
    r = add_tx(user_client, app, "alice", "expense", "1 500,25 ₽", "Продукты")
    assert "Операция добавлена" in r.get_data(as_text=True)


def test_settings_requires_login(client):
    assert client.post("/settings/currency", data={"currency": "USD"}).status_code == 302
