"""Импорт истории из CSV-выписки: загрузка, предпросмотр, запись, дубликаты, изоляция."""
import datetime as dt
import io

from app.extensions import db
from app.models import Category, Transaction

from .conftest import add_tx, category_id

STATEMENT = (
    "Дата;Сумма;Описание;Категория\n"
    "02.10.2026;-250,00;Супермаркет;Продукты\n"
    "03.10.2026;-9,90;Кофе;Кафе\n"
    "05.10.2026;1 000,00;Аванс;Зарплата\n"
)


def _upload(client, text=STATEMENT, name="statement.csv", raw=None):
    payload = raw if raw is not None else text.encode("utf-8")
    return client.post(
        "/transactions/import",
        data={"file": (io.BytesIO(payload), name)},
        content_type="multipart/form-data",
    )


def _token(response):
    assert response.status_code == 302, response.get_data(as_text=True)[:300]
    return response.headers["Location"].rstrip("/").split("/")[-1]


def _form(app, **over):
    data = {
        "map_date": "0",
        "map_amount": "1",
        "map_description": "2",
        "map_category": "3",
        "amount_mode": "signed",
        "date_order": "dmy",
        "skip_duplicates": "1",
        "do": "import",
        "fallback_expense": category_id(app, "alice", "Прочее", "expense"),
        "fallback_income": category_id(app, "alice", "Прочие доходы", "income"),
    }
    data.update(over)
    return {key: value for key, value in data.items() if value is not None}


def _do_import(client, app, token, **over):
    return client.post(f"/transactions/import/{token}", data=_form(app, **over), follow_redirects=True)


def _count():
    return db.session.query(Transaction).count()


def test_import_requires_login(client):
    response = client.get("/transactions/import")
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_transactions_page_links_to_import(user_client):
    assert "Импорт из банка" in user_client.get("/transactions/").get_data(as_text=True)


def test_upload_shows_preview_without_saving(app, user_client):
    token = _token(_upload(user_client))
    html = user_client.get(f"/transactions/import/{token}").get_data(as_text=True)
    assert "Проверка перед импортом" in html
    assert "Супермаркет" in html and "Будет добавлено" in html
    with app.app_context():
        assert _count() == 0


def test_import_creates_transactions(app, user_client):
    token = _token(_upload(user_client))
    html = _do_import(user_client, app, token).get_data(as_text=True)
    assert "Импортировано операций: 3" in html

    with app.app_context():
        rows = {t.comment: t for t in db.session.query(Transaction).all()}
        assert len(rows) == 3
        shop, coffee, advance = rows["Супермаркет"], rows["Кофе"], rows["Аванс"]
        assert (shop.kind, shop.amount_cents, shop.date) == ("expense", 25000, dt.date(2026, 10, 2))
        assert shop.category.name == "Продукты"
        assert coffee.category.name == "Прочее"  # «Кафе» нет, автосоздание выключено
        assert (advance.kind, advance.amount_cents, advance.category.name) == ("income", 100000, "Зарплата")


def test_reimport_skips_duplicates(app, user_client):
    _do_import(user_client, app, _token(_upload(user_client)))
    token = _token(_upload(user_client))
    html = _do_import(user_client, app, token).get_data(as_text=True)
    assert "Нечего импортировать" in html
    with app.app_context():
        assert _count() == 3


def test_existing_manual_transaction_counts_as_duplicate(app, user_client):
    add_tx(user_client, app, "alice", "expense", "250", "Продукты", dt.date(2026, 10, 2), "Супермаркет")
    html = _do_import(user_client, app, _token(_upload(user_client))).get_data(as_text=True)
    assert "Импортировано операций: 2" in html and "Пропущено дубликатов: 1" in html
    with app.app_context():
        assert _count() == 3


def test_duplicates_kept_when_option_disabled(app, user_client):
    add_tx(user_client, app, "alice", "expense", "250", "Продукты", dt.date(2026, 10, 2), "Супермаркет")
    _do_import(user_client, app, _token(_upload(user_client)), skip_duplicates=None)
    with app.app_context():
        assert _count() == 4


def test_create_missing_categories(app, user_client):
    html = _do_import(user_client, app, _token(_upload(user_client)), create_categories="1").get_data(as_text=True)
    assert "Создано категорий: 1" in html
    with app.app_context():
        cafe = db.session.query(Category).filter_by(name="Кафе", kind="expense").one()
        assert cafe.is_default is False
        coffee = db.session.query(Transaction).filter_by(comment="Кофе").one()
        assert coffee.category_id == cafe.id


def test_split_debit_credit_columns(app, user_client):
    text = "Date;Description;Debit;Credit\n2026-10-01;Rent;700,00;\n2026-10-02;Salary;;2500,00\n"
    token = _token(_upload(user_client, text))
    _do_import(
        user_client, app, token,
        map_date="0", map_description="1", map_amount=None, map_debit="2", map_credit="3",
        map_category=None, amount_mode="split",
    )
    with app.app_context():
        rent = db.session.query(Transaction).filter_by(comment="Rent").one()
        salary = db.session.query(Transaction).filter_by(comment="Salary").one()
        assert (rent.kind, rent.amount_cents) == ("expense", 70000)
        assert (salary.kind, salary.amount_cents) == ("income", 250000)


def test_flip_sign_swaps_kinds(app, user_client):
    _do_import(user_client, app, _token(_upload(user_client)), flip_sign="1")
    with app.app_context():
        assert db.session.query(Transaction).filter_by(kind="income").count() == 2
        assert db.session.query(Transaction).filter_by(kind="expense").count() == 1


def test_missing_date_column_blocks_import(app, user_client):
    token = _token(_upload(user_client))
    html = _do_import(user_client, app, token, map_date="").get_data(as_text=True)
    assert "Укажите колонку с датой" in html
    with app.app_context():
        assert _count() == 0


def test_bad_files_rejected(user_client):
    binary = _upload(user_client, raw=b"PK\x03\x04\x00\x00binary", name="x.csv").get_data(as_text=True)
    assert "Это не текстовый CSV-файл" in binary
    wrong_ext = _upload(user_client, name="statement.xlsx").get_data(as_text=True)
    assert "Нужен файл CSV" in wrong_ext
    one_line = _upload(user_client, "только одна строка без колонок").get_data(as_text=True)
    assert "нет разделителей" in one_line or "нет строк с операциями" in one_line


def test_oversized_file_rejected(user_client):
    big = "Дата;Сумма\n" + "01.10.2026;1\n" * 75000  # ~975 КБ: меньше лимита запроса, больше лимита файла
    html = _upload(user_client, big).get_data(as_text=True)
    assert "Файл слишком большой" in html


def test_too_large_request_returns_413(user_client):
    response = _upload(user_client, raw=b"a;b\n" * 400_000)  # ~1,6 МБ
    assert response.status_code == 413
    assert "Слишком большой запрос" in response.get_data(as_text=True)


def test_invalid_tokens_return_404(user_client):
    assert user_client.get("/transactions/import/not-a-valid-token!").status_code == 404
    assert user_client.get("/transactions/import/" + "a" * 22).status_code == 404


def test_other_user_cannot_use_foreign_upload(app, user_client, other_client):
    token = _token(_upload(user_client))
    assert other_client.get(f"/transactions/import/{token}").status_code == 404
    assert other_client.post(f"/transactions/import/{token}", data={"do": "import"}).status_code == 404
    with app.app_context():
        assert _count() == 0


def test_foreign_fallback_category_rejected(app, user_client, other_client):
    token = _token(_upload(user_client))
    bob_category = category_id(app, "bob", "Прочее", "expense")
    html = _do_import(user_client, app, token, fallback_expense=bob_category).get_data(as_text=True)
    assert "недопустимая категория" in html
    with app.app_context():
        assert _count() == 0


def test_import_amounts_are_isolated_between_users(app, user_client, other_client):
    _do_import(user_client, app, _token(_upload(user_client)))
    assert "Супермаркет" not in other_client.get("/transactions/").get_data(as_text=True)
