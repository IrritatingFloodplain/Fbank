from app.extensions import db
from app.models import Budget, Category, Transaction, User

from .conftest import add_tx, category_id


def test_create_category_and_uniqueness(app, user_client):
    r = user_client.post("/categories/create", data={"name": "Хобби", "kind": "expense"}, follow_redirects=True)
    assert "Категория добавлена" in r.get_data(as_text=True)
    # Дубликат (в том числе с другим регистром) запрещён.
    r = user_client.post("/categories/create", data={"name": "хобби", "kind": "expense"})
    assert "уже существует" in r.get_data(as_text=True)
    # Стандартное название тоже занято.
    r = user_client.post("/categories/create", data={"name": "продукты", "kind": "expense"})
    assert "уже существует" in r.get_data(as_text=True)
    # Такое же имя в другом типе — допустимо.
    r = user_client.post("/categories/create", data={"name": "Хобби", "kind": "income"}, follow_redirects=True)
    assert "Категория добавлена" in r.get_data(as_text=True)


def test_empty_and_long_category_name(user_client):
    r = user_client.post("/categories/create", data={"name": "   ", "kind": "expense"})
    assert "Введите название категории" in r.get_data(as_text=True)
    r = user_client.post("/categories/create", data={"name": "я" * 41, "kind": "expense"})
    assert "не более 40 символов" in r.get_data(as_text=True)


def test_same_names_allowed_for_different_users(app, user_client, other_client):
    # У bob уже есть «Продукты» — у каждого пользователя свои категории.
    with app.app_context():
        assert db.session.query(Category).filter_by(name="Продукты").count() == 2


def test_rename_category(app, user_client):
    cid = category_id(app, "alice", "Прочее", "expense")
    r = user_client.post(f"/categories/{cid}/edit", data={"name": "Разное"}, follow_redirects=True)
    assert "Категория переименована" in r.get_data(as_text=True)
    r = user_client.post(f"/categories/{cid}/edit", data={"name": "Продукты"})
    assert "уже существует" in r.get_data(as_text=True)


def test_delete_default_category_forbidden(app, user_client):
    cid = category_id(app, "alice", "Прочее", "expense")
    r = user_client.post(f"/categories/{cid}/delete", follow_redirects=True)
    assert "Стандартные категории удалить нельзя" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Category, cid) is not None


def test_delete_empty_custom_category(app, user_client):
    user_client.post("/categories/create", data={"name": "Хобби", "kind": "expense"})
    cid = category_id(app, "alice", "Хобби", "expense")
    r = user_client.post(f"/categories/{cid}/delete", follow_redirects=True)
    assert "Категория удалена" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Category, cid) is None


def test_delete_category_with_transactions_requires_reassignment(app, user_client):
    user_client.post("/categories/create", data={"name": "Хобби", "kind": "expense"})
    add_tx(user_client, app, "alice", "expense", "40", "Хобби")
    hobby = category_id(app, "alice", "Хобби", "expense")

    r = user_client.post(f"/categories/{hobby}/delete", follow_redirects=True)
    assert "Выберите категорию, в которую их перенести" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Category, hobby) is not None
        assert db.session.query(Transaction).count() == 1


def test_delete_category_reassigns_transactions(app, user_client):
    user_client.post("/categories/create", data={"name": "Хобби", "kind": "expense"})
    add_tx(user_client, app, "alice", "expense", "40", "Хобби")
    hobby = category_id(app, "alice", "Хобби", "expense")
    other = category_id(app, "alice", "Прочее", "expense")
    user_client.post("/budgets/save", data={"category_id": hobby, "month": "2026-01", "amount": "50"})

    r = user_client.post(f"/categories/{hobby}/delete", data={"reassign_to": other}, follow_redirects=True)
    assert "Перенесено операций: 1" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Category, hobby) is None
        tx = db.session.query(Transaction).one()
        assert tx.category_id == other and tx.amount_cents == 4000
        assert db.session.query(Budget).count() == 0  # бюджет удалённой категории удалён


def test_reassign_to_wrong_kind_or_foreign_category_rejected(app, user_client, other_client):
    user_client.post("/categories/create", data={"name": "Хобби", "kind": "expense"})
    add_tx(user_client, app, "alice", "expense", "40", "Хобби")
    hobby = category_id(app, "alice", "Хобби", "expense")
    income = category_id(app, "alice", "Зарплата", "income")
    bobs = category_id(app, "bob", "Прочее", "expense")
    for target in (income, bobs, hobby):
        r = user_client.post(f"/categories/{hobby}/delete", data={"reassign_to": target}, follow_redirects=True)
        assert "недопустимая категория" in r.get_data(as_text=True) or "только в категорию того же типа" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Category, hobby) is not None
        assert db.session.query(Transaction).count() == 1
