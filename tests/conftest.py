"""Общие фикстуры. Каждый тест работает с отдельной временной базой SQLite,
поэтому пользовательские данные (instance/finance.db) не затрагиваются."""
import datetime as dt
import re

import pytest

from app import create_app
from app.extensions import db
from app.models import Category, User


@pytest.fixture()
def app(tmp_path):
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
            "WTF_CSRF_ENABLED": False,
            "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000",  # быстрее для тестов
            "IMPORT_DIR": str(tmp_path / "imports"),  # загруженные выписки — во временную папку
        }
    )
    yield application
    with application.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def make_client(app):
    """Создаёт независимого клиента (отдельная сессия cookie) — для проверки изоляции."""
    return app.test_client


def register(client, username="alice", email="alice@example.com", password="Passw0rd123"):
    return client.post(
        "/register",
        data={"username": username, "email": email, "password": password, "confirm": password},
        follow_redirects=True,
    )


def login(client, login_name="alice", password="Passw0rd123"):
    return client.post("/login", data={"login": login_name, "password": password}, follow_redirects=True)


@pytest.fixture()
def user_client(client):
    """Клиент, вошедший как alice."""
    register(client)
    return client


@pytest.fixture()
def other_client(app):
    """Второй независимый пользователь bob."""
    other = app.test_client()
    register(other, "bob", "bob@example.com", "Passw0rd456")
    return other


def category_id(app, username, name, kind):
    with app.app_context():
        user = db.session.query(User).filter_by(username=username).one()
        return db.session.query(Category).filter_by(user_id=user.id, name=name, kind=kind).one().id


def add_tx(client, app, username, kind, amount, cat_name, date=None, comment=""):
    cid = category_id(app, username, cat_name, kind)
    return client.post(
        "/transactions/add",
        data={
            "kind": kind,
            "amount": amount,
            "category_id": cid,
            "date": (date or dt.date.today()).isoformat(),
            "comment": comment,
        },
        follow_redirects=True,
    )


def csrf_token_from(html: str) -> str:
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
    return match.group(1) if match else ""
