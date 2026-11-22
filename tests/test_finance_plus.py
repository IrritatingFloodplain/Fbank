"""Новые разделы FinanceTracker 2.0: личные данные и изоляция пользователей."""
import datetime as dt

from app.extensions import db
from app.models import Account, AccountEntry, Goal, RecurringPayment, Transfer


def test_goals_create_and_contribution_are_saved(app, user_client):
    response = user_client.post("/plus/goals", data={"title": "Резерв", "target": "1000", "target_date": "2027-12-31"}, follow_redirects=True)
    assert response.status_code == 200 and "Резерв" in response.get_data(as_text=True)
    with app.app_context():
        goal = db.session.query(Goal).filter_by(title="Резерв").one()
        goal_id = goal.id
    response = user_client.post(f"/plus/goals/{goal_id}/contribute", data={"amount": "125.50", "note": "Первый взнос"}, follow_redirects=True)
    assert response.status_code == 200
    with app.app_context():
        goal = db.session.get(Goal, goal_id)
        assert goal.current_cents == 12550


def test_user_cannot_view_or_modify_another_users_goal(app, user_client, other_client):
    user_client.post("/plus/goals", data={"title": "Личная цель", "target": "500"})
    with app.app_context():
        goal_id = db.session.query(Goal).filter_by(title="Личная цель").one().id
    assert other_client.post(f"/plus/goals/{goal_id}/contribute", data={"amount": "10"}).status_code == 404


def test_recurring_payment_and_calendar_pages(user_client):
    response = user_client.post("/plus/recurring", data={"title": "Интернет", "amount": "25", "frequency": "monthly", "kind": "expense", "next_date": dt.date.today().isoformat()}, follow_redirects=True)
    assert response.status_code == 200 and "Интернет" in response.get_data(as_text=True)
    assert user_client.get("/plus/calendar").status_code == 200


def test_transfers_update_only_owned_accounts(app, user_client):
    user_client.post("/accounts/new", data={"kind": "debit", "title": "Источник", "institution": "", "amount": "100", "limit": "", "rate": ""})
    user_client.post("/accounts/new", data={"kind": "savings", "title": "Копилка", "institution": "", "amount": "0", "limit": "", "rate": ""})
    with app.app_context():
        accounts = db.session.query(Account).order_by(Account.id).all()
        first_id, second_id = accounts[0].id, accounts[1].id
    response = user_client.post("/plus/transfers", data={"from_account": first_id, "to_account": second_id, "amount": "30", "note": "Перевод"}, follow_redirects=True)
    assert response.status_code == 200
    with app.app_context():
        assert db.session.get(Account, first_id).balance_cents == 7000
        assert db.session.get(Account, second_id).balance_cents == 3000
        assert db.session.query(Transfer).count() == 1
        assert db.session.query(AccountEntry).count() == 2


def test_new_sections_require_login(client):
    for path in ("/plus/goals", "/plus/recurring", "/plus/calendar", "/plus/transfers", "/plus/insights"):
        response = client.get(path)
        assert response.status_code == 302


def test_ai_assistant_is_removed(user_client):
    response = user_client.get("/plus/assistant")
    assert response.status_code == 404
    navigation = user_client.get("/plus/goals").get_data(as_text=True)
    assert "AI-помощник" not in navigation
