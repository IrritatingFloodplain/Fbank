from app.extensions import db
from app.models import Category, User

from .conftest import login, register


def test_register_creates_user_with_default_categories(app, client):
    response = register(client)
    assert "Аккаунт создан" in response.get_data(as_text=True)
    with app.app_context():
        user = db.session.query(User).filter_by(username="alice").one()
        assert user.password_hash != "Passw0rd123"
        income = db.session.query(Category).filter_by(user_id=user.id, kind="income").count()
        expense = db.session.query(Category).filter_by(user_id=user.id, kind="expense").count()
        assert (income, expense) == (4, 9)


def test_register_duplicate_email_and_username(client):
    register(client)
    client.post("/logout")
    response = register(client, username="other", email="ALICE@example.com")
    assert "уже зарегистрирован" in response.get_data(as_text=True)
    response = register(client, username="Alice", email="new@example.com")
    assert "уже занято" in response.get_data(as_text=True)


def test_register_validation(client):
    response = client.post(
        "/register",
        data={"username": "a", "email": "not-an-email", "password": "short", "confirm": "different"},
    )
    text = response.get_data(as_text=True)
    assert "от 3 до 32 символов" in text
    assert "корректный адрес" in text
    assert "от 8 до 128 символов" in text
    assert "Пароли не совпадают" in text


def test_password_requires_letter_and_digit(client):
    response = client.post(
        "/register",
        data={"username": "carol", "email": "c@example.com", "password": "onlyletters", "confirm": "onlyletters"},
    )
    assert "хотя бы одну букву и одну цифру" in response.get_data(as_text=True)


def test_login_and_logout(client):
    register(client)
    client.post("/logout")
    response = login(client, "alice@example.com")  # вход по e-mail
    assert "С возвращением" in response.get_data(as_text=True)
    response = client.post("/logout", follow_redirects=True)
    assert "Вы вышли из аккаунта" in response.get_data(as_text=True)


def test_wrong_password(client):
    register(client)
    client.post("/logout")
    response = login(client, "alice", "WrongPass1")
    assert "Неверное имя пользователя или пароль" in response.get_data(as_text=True)
    assert client.get("/").status_code == 302


def test_private_pages_require_login(client):
    for url in ["/", "/transactions/", "/transactions/add", "/categories/", "/budgets/",
                "/analytics/", "/settings/", "/transactions/export.csv"]:
        response = client.get(url)
        assert response.status_code == 302, url
        assert "/login" in response.headers["Location"], url


def test_login_redirect_is_safe(client):
    register(client)
    client.post("/logout")
    response = client.post(
        "/login?next=//evil.example.com", data={"login": "alice", "password": "Passw0rd123"}
    )
    assert response.headers["Location"].endswith("/")
    assert "evil.example.com" not in response.headers["Location"]


def test_logout_requires_post(user_client):
    assert user_client.get("/logout").status_code == 405


def test_login_required_redirect_has_no_banner(client):
    """Закрытая страница ведёт на вход без плашки «Войдите в аккаунт…», в том числе на регистрации."""
    r = client.get("/transactions/", follow_redirects=True)
    assert "Войдите в аккаунт" not in r.get_data(as_text=True)
    assert "Войдите в аккаунт" not in client.get("/register").get_data(as_text=True)
