"""Главная: банковская карта и панель с функциями (плавное приближение — на стороне JS/CSS)."""
import datetime as dt

from .conftest import add_tx


def test_dashboard_has_card_and_sheet(user_client):
    html = user_client.get("/").get_data(as_text=True)
    assert 'id="bank-card"' in html and 'aria-controls="card-sheet"' in html
    assert 'id="card-sheet"' in html and 'role="dialog"' in html and 'aria-modal="true"' in html
    assert "Текущий баланс" in html and "Нажмите на карту" in html
    assert "ALICE" in html  # владелец карты


def test_card_shows_balance_and_recent_operations(app, user_client):
    add_tx(user_client, app, "alice", "income", "1000", "Зарплата", dt.date.today(), "Аванс")
    add_tx(user_client, app, "alice", "expense", "250", "Продукты", dt.date.today(), "Супермаркет")
    html = user_client.get("/").get_data(as_text=True)
    sheet = html.split('id="card-sheet"')[1]
    assert "750" in html  # баланс на карте
    assert "Супермаркет" in sheet and "Аванс" in sheet


def test_sheet_links_to_all_main_functions(user_client):
    sheet = user_client.get("/").get_data(as_text=True).split('id="card-sheet"')[1]
    for path in ("/transactions/add?kind=income", "/transactions/add?kind=expense", "/transactions/",
                 "/transactions/import", "/transactions/export.csv", "/budgets/", "/categories/",
                 "/analytics/", "/settings/"):
        assert f'href="{path}' in sheet, path


def test_sheet_is_outside_animated_content(user_client):
    html = user_client.get("/").get_data(as_text=True)
    assert html.index('id="card-sheet"') > html.index("</main>")


def test_card_does_not_leak_other_users_data(app, user_client, other_client):
    add_tx(other_client, app, "bob", "expense", "77", "Продукты", dt.date.today(), "ЧужаяПокупка")
    html = user_client.get("/").get_data(as_text=True)
    assert "ЧужаяПокупка" not in html and "BOB" not in html


def test_styles_and_script_for_card_zoom(client):
    css = client.get("/static/css/style.css").get_data(as_text=True)
    for needle in (".bank-card", ".card-sheet", ".sheet-tile", "container-type: inline-size", "prefers-reduced-motion"):
        assert needle in css, needle
    js = client.get("/static/js/main.js").get_data(as_text=True)
    for needle in ("openSheet", "closeSheet", "transformBetween", "Escape"):
        assert needle in js, needle
