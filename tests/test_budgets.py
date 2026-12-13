import datetime as dt

import pytest

from app.extensions import db
from app.models import Budget, User
from app.services import budget_statuses, evaluate_budget, set_budget

from .conftest import add_tx, category_id

JAN = dt.date(2026, 1, 15)


def uid(app, name="alice"):
    with app.app_context():
        return db.session.query(User).filter_by(username=name).one().id


@pytest.mark.parametrize(
    "amount, spent, state",
    [
        (10000, 0, "ok"),
        (10000, 7999, "ok"),
        (10000, 8000, "warning"),  # ровно 80%
        (10000, 9999, "warning"),
        (10000, 10000, "warning"),  # ровно 100% — ещё не превышение
        (10000, 10001, "over"),
    ],
)
def test_evaluate_budget_thresholds(amount, spent, state):
    assert evaluate_budget(amount, spent)[1] == state


def test_evaluate_budget_percent():
    assert evaluate_budget(20000, 5000)[0] == 25.0
    assert evaluate_budget(10000, 15000)[0] == 150.0


def test_budget_calculation_from_real_expenses(app, user_client):
    add_tx(user_client, app, "alice", "expense", "60", "Продукты", JAN)
    add_tx(user_client, app, "alice", "expense", "30", "Продукты", JAN)
    add_tx(user_client, app, "alice", "expense", "50", "Транспорт", JAN)
    add_tx(user_client, app, "alice", "expense", "999", "Продукты", dt.date(2026, 2, 3))  # другой месяц
    add_tx(user_client, app, "alice", "income", "5000", "Зарплата", JAN)  # доходы не считаются

    food = category_id(app, "alice", "Продукты", "expense")
    user_client.post("/budgets/save", data={"category_id": food, "month": "2026-01", "amount": "100"})
    user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "200"})

    with app.app_context():
        statuses = {s.title: s for s in budget_statuses(uid(app), 2026, 1)}
    total = statuses["Общий бюджет на месяц"]
    assert (total.spent, total.remaining, total.state) == (14000, 6000, "ok")
    food_status = statuses["Продукты"]
    assert (food_status.spent, food_status.remaining, food_status.state) == (9000, 1000, "warning")
    assert food_status.percent == 90.0


def test_budget_exceeded_message(app, user_client):
    add_tx(user_client, app, "alice", "expense", "150", "Продукты", JAN)
    user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "100"})
    html = user_client.get("/budgets/?month=2026-01").get_data(as_text=True)
    assert "Бюджет превышен на 50,00" in html
    assert "Перерасход" in html


def test_budget_warning_message_at_80_percent(app, user_client):
    add_tx(user_client, app, "alice", "expense", "80", "Продукты", JAN)
    user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "100"})
    html = user_client.get("/budgets/?month=2026-01").get_data(as_text=True)
    assert "бюджет почти исчерпан" in html


def test_budget_upsert_keeps_single_row(app, user_client):
    for amount in ("100", "250"):
        user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": amount})
    with app.app_context():
        rows = db.session.query(Budget).all()
        assert len(rows) == 1 and rows[0].amount_cents == 25000


def test_budget_validation(app, user_client):
    income_cat = category_id(app, "alice", "Зарплата", "income")
    r = user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "-5"})
    assert "больше нуля" in r.get_data(as_text=True)
    r = user_client.post("/budgets/save", data={"category_id": 0, "month": "bad", "amount": "5"})
    assert "формате ГГГГ-ММ" in r.get_data(as_text=True)
    r = user_client.post("/budgets/save", data={"category_id": income_cat, "month": "2026-01", "amount": "5"})
    assert r.status_code == 200
    with app.app_context():
        assert db.session.query(Budget).count() == 0


def test_set_budget_rejects_income_and_foreign_category(app, user_client, other_client):
    income_cat = category_id(app, "alice", "Зарплата", "income")
    bob_cat = category_id(app, "bob", "Продукты", "expense")
    from app.services import ServiceError

    with app.app_context():
        for cid in (income_cat, bob_cat):
            with pytest.raises(ServiceError):
                set_budget(uid(app), cid, 2026, 1, 1000)


def test_edit_and_delete_budget(app, user_client):
    user_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "100"})
    with app.app_context():
        budget_id = db.session.query(Budget).one().id
    r = user_client.post(f"/budgets/{budget_id}/edit", data={"amount": "300"}, follow_redirects=True)
    assert "Бюджет обновлён" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Budget, budget_id).amount_cents == 30000
    r = user_client.post(f"/budgets/{budget_id}/delete", follow_redirects=True)
    assert "Бюджет удалён" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(Budget).count() == 0


def test_dashboard_shows_budget_alert(app, user_client):
    today = dt.date.today()
    add_tx(user_client, app, "alice", "expense", "150", "Продукты", today)
    user_client.post(
        "/budgets/save", data={"category_id": 0, "month": f"{today.year}-{today.month:02d}", "amount": "100"}
    )
    assert "Бюджет превышен" in user_client.get("/").get_data(as_text=True)
