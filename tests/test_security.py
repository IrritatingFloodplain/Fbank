"""Изоляция данных пользователей и защита от подмены ID."""
from app.extensions import db
from app.models import Budget, Category, Transaction, User

from .conftest import add_tx, category_id, csrf_token_from, register


def _tx_id(app):
    with app.app_context():
        return db.session.query(Transaction).one().id


def test_cannot_view_edit_or_delete_foreign_transaction(app, user_client, other_client):
    add_tx(user_client, app, "alice", "expense", "50", "Продукты", comment="secret-note")
    tx_id = _tx_id(app)

    assert other_client.get(f"/transactions/{tx_id}/edit").status_code == 404
    bob_cat = category_id(app, "bob", "Продукты", "expense")
    r = other_client.post(
        f"/transactions/{tx_id}/edit",
        data={"kind": "expense", "amount": "1", "category_id": bob_cat, "date": "2026-01-01", "comment": "hacked"},
    )
    assert r.status_code == 404
    assert other_client.post(f"/transactions/{tx_id}/delete").status_code == 404

    with app.app_context():
        tx = db.session.get(Transaction, tx_id)
        assert tx is not None and tx.amount_cents == 5000 and tx.comment == "secret-note"


def test_foreign_transactions_not_listed_or_counted(app, user_client, other_client):
    add_tx(user_client, app, "alice", "expense", "50", "Продукты", comment="alice-only")
    html = other_client.get("/transactions/").get_data(as_text=True)
    assert "alice-only" not in html
    assert "alice-only" not in other_client.get("/").get_data(as_text=True)


def test_cannot_use_foreign_category_in_transaction(app, user_client, other_client):
    bob_cat = category_id(app, "bob", "Продукты", "expense")
    r = user_client.post(
        "/transactions/add",
        data={"kind": "expense", "amount": "10", "category_id": bob_cat, "date": "2026-01-01", "comment": ""},
    )
    assert r.status_code == 200
    with app.app_context():
        assert db.session.query(Transaction).count() == 0


def test_cannot_touch_foreign_category(app, user_client, other_client):
    other_client.post("/categories/create", data={"name": "Секрет", "kind": "expense"})
    secret = category_id(app, "bob", "Секрет", "expense")
    assert user_client.get(f"/categories/{secret}/edit").status_code == 404
    assert user_client.post(f"/categories/{secret}/edit", data={"name": "Взлом"}).status_code == 404
    assert user_client.post(f"/categories/{secret}/delete").status_code == 404
    with app.app_context():
        assert db.session.get(Category, secret).name == "Секрет"


def test_cannot_touch_foreign_budget(app, user_client, other_client):
    other_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "100"})
    with app.app_context():
        budget_id = db.session.query(Budget).one().id
    assert user_client.get(f"/budgets/{budget_id}/edit").status_code == 404
    assert user_client.post(f"/budgets/{budget_id}/edit", data={"amount": "1"}).status_code == 404
    assert user_client.post(f"/budgets/{budget_id}/delete").status_code == 404
    with app.app_context():
        assert db.session.get(Budget, budget_id).amount_cents == 10000


def test_foreign_budget_not_visible(app, user_client, other_client):
    other_client.post("/budgets/save", data={"category_id": 0, "month": "2026-01", "amount": "123"})
    html = user_client.get("/budgets/?month=2026-01").get_data(as_text=True)
    assert "123,00" not in html


def test_nonexistent_ids_return_404(user_client):
    assert user_client.get("/transactions/99999/edit").status_code == 404
    assert user_client.get("/nope").status_code == 404
    assert "Страница не найдена" in user_client.get("/nope").get_data(as_text=True)


def test_csrf_enforced(app):
    strict = app.test_client()
    app.config["WTF_CSRF_ENABLED"] = True
    r = strict.post(
        "/register",
        data={"username": "eve", "email": "eve@example.com", "password": "Passw0rd123", "confirm": "Passw0rd123"},
    )
    assert r.status_code == 400
    with app.app_context():
        assert db.session.query(User).filter_by(username="eve").count() == 0

    # С корректным токеном форма принимается.
    page = strict.get("/register").get_data(as_text=True)
    token = csrf_token_from(page)
    assert token
    r = strict.post(
        "/register",
        data={
            "username": "eve", "email": "eve@example.com", "password": "Passw0rd123",
            "confirm": "Passw0rd123", "csrf_token": token,
        },
    )
    assert r.status_code == 302


def test_passwords_are_hashed(app, user_client):
    with app.app_context():
        user = db.session.query(User).filter_by(username="alice").one()
        assert "Passw0rd123" not in user.password_hash
        assert user.check_password("Passw0rd123") and not user.check_password("wrong")


def test_security_headers(user_client):
    r = user_client.get("/")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in r.headers
