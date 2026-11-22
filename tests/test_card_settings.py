"""Настраиваемая банковская карта: чистая логика (app/card.py), маршруты, безопасность, миграция."""
import re
import sqlite3

from app import card as card_lib
from app import create_app
from app.db_init import SCHEMA_VERSION
from app.extensions import db
from app.models import User

from .conftest import add_tx


def _raw(app, name="alice"):
    with app.app_context():
        return db.session.query(User).filter_by(username=name).one().card_settings


def _form(**overrides):
    data = {"card_type": "debit", "style": "classic", "color1": "#4f46e5", "color2": "#0ea5e9", "pattern": "none",
            "brand": "FinanceTracker", "caption": "Текущий баланс", "holder": "",
            "number_mode": "auto", "number_digits": "", "show_chip": "y"}
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


# ---------- чистая логика ----------
def test_defaults_and_empty_dump():
    assert card_lib.parse_settings(None) == card_lib.DEFAULTS
    assert card_lib.dump_settings(card_lib.DEFAULTS) is None


def test_garbage_json_falls_back_to_defaults():
    for raw in ("{", "[]", "null", '{"style": "neon", "color1": "red;}", "pattern": 5}'):
        assert card_lib.parse_settings(raw) == card_lib.DEFAULTS


def test_dump_keeps_only_differences_and_roundtrips():
    settings = {**card_lib.DEFAULTS, "style": "custom", "color1": "#FF0000", "hide_balance": True}
    raw = card_lib.dump_settings(settings)
    assert raw == '{"color1":"#ff0000","hide_balance":true,"style":"custom"}'
    assert card_lib.parse_settings(raw)["color1"] == "#ff0000"


def test_text_is_cleaned_and_limited():
    cleaned = card_lib.parse_settings('{"brand": "A\\u0000B\\n   C", "holder": "' + "Я" * 50 + '"}')
    assert cleaned["brand"] == "AB C"
    assert len(cleaned["holder"]) == card_lib.HOLDER_MAX


def test_custom_number_without_digits_falls_back_to_auto():
    assert card_lib.parse_settings('{"number_mode": "custom"}')["number_mode"] == "auto"
    ok = card_lib.parse_settings('{"number_mode": "custom", "number_digits": "4242"}')
    assert ok["number_mode"] == "custom" and ok["number_digits"] == "4242"


def test_view_text_for_number_and_holder():
    assert card_lib.build_view(None, "alice", 7)["number_text"] == "•••• 0007"
    assert card_lib.build_view(None, "alice", 7)["holder_text"] == "ALICE"
    view = card_lib.build_view('{"number_mode":"custom","number_digits":"1234","holder":"Анна К"}', "alice", 7)
    assert view["number_text"] == "•••• 1234" and view["holder_text"] == "АННА К"
    assert card_lib.build_view('{"number_mode":"hidden"}', "alice", 7)["number_text"] == ""


def test_text_color_follows_brightness():
    assert card_lib.gradient_text_color("#f5d27a", "#b7791f") == "#111111"  # светлое золото
    assert card_lib.gradient_text_color("#0ea5e9", "#1e3a8a") == "#ffffff"  # тёмный океан


def test_css_contains_all_presets_and_custom_colors():
    css = card_lib.build_css({**card_lib.DEFAULTS, "color1": "#123456", "color2": "#abcdef"})
    for key, (_, c1, c2) in card_lib.PRESETS.items():
        if c1:
            assert f'[data-card-style="{key}"]' in css and c1 in css
    assert '[data-card-style="custom"] { --card-c1: #123456; --card-c2: #abcdef;' in css


# ---------- редактор и сохранение ----------
def test_editor_requires_login(client):
    for method in (client.get, client.post):
        r = method("/settings/card")
        assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert client.post("/settings/card/reset").status_code == 302


def test_editor_page_has_preview_and_controls(user_client):
    html = user_client.get("/settings/card").get_data(as_text=True)
    assert 'id="card-preview"' in html and 'id="card-form"' in html and 'id="card-data"' in html
    for name in ("card_type", "style", "color1", "color2", "pattern", "brand", "caption", "holder", "number_mode",
                 "number_digits", "show_chip", "hide_balance"):
        assert f'name="{name}"' in html, name
    for key in card_lib.PRESETS:
        assert f'id="style-{key}"' in html
    for key in card_lib.CARD_TYPES:
        assert f'id="type-{key}"' in html


def test_card_types_have_labels_and_tags():
    assert {"debit", "credit", "savings", "investment", "premium", "virtual"} == set(card_lib.CARD_TYPES)
    view = card_lib.build_view('{"card_type":"credit"}', "alice", 7)
    assert view["type_label"] == "Кредитная" and view["type_tag"] == "CREDIT"
    assert card_lib.build_view('{"card_type":"neon"}', "alice", 7)["card_type"] == "debit"


def test_save_card_type_and_show_it_on_dashboard(app, user_client):
    r = user_client.post("/settings/card", data=_form(card_type="credit"), follow_redirects=True)
    assert "Карта сохранена" in r.get_data(as_text=True)
    html = r.get_data(as_text=True)
    assert 'data-card-type="credit"' in html and "CREDIT" in html and "Кредитная карта" in html
    assert '"card_type":"credit"' in _raw(app)


def test_default_card_on_dashboard(user_client):
    html = user_client.get("/").get_data(as_text=True)
    assert 'data-card-style="classic"' in html and "FinanceTracker" in html
    assert "Настроить карту" in html and "data-open-sheet" in html


def test_save_preset_style_pattern_and_texts(app, user_client):
    r = user_client.post(
        "/settings/card",
        data=_form(style="sunset", pattern="waves", brand="Моя карта", caption="Копилка", holder="Анна К",
                   number_mode="custom", number_digits="4242"),
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "Карта сохранена" in html
    assert 'data-card-style="sunset"' in html and 'data-pattern="waves"' in html
    assert "Моя карта" in html and "Копилка" in html and "АННА К" in html and "•••• 4242" in html
    assert '"style":"sunset"' in _raw(app)


def test_custom_colors_reach_user_css(user_client):
    user_client.post("/settings/card", data=_form(style="custom", color1="#112233", color2="#445566"))
    css = user_client.get("/settings/theme.css").get_data(as_text=True)
    assert "--card-c1: #112233;" in css and "--card-c2: #445566;" in css
    assert 'data-card-style="custom"' in user_client.get("/").get_data(as_text=True)


def test_invalid_input_is_rejected_and_nothing_saved(app, user_client):
    cases = [
        (_form(card_type="business"), "Выберите значение из списка"),
        (_form(style="neon"), "Выберите значение из списка"),
        (_form(style="custom", color1="red;}body{display:none"), "#RRGGBB"),
        (_form(pattern="stripes"), "Выберите значение из списка"),
        (_form(brand="X" * 40), "Не более 16 символов"),
        (_form(brand=""), "Заполните поле"),
        (_form(number_mode="custom", number_digits=""), "Введите четыре цифры"),
        (_form(number_mode="custom", number_digits="12ab"), "ровно четыре цифры"),
    ]
    for data, message in cases:
        html = user_client.post("/settings/card", data=data).get_data(as_text=True)
        assert message in html, (data, message)
    assert _raw(app) is None


def test_user_text_is_escaped(user_client):
    user_client.post("/settings/card", data=_form(brand="<script>alert(1)", holder="<b>x</b>"))
    html = user_client.get("/").get_data(as_text=True)
    assert "<script>alert" not in html
    assert "&lt;script&gt;alert(1)" in html and "&lt;B&gt;X&lt;/B&gt;" in html


def _card_html(client):
    page = client.get("/").get_data(as_text=True)
    return re.search(r'<button[^>]*id="bank-card".*?</button>', page, re.S).group(0), page


def _chip_tag(card_html):
    return re.search(r'<span class="bank-card-chip"[^>]*>', card_html).group(0)


def test_hide_balance_and_chip_switches(app, user_client):
    import datetime as dt
    add_tx(user_client, app, "alice", "income", "1234", "Зарплата", dt.date.today())
    card_html, _ = _card_html(user_client)
    assert "1\u00a0234,00" in card_html and " hidden" not in _chip_tag(card_html)

    user_client.post("/settings/card", data=_form(show_chip=None, hide_balance="y"))
    card_html, page = _card_html(user_client)
    assert "1\u00a0234,00" not in card_html and "•••••" in card_html
    assert " hidden" in _chip_tag(card_html)
    assert "1\u00a0234,00" in page  # остальные показатели на главной остаются


def test_reset_restores_defaults(app, user_client):
    user_client.post("/settings/card", data=_form(style="forest", pattern="dots"))
    assert _raw(app) is not None
    r = user_client.post("/settings/card/reset", follow_redirects=True)
    assert "сброшено" in r.get_data(as_text=True) and _raw(app) is None


def test_card_settings_are_per_user(app, user_client, other_client):
    user_client.post("/settings/card", data=_form(style="custom", color1="#010203", color2="#040506", brand="Alice"))
    bob_css = other_client.get("/settings/theme.css").get_data(as_text=True)
    assert "#010203" not in bob_css
    bob_home = other_client.get("/").get_data(as_text=True)
    assert "Alice" not in bob_home.split('id="bank-card"')[1].split("</button>")[0]
    assert _raw(app, "bob") is None


def test_preview_balance_belongs_to_current_user(app, user_client, other_client):
    import datetime as dt
    add_tx(other_client, app, "bob", "income", "7777", "Зарплата", dt.date.today())
    html = user_client.get("/settings/card").get_data(as_text=True)
    assert "7 777" not in html


def test_editor_script_and_styles_present(client):
    js = client.get("/static/js/main.js").get_data(as_text=True)
    for needle in ("renderCard", "card-preview", "data-card-style", "data-open-sheet"):
        assert needle in js, needle
    css = client.get("/static/css/style.css").get_data(as_text=True)
    for needle in ('[data-pattern="waves"]', ".style-option", ".card-swatch", "--card-fg"):
        assert needle in css, needle


def test_dashboard_card_keeps_type_attributes(user_client):
    html = user_client.get("/").get_data(as_text=True)
    card = html.split('<button class="bank-card"')[1].split("</button>")[0]
    assert 'data-card-type="debit"' in card and "data-card-style=" in card
    assert card_lib.CARD_TYPES["debit"]["tag"] in card


def test_migration_from_version_3_adds_card_settings(tmp_path):
    path = tmp_path / "v3.db"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, username VARCHAR(32) NOT NULL, email VARCHAR(254) NOT NULL,
            password_hash VARCHAR(255) NOT NULL, currency VARCHAR(3) NOT NULL DEFAULT 'EUR',
            theme VARCHAR(16) NOT NULL DEFAULT 'white', theme_colors TEXT, created_at DATETIME NOT NULL
        );
        INSERT INTO users (username, email, password_hash, created_at)
            VALUES ('old', 'old@example.com', 'x', '2026-01-01 00:00:00');
        PRAGMA user_version = 3;
        """
    )
    con.close()
    application = create_app(
        {"TESTING": True, "SECRET_KEY": "k", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path.as_posix()}",
         "IMPORT_DIR": str(tmp_path / "imports")}
    )
    with application.app_context():
        columns = {row[1] for row in db.session.execute(db.text("PRAGMA table_info(users)"))}
        assert {"card_settings", "is_admin", "is_blocked", "is_helper"} <= columns
        assert db.session.execute(db.text("PRAGMA user_version")).scalar() == SCHEMA_VERSION
        ticket_columns = {
            row[1] for row in db.session.execute(db.text("PRAGMA table_info(support_tickets)"))
        }
        message_columns = {
            row[1] for row in db.session.execute(db.text("PRAGMA table_info(support_messages)"))
        }
        assert {"priority", "rating", "rating_comment", "rated_at"} <= ticket_columns
        assert "is_internal" in message_columns
        tables = {
            row[0]
            for row in db.session.execute(
                db.text("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }
        assert {"accounts", "support_tickets", "support_messages"} <= tables
        assert db.session.query(User).filter_by(username="old").one().card_settings is None
        db.session.remove()
        db.engine.dispose()
