import datetime as dt

from app.extensions import db
from app.models import User
from app.services import analytics_report, build_dashboard, monthly_series, shift_month

from .conftest import add_tx, login


def uid(app, name="alice"):
    with app.app_context():
        return db.session.query(User).filter_by(username=name).one().id


# --- CSV --------------------------------------------------------------------
def test_csv_export_format(app, user_client):
    add_tx(user_client, app, "alice", "expense", "1234,5", "Продукты", dt.date(2026, 2, 3), "Молоко; хлеб")
    add_tx(user_client, app, "alice", "income", "100", "Зарплата", dt.date(2026, 2, 4), "=HYPERLINK(1)")
    r = user_client.get("/transactions/export.csv")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/csv")
    assert "attachment" in r.headers["Content-Disposition"]
    raw = r.get_data()
    assert raw.startswith("﻿".encode("utf-8"))  # BOM — Excel корректно читает UTF-8
    text = raw.decode("utf-8-sig")
    lines = text.strip().split("\r\n")
    assert lines[0] == "Дата;Тип;Категория;Сумма (EUR);Комментарий"
    assert '03.02.2026;Расход;Продукты;1234,50;"Молоко; хлеб"' in lines
    assert "04.02.2026;Доход;Зарплата;100,00;'=HYPERLINK(1)" in lines  # защита от формул


def test_csv_respects_filters(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 1, 5), "jan")
    add_tx(user_client, app, "alice", "income", "20", "Зарплата", dt.date(2026, 2, 5), "feb")
    text = user_client.get("/transactions/export.csv?kind=income").get_data(as_text=True)
    assert "feb" in text and "jan" not in text
    text = user_client.get("/transactions/export.csv?date_from=2026-01-01&date_to=2026-01-31").get_data(as_text=True)
    assert "jan" in text and "feb" not in text


def test_csv_never_contains_foreign_data(app, user_client, other_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", comment="alice-private")
    text = other_client.get("/transactions/export.csv").get_data(as_text=True)
    assert "alice-private" not in text
    assert len(text.strip().split("\r\n")) == 1  # только заголовок


# --- Аналитика ----------------------------------------------------------------
def test_analytics_report_numbers(app, user_client):
    add_tx(user_client, app, "alice", "income", "1000", "Зарплата", dt.date(2026, 3, 1))
    add_tx(user_client, app, "alice", "expense", "300", "Продукты", dt.date(2026, 3, 10))
    add_tx(user_client, app, "alice", "expense", "100", "Транспорт", dt.date(2026, 3, 20))
    # Предыдущий период той же длины (31 день): 2026-01-29 .. 2026-02-28
    add_tx(user_client, app, "alice", "expense", "200", "Продукты", dt.date(2026, 2, 10))

    with app.app_context():
        report = analytics_report(uid(app), dt.date(2026, 3, 1), dt.date(2026, 3, 31))
    assert report["days"] == 31
    assert (report["totals"].income, report["totals"].expense) == (100000, 40000)
    assert report["top_category"]["name"] == "Продукты"
    assert report["by_category"][0]["share"] == 75.0
    assert report["avg_daily_expense"] == round(40000 / 31)
    assert report["prev_totals"].expense == 20000
    assert report["comparison"]["expense"]["delta"] == 20000
    assert report["comparison"]["expense"]["percent"] == 100.0


def test_analytics_page_and_bad_input(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 3, 10))
    r = user_client.get("/analytics/?date_from=2026-03-01&date_to=2026-03-31")
    assert r.status_code == 200 and "Продукты" in r.get_data(as_text=True)
    r = user_client.get("/analytics/?date_from=bad&date_to=2026-03-31")
    assert r.status_code == 200 and "Некорректная дата" in r.get_data(as_text=True)
    r = user_client.get("/analytics/?date_from=2026-05-01&date_to=2026-01-01")
    assert "позже даты окончания" in r.get_data(as_text=True)
    assert user_client.get("/analytics/").status_code == 200


def test_analytics_only_own_data(app, user_client, other_client):
    add_tx(user_client, app, "alice", "expense", "500", "Продукты", dt.date(2026, 3, 10))
    with app.app_context():
        report = analytics_report(uid(app, "bob"), dt.date(2026, 3, 1), dt.date(2026, 3, 31))
    assert report["totals"].expense == 0 and report["top_category"] is None


def test_monthly_series_covers_empty_months(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date(2026, 1, 5))
    add_tx(user_client, app, "alice", "expense", "30", "Продукты", dt.date(2026, 3, 5))
    with app.app_context():
        series = monthly_series(uid(app), dt.date(2026, 1, 1), dt.date(2026, 3, 31))
    assert [s["expense"] for s in series] == [1000, 0, 3000]


def test_dashboard_has_six_months_and_chart_data(app, user_client):
    today = dt.date.today()
    add_tx(user_client, app, "alice", "expense", "25", "Продукты", today)
    with app.app_context():
        data = build_dashboard(uid(app), today.year, today.month)
    assert len(data["chart_data"]["monthly"]["labels"]) == 6
    assert data["chart_data"]["expense"]["values"] == [25.0]
    html = user_client.get("/").get_data(as_text=True)
    assert 'id="expenseChart"' in html and 'id="monthlyChart"' in html


def test_shift_month():
    assert shift_month(2026, 1, -1) == (2025, 12)
    assert shift_month(2026, 12, 1) == (2027, 1)
    assert shift_month(2026, 3, -5) == (2025, 10)


# --- Настройки -----------------------------------------------------------------
def test_change_username_and_email(app, user_client):
    r = user_client.post(
        "/settings/profile", data={"username": "alice2", "email": "NEW@example.com"}, follow_redirects=True
    )
    assert "Профиль обновлён" in r.get_data(as_text=True)
    with app.app_context():
        user = db.session.query(User).filter_by(username="alice2").one()
        assert user.email == "new@example.com"


def test_email_uniqueness_in_settings(app, user_client, other_client):
    r = user_client.post("/settings/profile", data={"username": "alice", "email": "bob@example.com"})
    assert "уже используется" in r.get_data(as_text=True)
    r = user_client.post("/settings/profile", data={"username": "bob", "email": "alice@example.com"})
    assert "уже занято" in r.get_data(as_text=True)
    # Сохранение своих же значений допустимо.
    r = user_client.post(
        "/settings/profile", data={"username": "alice", "email": "alice@example.com"}, follow_redirects=True
    )
    assert "Профиль обновлён" in r.get_data(as_text=True)


def test_change_password(app, client):
    from .conftest import register

    register(client)
    r = client.post(
        "/settings/password",
        data={"current_password": "bad", "new_password": "NewPassw0rd1", "confirm": "NewPassw0rd1"},
    )
    assert "указан неверно" in r.get_data(as_text=True)
    r = client.post(
        "/settings/password",
        data={"current_password": "Passw0rd123", "new_password": "NewPassw0rd1", "confirm": "NewPassw0rd1"},
        follow_redirects=True,
    )
    assert "Пароль изменён" in r.get_data(as_text=True)
    client.post("/logout")
    assert "Неверное имя пользователя или пароль" in login(client, "alice", "Passw0rd123").get_data(as_text=True)
    assert "С возвращением" in login(client, "alice", "NewPassw0rd1").get_data(as_text=True)


def test_settings_page_shows_profile(user_client):
    html = user_client.get("/settings/").get_data(as_text=True)
    assert 'value="alice"' in html and 'value="alice@example.com"' in html
