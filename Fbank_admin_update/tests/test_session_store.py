import datetime as dt

from app.models import ServerSession
from app.extensions import db


def test_session_data_is_stored_in_database_and_reopened(client, app):
    with client.session_transaction() as session:
        session["persistent_value"] = "saved"

    cookie = client.get_cookie("session")
    assert cookie is not None

    with app.app_context():
        stored = db.session.get(ServerSession, cookie.value)
        assert stored is not None
        assert "persistent_value" in stored.data

    another_client = app.test_client()
    another_client.set_cookie("session", cookie.value)
    with another_client.session_transaction() as session:
        assert session["persistent_value"] == "saved"


def test_unchanged_session_is_not_written_again(client, app):
    with client.session_transaction() as session:
        session["persistent_value"] = "saved"
    cookie = client.get_cookie("session")
    # Первый HTTP-запрос устанавливает идентификатор защиты Flask-Login.
    client.get("/login")
    with app.app_context():
        first_expiry = db.session.get(ServerSession, cookie.value).expires_at

    # Следующий GET без изменения сессии не должен продлевать запись в БД.
    client.get("/login")
    with app.app_context():
        record = db.session.get(ServerSession, cookie.value)
        assert record is not None
        assert record.expires_at == first_expiry


def test_session_id_is_rotated_after_login(client, app):
    from .conftest import register

    register(client)
    old_cookie = client.get_cookie("session")
    assert old_cookie is not None
    response = client.post("/logout", follow_redirects=True)
    assert response.status_code == 200
    logged_out_cookie = client.get_cookie("session")
    assert logged_out_cookie is not None
    assert logged_out_cookie.value != old_cookie.value
    with app.app_context():
        assert db.session.get(ServerSession, old_cookie.value) is None


def test_active_session_expiry_is_refreshed_near_deadline(client, app):
    # Продлевается сессия вошедшего пользователя (permanent); анонимная — нет.
    with client.session_transaction() as session:
        session.permanent = True
        session["persistent_value"] = "saved"
    cookie = client.get_cookie("session")
    with app.app_context():
        record = db.session.get(ServerSession, cookie.value)
        record.expires_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(minutes=5)
        db.session.commit()

    client.get("/login")
    with app.app_context():
        refreshed = db.session.get(ServerSession, cookie.value)
        assert refreshed.expires_at > dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(days=6)


def test_invalid_session_cookie_is_cleared(client):
    client.set_cookie("session", "not-a-valid-session-id")
    response = client.get("/healthz")
    assert response.status_code == 200
    set_cookie = response.headers.get("Set-Cookie", "")
    assert "session=;" in set_cookie
