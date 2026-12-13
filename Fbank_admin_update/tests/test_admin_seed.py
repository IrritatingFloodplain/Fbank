"""Автоматическое создание администратора при запуске (ADMIN_USERNAME + ADMIN_PASSWORD)."""
import pytest

from app.db_init import ensure_admin, init_db
from app.extensions import db
from app.models import Category, User


def _configure(app, **values):
    settings = {"ADMIN_USERNAME": "", "ADMIN_PASSWORD": "", "ADMIN_EMAIL": ""}
    settings.update(values)
    app.config.update(settings)


def _user(app, username):
    with app.app_context():
        return db.session.query(User).filter(db.func.lower(User.username) == username.lower()).one_or_none()


def test_nothing_happens_without_configuration(app):
    _configure(app)
    with app.app_context():
        assert ensure_admin() is False
        assert db.session.query(User).count() == 0


def test_username_without_password_creates_nobody(app):
    _configure(app, ADMIN_USERNAME="boss-account")
    with app.app_context():
        assert ensure_admin() is False
    assert _user(app, "boss-account") is None


def test_admin_is_created_with_default_categories_and_can_log_in(app, client):
    _configure(app, ADMIN_USERNAME="boss-account", ADMIN_PASSWORD="Str0ng-Password!", ADMIN_EMAIL="Boss@Example.com")
    with app.app_context():
        assert ensure_admin() is True
        db.session.commit()
        user = db.session.query(User).one()
        assert user.is_admin is True and user.email == "boss@example.com"
        assert db.session.query(Category).filter_by(user_id=user.id).count() > 0
    response = client.post("/login", data={"login": "boss-account", "password": "Str0ng-Password!"}, follow_redirects=True)
    assert "С возвращением" in response.get_data(as_text=True)
    assert client.get("/admin/").status_code == 200


def test_seeding_is_idempotent_and_never_resets_existing_password(app, client):
    _configure(app, ADMIN_USERNAME="boss-account", ADMIN_PASSWORD="Str0ng-Password!")
    with app.app_context():
        assert ensure_admin() is True
        db.session.commit()
    # пароль в окружении поменяли, но настоящий пароль админа уже изменён через сайт
    app.config["ADMIN_PASSWORD"] = "Another-Password-1"
    with app.app_context():
        assert ensure_admin() is False
        assert db.session.query(User).count() == 1
    ok = client.post("/login", data={"login": "boss-account", "password": "Str0ng-Password!"}, follow_redirects=True)
    assert "С возвращением" in ok.get_data(as_text=True)


def test_admin_is_recreated_after_database_is_wiped(app):
    """Сценарий Render: база пересоздана пустой — после запуска администратор снова есть."""
    _configure(app, ADMIN_USERNAME="boss-account", ADMIN_PASSWORD="Str0ng-Password!")
    with app.app_context():
        init_db()
        assert db.session.query(User).filter_by(username="boss-account").count() == 1
        db.drop_all()
        init_db()
        assert db.session.query(User).filter_by(username="boss-account", is_admin=True).count() == 1


def test_existing_regular_user_is_not_silently_promoted(app):
    _configure(app, ADMIN_USERNAME="alice", ADMIN_PASSWORD="Str0ng-Password!")
    with app.app_context():
        existing = User(username="Alice", email="alice@example.com")
        existing.set_password("Regular-Password-1")
        db.session.add(existing)
        db.session.commit()
        assert ensure_admin() is False
    assert _user(app, "alice").is_admin is False


@pytest.mark.parametrize("name, password", [("ab", "Str0ng-Password!"), ("boss-account", "short"), ("x" * 33, "Str0ng-Password!")])
def test_invalid_settings_do_not_crash_startup(app, name, password):
    _configure(app, ADMIN_USERNAME=name, ADMIN_PASSWORD=password)
    with app.app_context():
        init_db()  # не должен падать
        assert db.session.query(User).count() == 0


def test_password_is_never_written_to_the_log(app, caplog):
    _configure(app, ADMIN_USERNAME="boss-account", ADMIN_PASSWORD="Str0ng-Password!")
    with caplog.at_level("DEBUG"), app.app_context():
        ensure_admin()
    assert "Str0ng-Password!" not in caplog.text
