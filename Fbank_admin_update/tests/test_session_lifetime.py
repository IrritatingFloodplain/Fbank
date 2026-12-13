"""Срок жизни серверных сессий: анонимные — коротко, вошедшие — полная неделя."""
import datetime as dt

from app.extensions import db
from app.models import ServerSession

from .conftest import register


def _utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _visit_login(app, client):
    """Страница входа создаёт CSRF-токен, поэтому в БД появляется запись сессии."""
    app.config["WTF_CSRF_ENABLED"] = True
    return client.get("/login")


def _only_session(app):
    with app.app_context():
        rows = db.session.query(ServerSession).all()
        assert len(rows) == 1
        return rows[0].id, rows[0].expires_at


def test_anonymous_visit_gets_short_lived_session(app, client):
    _visit_login(app, client)
    _, expires_at = _only_session(app)
    left = expires_at - _utcnow()
    assert dt.timedelta(minutes=60) < left <= dt.timedelta(seconds=app.config["ANONYMOUS_SESSION_LIFETIME_SECONDS"])


def test_anonymous_session_is_not_extended_by_later_requests(app, client):
    _visit_login(app, client)
    # Flask-Login один раз дописывает в сессию флаг «не свежая» — после этого она стабильна.
    client.get("/login")
    sid, settled = _only_session(app)
    client.get("/login")
    client.get("/register")
    client.get("/login")
    with app.app_context():
        assert db.session.get(ServerSession, sid).expires_at == settled


def test_logged_in_session_lives_for_the_full_lifetime(app, client):
    register(client)
    with app.app_context():
        rows = db.session.query(ServerSession).all()
    assert rows, "после регистрации должна быть серверная сессия"
    left = max(row.expires_at for row in rows) - _utcnow()
    assert left > dt.timedelta(days=6)


def test_lifetime_is_configurable(app, client):
    app.config["ANONYMOUS_SESSION_LIFETIME_SECONDS"] = 600
    _visit_login(app, client)
    _, expires_at = _only_session(app)
    assert expires_at - _utcnow() <= dt.timedelta(minutes=10)
