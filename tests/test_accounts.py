"""Счета и карты: продукты пользователя, итоги, основной продукт и изоляция."""
from app import accounts as accounts_lib
from app.extensions import db
from app.models import Account
from app.money import format_money


def _form(**overrides):
    data = {
        "kind": "debit",
        "title": "Зарплатная",
        "institution": "Т-Банк",
        "amount": "1000",
        "limit": "",
        "rate": "",
    }
    data.update(overrides)
    return data


def _add(client, **overrides):
    return client.post("/accounts/new", data=_form(**overrides), follow_redirects=True)


def _accounts(app):
    with app.app_context():
        return list(db.session.query(Account).order_by(Account.id))


def test_accounts_require_login(client):
    response = client.get("/accounts/")
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_new_and_edit_pages_have_back_button_and_actions(user_client):
    for url in ("/accounts/new", "/accounts/new?kind=mortgage"):
        html = user_client.get(url).get_data(as_text=True)
        assert 'class="back-btn"' in html and 'class="form-actions"' in html
        assert "Открыть продукт" in html


def test_first_account_becomes_primary_and_appears_on_dashboard(app, user_client):
    response = _add(user_client, kind="debit", title="Зарплатная", institution="Т-Банк", amount="1 000")
    html = response.get_data(as_text=True)
    assert "Продукт «Зарплатная» открыт" in html and "Т-Банк" in html

    account = _accounts(app)[0]
    assert account.is_primary and account.balance_cents == 100_000

    dashboard = user_client.get("/").get_data(as_text=True)
    section = dashboard.split('id="cards"')[1].split("</section>")[0]
    assert "Счета и карты" in section and "Зарплатная" in section
    assert "Основной" in section
    sheet = dashboard.split('id="card-sheet"')[1]
    assert "Зарплатная" in sheet and "Открыть раздел" in sheet
    assert 'href="/accounts/new?kind=mortgage"' in sheet


def test_assets_debts_and_net_worth(app, user_client):
    _add(user_client, kind="debit", title="Карта", amount="1000")
    _add(user_client, kind="mortgage", title="Ипотека", amount="2500", limit="5000", rate="9,5")
    _add(user_client, kind="credit", title="Кредитка", amount="500", limit="1000")

    html = user_client.get("/accounts/").get_data(as_text=True)
    assert format_money(100_000) in html
    assert format_money(300_000) in html
    assert format_money(-200_000) in html

    with app.app_context():
        accounts = db.session.query(Account).order_by(Account.id).all()
        assert [a.is_primary for a in accounts] == [True, False, False]
        assert accounts[1].rate == 9.5 and accounts[1].limit_cents == 500_000


def test_make_primary_and_edit(app, user_client):
    _add(user_client, kind="debit", title="Первая", amount="100")
    _add(user_client, kind="credit", title="Вторая", amount="200")

    with app.app_context():
        second = db.session.query(Account).filter_by(title="Вторая").one()
        second_id = second.id

    user_client.post(f"/accounts/{second_id}/primary", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Account, second_id).is_primary

    user_client.post(
        f"/accounts/{second_id}/edit",
        data=_form(kind="credit", title="Обновлённая", institution="Банк", amount="750", limit="2000", rate="19,9"),
        follow_redirects=True,
    )
    with app.app_context():
        account = db.session.get(Account, second_id)
        assert account.title == "Обновлённая" and account.balance_cents == 75_000
        assert account.limit_cents == 200_000 and account.rate == 19.9 and account.is_primary


def test_delete_primary_promotes_next_product(app, user_client):
    _add(user_client, kind="debit", title="Первая", amount="100")
    _add(user_client, kind="savings", title="Вторая", amount="200")

    with app.app_context():
        first_id = db.session.query(Account).filter_by(title="Первая").one().id

    response = user_client.post(f"/accounts/{first_id}/delete", follow_redirects=True)
    assert "Продукт «Первая» удалён" in response.get_data(as_text=True)
    with app.app_context():
        remaining = db.session.query(Account).all()
        assert len(remaining) == 1 and remaining[0].title == "Вторая" and remaining[0].is_primary


def test_other_users_products_are_hidden_and_protected(app, user_client, other_client):
    _add(other_client, kind="debit", title="Чужая карта", amount="999")
    with app.app_context():
        foreign_id = db.session.query(Account).filter_by(title="Чужая карта").one().id

    html = user_client.get("/accounts/").get_data(as_text=True)
    assert "Чужая карта" not in html

    for url in (f"/accounts/{foreign_id}/edit", f"/accounts/{foreign_id}/delete", f"/accounts/{foreign_id}/primary"):
        method = user_client.get if url.endswith("/edit") else user_client.post
        assert method(url).status_code == 404


def test_invalid_values_are_rejected(app, user_client):
    assert _add(user_client, amount="-5").status_code == 200
    assert "больше нуля" in _add(user_client, amount="-5").get_data(as_text=True)
    assert "от 0 до 100" in _add(user_client, rate="150").get_data(as_text=True)
    assert "Выберите значение из списка" in _add(user_client, kind="business").get_data(as_text=True)
    assert _accounts(app) == []


def test_empty_title_uses_kind_label(app, user_client):
    _add(user_client, kind="mortgage", title="", amount="0")
    account = _accounts(app)[0]
    assert account.title == accounts_lib.KINDS["mortgage"]["label"]
    assert account.balance_cents == 0


def test_dashboard_empty_state_offers_products(user_client):
    html = user_client.get("/").get_data(as_text=True)
    section = html.split('id="cards"')[1].split("</section>")[0]
    assert "Пока нет ни одного продукта" in section
    for kind in accounts_lib.KINDS:
        assert f"/accounts/new?kind={kind}" in section
