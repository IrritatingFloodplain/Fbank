"""Админка: доступ, пользователи, лозунги, тексты и журнал действий."""
from app.extensions import db
from app.models import AdminLog, Category, Slogan, User


def _user_id(app, username):
    with app.app_context():
        return db.session.query(User).filter_by(username=username).one().id


def test_first_user_is_admin_and_sees_panel(app, user_client):
    html = user_client.get("/admin/").get_data(as_text=True)
    assert "Админка" in html and 'href="/admin/users"' in html
    with app.app_context():
        alice = db.session.query(User).filter_by(username="alice").one()
        assert alice.is_admin is True
    assert "Админка" in user_client.get("/").get_data(as_text=True)


def test_guest_redirected_and_regular_user_forbidden(user_client, other_client):
    html = other_client.get("/").get_data(as_text=True)
    assert 'href="/admin/"' not in html
    response = other_client.get("/admin/")
    assert response.status_code == 403

    guest = user_client.application.test_client()
    response = guest.get("/admin/", follow_redirects=False)
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_role_toggle_grants_admin_and_writes_audit(app, user_client, other_client):
    bob_id = _user_id(app, "bob")

    response = user_client.post(f"/admin/users/{bob_id}/role", follow_redirects=True)
    assert "теперь администратор" in response.get_data(as_text=True)
    with app.app_context():
        bob = db.session.get(User, bob_id)
        assert bob.is_admin is True
        log = db.session.query(AdminLog).filter_by(action="role_admin", target="@bob").one()
        assert log.actor.username == "alice"


def test_admin_cannot_demote_or_block_self(app, user_client):
    alice_id = _user_id(app, "alice")
    html = user_client.post(f"/admin/users/{alice_id}/role", follow_redirects=True).get_data(as_text=True)
    assert "Нельзя изменить собственную роль" in html
    html = user_client.post(f"/admin/users/{alice_id}/block", follow_redirects=True).get_data(as_text=True)
    assert "Нельзя заблокировать собственный аккаунт" in html
    with app.app_context():
        alice = db.session.get(User, alice_id)
        assert alice.is_admin and not alice.is_blocked


def test_blocked_user_cannot_login_and_loses_session(app, user_client, other_client):
    bob_id = _user_id(app, "bob")
    user_client.post(f"/admin/users/{bob_id}/block", follow_redirects=True)

    # Уже открытая сессия перестаёт работать сразу.
    assert other_client.get("/", follow_redirects=False).status_code == 302
    other_client.post("/logout")
    response = other_client.post(
        "/login", data={"login": "bob", "password": "Passw0rd456"}, follow_redirects=True
    )
    assert "Аккаунт заблокирован" in response.get_data(as_text=True)

    with app.app_context():
        assert db.session.get(User, bob_id).is_blocked is True
        assert db.session.query(AdminLog).filter_by(action="block", target="@bob").count() == 1

    user_client.post(f"/admin/users/{bob_id}/block", follow_redirects=True)
    other_client.post("/logout")
    response = other_client.post(
        "/login", data={"login": "bob", "password": "Passw0rd456"}, follow_redirects=True
    )
    assert "С возвращением" in response.get_data(as_text=True)


def test_delete_user_removes_account_and_data(app, user_client, other_client):
    bob_id = _user_id(app, "bob")
    with app.app_context():
        assert db.session.query(Category).filter_by(user_id=bob_id).count() > 0

    response = user_client.post(f"/admin/users/{bob_id}/delete", follow_redirects=True)
    assert "удалён вместе с данными" in response.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(User, bob_id) is None
        assert db.session.query(Category).filter_by(user_id=bob_id).count() == 0
        assert db.session.query(AdminLog).filter_by(action="delete_user", target="@bob").count() == 1


def test_slogan_crud_and_dashboard(app, user_client):
    response = user_client.post(
        "/admin/slogans",
        data={"text": "Считайте спокойно, решайте точно.", "author": "Правило дома"},
        follow_redirects=True,
    )
    html = response.get_data(as_text=True)
    assert "Лозунг добавлен" in html and "Считайте спокойно" in html

    with app.app_context():
        slogan = db.session.query(Slogan).filter_by(text="Считайте спокойно, решайте точно.").one()
        slogan_id = slogan.id
        assert slogan.is_active is True

    user_client.post(f"/admin/slogans/{slogan_id}/toggle", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Slogan, slogan_id).is_active is False
        assert db.session.query(AdminLog).filter_by(action="slogan_toggle").count() == 1

    user_client.post(f"/admin/slogans/{slogan_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Slogan, slogan_id) is None
        assert db.session.query(AdminLog).filter_by(action="slogan_delete").count() == 1

    # На главной есть блок «Девиз дня», пока включён хотя бы один лозунг.
    assert "Девиз дня" in user_client.get("/").get_data(as_text=True)


def test_content_edit_changes_login_screen(user_client):
    response = user_client.post(
        "/admin/content",
        data={
            "login_title": "Капитал под присмотром",
            "login_accent": "присмотром",
            "register_title": "Откройте свой счёт",
            "register_accent": "счёт",
            "point_1": "Спокойный учёт",
            "point_2": "Импорт выписок",
            "point_3": "",
        },
        follow_redirects=True,
    )
    assert "Тексты сохранены" in response.get_data(as_text=True)

    user_client.post("/logout")
    html = user_client.get("/login").get_data(as_text=True)
    assert "Капитал" in html and "<em>присмотром</em>" in html
    assert "Спокойный учёт" in html and "Импорт выписок" in html

    register_html = user_client.get("/register").get_data(as_text=True)
    assert "Откройте свой" in register_html and "<em>счёт</em>" in register_html
    assert "Спокойный учёт" in register_html


def test_make_admin_cli(app, other_client):
    result = app.test_cli_runner().invoke(args=["make-admin", "bob"])
    assert result.exit_code == 0 and "теперь администратор" in result.output
    with app.app_context():
        assert db.session.query(User).filter_by(username="bob").one().is_admin is True


def test_user_detail_shows_profile_and_stats(app, user_client, other_client):
    bob_id = _user_id(app, "bob")
    html = user_client.get(f"/admin/users/{bob_id}").get_data(as_text=True)
    assert "bob@example.com" in html and "Профиль" in html
    assert "Выдать права администратора" in html
    assert user_client.get("/admin/users/99999").status_code == 404

