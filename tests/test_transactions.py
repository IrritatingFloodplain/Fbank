import datetime as dt

import pytest

from app.extensions import db
from app.models import Transaction
from app.services import get_totals

from .conftest import add_tx, category_id


def user_id(app, username="alice"):
    from app.models import User

    with app.app_context():
        return db.session.query(User).filter_by(username=username).one().id


def test_add_income_and_expense_and_balance(app, user_client):
    add_tx(user_client, app, "alice", "income", "1000", "Зарплата")
    add_tx(user_client, app, "alice", "expense", "249,99", "Продукты")
    with app.app_context():
        totals = get_totals(user_id(app))
        assert totals.income == 100000
        assert totals.expense == 24999
        assert totals.balance == 75001
    page = user_client.get("/").get_data(as_text=True)
    assert "750,01" in page


def test_dashboard_month_totals(app, user_client):
    today = dt.date.today()
    old = today.replace(day=1) - dt.timedelta(days=40)
    add_tx(user_client, app, "alice", "income", "500", "Зарплата", today)
    add_tx(user_client, app, "alice", "expense", "100", "Продукты", old)
    with app.app_context():
        uid = user_id(app)
        month_start = today.replace(day=1)
        month = get_totals(uid, month_start, today)
        assert (month.income, month.expense) == (50000, 0)
        assert get_totals(uid).expense == 10000


@pytest.mark.parametrize("amount", ["-10", "0", "0,00", "abc", "", "1,234", "100000000000"])
def test_invalid_amounts_rejected(app, user_client, amount):
    response = add_tx(user_client, app, "alice", "expense", amount, "Продукты")
    assert response.status_code == 200
    with app.app_context():
        assert db.session.query(Transaction).count() == 0


def test_negative_amount_message(app, user_client):
    response = add_tx(user_client, app, "alice", "expense", "-5", "Продукты")
    assert "Сумма должна быть больше нуля" in response.get_data(as_text=True)


def test_category_kind_must_match(app, user_client):
    cid = category_id(app, "alice", "Зарплата", "income")
    response = user_client.post(
        "/transactions/add",
        data={"kind": "expense", "amount": "10", "category_id": cid, "date": "2026-01-01", "comment": ""},
    )
    assert "Тип категории не совпадает" in response.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(Transaction).count() == 0


def test_invalid_date_rejected(app, user_client):
    cid = category_id(app, "alice", "Продукты", "expense")
    response = user_client.post(
        "/transactions/add",
        data={"kind": "expense", "amount": "10", "category_id": cid, "date": "31.02.2026", "comment": ""},
    )
    assert "формате ГГГГ-ММ-ДД" in response.get_data(as_text=True)


def test_edit_transaction(app, user_client):
    add_tx(user_client, app, "alice", "expense", "50", "Продукты", comment="старый")
    with app.app_context():
        tx = db.session.query(Transaction).one()
        tx_id = tx.id
    new_cat = category_id(app, "alice", "Транспорт", "expense")
    response = user_client.post(
        f"/transactions/{tx_id}/edit",
        data={"kind": "expense", "amount": "75,25", "category_id": new_cat, "date": "2026-03-05", "comment": "новый"},
        follow_redirects=True,
    )
    assert "Операция обновлена" in response.get_data(as_text=True)
    with app.app_context():
        tx = db.session.get(Transaction, tx_id)
        assert tx.amount_cents == 7525
        assert tx.category_id == new_cat
        assert tx.date == dt.date(2026, 3, 5)
        assert tx.comment == "новый"


def test_edit_form_prefilled(app, user_client):
    add_tx(user_client, app, "alice", "expense", "12,30", "Продукты")
    with app.app_context():
        tx_id = db.session.query(Transaction).one().id
    html = user_client.get(f"/transactions/{tx_id}/edit").get_data(as_text=True)
    assert 'value="12,30"' in html


def test_delete_transaction(app, user_client):
    add_tx(user_client, app, "alice", "expense", "50", "Продукты")
    with app.app_context():
        tx_id = db.session.query(Transaction).one().id
    response = user_client.post(f"/transactions/{tx_id}/delete", follow_redirects=True)
    assert "Операция удалена" in response.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(Transaction).count() == 0


def test_delete_requires_post(app, user_client):
    add_tx(user_client, app, "alice", "expense", "50", "Продукты")
    with app.app_context():
        tx_id = db.session.query(Transaction).one().id
    assert user_client.get(f"/transactions/{tx_id}/delete").status_code == 405


def test_filter_by_dates_kind_category(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 1, 10), "jan-food")
    add_tx(user_client, app, "alice", "expense", "20", "Транспорт", dt.date(2026, 2, 10), "feb-taxi")
    add_tx(user_client, app, "alice", "income", "300", "Зарплата", dt.date(2026, 2, 15), "feb-salary")

    html = user_client.get("/transactions/?date_from=2026-02-01&date_to=2026-02-28").get_data(as_text=True)
    assert "feb-taxi" in html and "feb-salary" in html and "jan-food" not in html

    html = user_client.get("/transactions/?kind=income").get_data(as_text=True)
    assert "feb-salary" in html and "feb-taxi" not in html

    cid = category_id(app, "alice", "Продукты", "expense")
    html = user_client.get(f"/transactions/?category_id={cid}").get_data(as_text=True)
    assert "jan-food" in html and "feb-taxi" not in html


def test_filter_boundaries_inclusive(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 2, 1), "first-day")
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 2, 28), "last-day")
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 3, 1), "next-month")
    html = user_client.get("/transactions/?date_from=2026-02-01&date_to=2026-02-28").get_data(as_text=True)
    assert "first-day" in html and "last-day" in html and "next-month" not in html


def test_invalid_filter_values_do_not_crash(user_client):
    response = user_client.get("/transactions/?date_from=oops&category_id=x&page=-4&sort=hack")
    assert response.status_code == 200
    response = user_client.get("/transactions/?date_from=2026-05-01&date_to=2026-01-01")
    assert "позже даты окончания" in response.get_data(as_text=True)


def test_sorting_by_amount_and_date(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 1, 1), "small-old")
    add_tx(user_client, app, "alice", "expense", "90", "Продукты", dt.date(2026, 1, 2), "big-mid")
    add_tx(user_client, app, "alice", "expense", "50", "Продукты", dt.date(2026, 1, 3), "mid-new")

    def order(sort):
        html = user_client.get(f"/transactions/?sort={sort}").get_data(as_text=True)
        names = ["small-old", "big-mid", "mid-new"]
        return sorted(names, key=lambda n: html.index(n))

    assert order("amount_desc") == ["big-mid", "mid-new", "small-old"]
    assert order("amount_asc") == ["small-old", "mid-new", "big-mid"]
    assert order("date_desc") == ["mid-new", "big-mid", "small-old"]
    assert order("date_asc") == ["small-old", "big-mid", "mid-new"]


def test_pagination(app, user_client):
    for i in range(20):
        add_tx(user_client, app, "alice", "expense", "1", "Продукты", dt.date(2026, 1, 1) + dt.timedelta(days=i), f"row{i:02d}")
    page1 = user_client.get("/transactions/").get_data(as_text=True)
    page2 = user_client.get("/transactions/?page=2").get_data(as_text=True)
    assert "row19" in page1 and "row00" not in page1
    assert "row00" in page2 and "row19" not in page2
    assert user_client.get("/transactions/?page=999").status_code == 200


def test_xss_in_comment_is_escaped(app, user_client):
    add_tx(user_client, app, "alice", "expense", "5", "Продукты", comment="<script>alert(1)</script>")
    for url in ["/transactions/", "/"]:
        html = user_client.get(url).get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_comment_too_long(app, user_client):
    response = add_tx(user_client, app, "alice", "expense", "5", "Продукты", comment="x" * 300)
    assert "не более 255 символов" in response.get_data(as_text=True)
