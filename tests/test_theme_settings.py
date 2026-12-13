"""Темы оформления: настройки, CSS пользователя, миграция схемы."""
import sqlite3

from app import create_app
from app.db_init import SCHEMA_VERSION
from app.extensions import db
from app.models import User
from app.themes import default_colors

from .conftest import register

WHITE = default_colors("white")
BLACK = default_colors("black")
ALL_COLORS = {f"color_{key}": value for key, value in WHITE.items()}


def _user(app, name="alice"):
    with app.app_context():
        user = db.session.query(User).filter_by(username=name).one()
        return user.theme, user.theme_colors


def test_default_theme_is_white(app, user_client):
    assert _user(app) == ("white", None)
    html = user_client.get("/").get_data(as_text=True)
    assert 'data-bs-theme="light"' in html and f"--ft-bg: {WHITE['bg']};" in html  # цвета темы встроены в страницу


def test_select_black_theme(app, user_client):
    r = user_client.post("/settings/theme", data={"theme": "black"}, follow_redirects=True)
    assert "Оформление сохранено" in r.get_data(as_text=True)
    assert _user(app) == ("black", None)
    html = user_client.get("/").get_data(as_text=True)
    assert 'data-bs-theme="dark"' in html
    css = user_client.get("/settings/theme.css")
    assert css.mimetype == "text/css" and f"--ft-bg: {BLACK['bg']};" in css.get_data(as_text=True)


def test_custom_colors_saved_per_theme(app, user_client):
    user_client.post("/settings/theme", data={"theme": "white", **ALL_COLORS, "color_primary": "#FF0000"})
    theme, raw = _user(app)
    assert theme == "white" and raw == '{"white":{"primary":"#ff0000"}}'
    assert "--ft-primary: #ff0000;" in user_client.get("/settings/theme.css").get_data(as_text=True)

    user_client.post("/settings/theme", data={"theme": "black", "color_bg": "#101010"})
    _, raw = _user(app)
    assert '"white":{"primary":"#ff0000"}' in raw and '"black":{"bg":"#101010"}' in raw


def test_reset_colors_of_theme(app, user_client):
    user_client.post("/settings/theme", data={"theme": "white", "color_primary": "#ff0000"})
    r = user_client.post("/settings/theme", data={"theme": "white", "reset": "1"}, follow_redirects=True)
    assert "сброшены" in r.get_data(as_text=True)
    assert _user(app) == ("white", None)


def test_invalid_theme_and_colors_rejected(app, user_client):
    r = user_client.post("/settings/theme", data={"theme": "neon"})
    assert "Выберите значение из списка" in r.get_data(as_text=True)
    r = user_client.post("/settings/theme", data={"theme": "white", "color_primary": "red;}body{display:none"})
    assert "#RRGGBB" in r.get_data(as_text=True)
    assert _user(app) == ("white", None)


def test_low_contrast_warns_but_saves(app, user_client):
    r = user_client.post(
        "/settings/theme", data={"theme": "white", "color_text": WHITE["bg"]}, follow_redirects=True
    )
    assert "плохо читается" in r.get_data(as_text=True)
    assert _user(app)[1] is not None


def test_themes_are_per_user(app, user_client, other_client):
    user_client.post("/settings/theme", data={"theme": "black", "color_primary": "#00ff00"})
    css = other_client.get("/settings/theme.css").get_data(as_text=True)
    assert f"--ft-bg: {WHITE['bg']};" in css and "#00ff00" not in css


def test_theme_css_etag_gives_304(user_client):
    first = user_client.get("/settings/theme.css")
    second = user_client.get("/settings/theme.css", headers={"If-None-Match": first.headers["ETag"]})
    assert second.status_code == 304


def test_guest_gets_default_css_without_link(client):
    assert f"--ft-bg: {WHITE['bg']};" in client.get("/settings/theme.css").get_data(as_text=True)
    assert "theme.css" not in client.get("/login").get_data(as_text=True)


def test_theme_change_requires_login(client):
    r = client.post("/settings/theme", data={"theme": "black"})
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_settings_page_shows_theme_controls(user_client):
    html = user_client.get("/settings/").get_data(as_text=True)
    assert "Оформление" in html and 'id="theme-data"' in html and 'name="color_primary"' in html


def test_migration_from_version_2_adds_theme_and_card_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(32) NOT NULL, email VARCHAR(254) NOT NULL,
            password_hash VARCHAR(255) NOT NULL, currency VARCHAR(3) NOT NULL DEFAULT 'EUR',
            created_at DATETIME NOT NULL
        );
        INSERT INTO users (username, email, password_hash, created_at)
            VALUES ('old', 'old@example.com', 'x', '2026-01-01 00:00:00');
        PRAGMA user_version = 2;
        """
    )
    con.close()
    application = create_app(
        {"TESTING": True, "SECRET_KEY": "k", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path.as_posix()}",
         "IMPORT_DIR": str(tmp_path / "imports")}
    )
    with application.app_context():
        columns = {row[1] for row in db.session.execute(db.text("PRAGMA table_info(users)"))}
        assert {"theme", "theme_colors", "card_settings", "is_admin", "is_blocked", "is_helper"} <= columns
        assert db.session.execute(db.text("PRAGMA user_version")).scalar() == SCHEMA_VERSION
        user = db.session.query(User).filter_by(username="old").one()
        assert user.theme == "white" and user.theme_colors is None and user.card_settings is None
        db.session.remove()
        db.engine.dispose()


def test_autosave_theme_via_fetch(app, user_client):
    """Тема сохраняется без кнопки: fetch-запрос возвращает JSON, а не перенаправление."""
    r = user_client.post(
        "/settings/theme", data={"theme": "black"}, headers={"X-Requested-With": "fetch"}
    )
    assert r.status_code == 200 and r.is_json
    assert r.get_json()["ok"] is True and r.get_json()["colors"]["bg"] == BLACK["bg"]
    assert _user(app) == ("black", None)


def test_autosave_rejects_bad_color_with_json(app, user_client):
    r = user_client.post(
        "/settings/theme",
        data={"theme": "white", "color_primary": "red;}"},
        headers={"X-Requested-With": "fetch"},
    )
    assert r.status_code == 400 and r.get_json()["ok"] is False
    assert _user(app) == ("white", None)


def test_settings_page_has_no_save_theme_button(user_client):
    html = user_client.get("/settings/").get_data(as_text=True)
    assert "Сохранить оформление" not in html
    assert 'id="theme-save-state"' in html


def test_system_bar_follows_theme(app, user_client):
    """Строка состояния и Dynamic Island на iPhone красятся в цвет фона выбранной темы."""
    html = user_client.get("/").get_data(as_text=True)
    assert "viewport-fit=cover" in html
    assert f'<meta name="theme-color" content="{WHITE["bg"]}">' in html
    user_client.post("/settings/theme", data={"theme": "black"})
    html = user_client.get("/").get_data(as_text=True)
    assert f'<meta name="theme-color" content="{BLACK["bg"]}">' in html
    assert '<meta name="color-scheme" content="dark">' in html
