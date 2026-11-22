"""Горячая линия: обращения, чат помощника, права и изоляция пользователей."""
from app.extensions import db
from app.models import AdminLog, SupportMessage, SupportTicket, User

from .conftest import register


def _form(message="Не получается добавить операцию, помогите", topic="operations"):
    return {"topic": topic, "message": message}


def _ticket_id(app):
    with app.app_context():
        return db.session.query(SupportTicket).order_by(SupportTicket.id).one().id


def _user_id(app, username):
    with app.app_context():
        return db.session.query(User).filter_by(username=username).one().id


def _grant_helper(client, app, username):
    return client.post(
        f"/admin/users/{_user_id(app, username)}/helper", follow_redirects=True
    )


def test_support_requires_login(client):
    for url in ("/support/", "/support/new"):
        response = client.get(url)
        assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_user_creates_ticket_and_sees_chat(app, user_client, other_client):
    response = other_client.post("/support/new", data=_form(), follow_redirects=True)
    html = response.get_data(as_text=True)
    assert "Обращение отправлено" in html
    assert "Операции и категории" in html and "Помощник" in html

    with app.app_context():
        ticket = db.session.query(SupportTicket).one()
        assert ticket.user.username == "bob"
        assert ticket.status == "open" and ticket.subject == "Операции и категории"
        message = db.session.query(SupportMessage).one()
        assert message.body.startswith("Не получается") and not message.is_staff

    index = other_client.get("/support/").get_data(as_text=True)
    assert "Мои обращения" in index and "Операции и категории" in index


def test_foreign_ticket_is_hidden_from_regular_users(app, user_client, other_client):
    other_client.post("/support/new", data=_form(), follow_redirects=True)
    ticket_id = _ticket_id(app)

    # Администратор — сотрудник поддержки, он видит любое обращение.
    assert user_client.get(f"/support/{ticket_id}").status_code == 200

    carol = user_client.application.test_client()
    register(carol, "carol", "carol@example.com")
    assert carol.get(f"/support/{ticket_id}").status_code == 404
    assert carol.post(f"/support/{ticket_id}/reply", data={"message": "Привет"}).status_code == 404


def test_helper_sees_queue_replies_and_auto_assigns(app, user_client, other_client):
    carol = user_client.application.test_client()
    register(carol, "carol", "carol@example.com")
    carol.post("/support/new", data=_form(topic="account"), follow_redirects=True)
    ticket_id = _ticket_id(app)

    assert "теперь помощник горячей линии" in _grant_helper(user_client, app, "bob").get_data(as_text=True)

    queue = other_client.get("/support/").get_data(as_text=True)
    assert "Очередь обращений" in queue and "Вход и аккаунт" in queue and "carol" in queue

    thread = other_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "Взять в работу" in thread and "Не получается" in thread

    reply = other_client.post(
        f"/support/{ticket_id}/reply",
        data={"message": "Проверьте, пожалуйста, дату операции."},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Сообщение отправлено" in reply and "Проверьте, пожалуйста" in reply

    with app.app_context():
        ticket = db.session.get(SupportTicket, ticket_id)
        assert ticket.status == "answered" and ticket.assignee.username == "bob"
        roles = [(m.author_name, m.is_staff) for m in ticket.messages]
        assert roles == [("carol", False), ("bob", True)]

    seen = carol.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "Проверьте, пожалуйста" in seen and "Есть ответ" in seen

    queue_after = other_client.get("/support/").get_data(as_text=True)
    assert "Очередь пуста" in queue_after  # ответ отправлен, обращение больше не ждёт

    all_tickets = other_client.get("/support/?view=all").get_data(as_text=True)
    assert "Вход и аккаунт" in all_tickets and "Есть ответ" in all_tickets


def test_regular_user_cannot_use_helper_actions(app, user_client, other_client):
    user_client.post("/support/new", data=_form(topic="budgets"), follow_redirects=True)
    ticket_id = _ticket_id(app)

    html = other_client.get("/support/").get_data(as_text=True)
    assert "Очередь обращений" not in html and "Бюджеты и аналитика" not in html
    assert other_client.post(f"/support/{ticket_id}/assign").status_code == 403
    assert other_client.post(f"/support/{ticket_id}/reply", data={"message": "Ответ"}).status_code == 404


def test_close_reopen_and_messages_json(app, user_client, other_client):
    other_client.post("/support/new", data=_form(), follow_redirects=True)
    ticket_id = _ticket_id(app)
    with app.app_context():
        first_id = db.session.query(SupportMessage).one().id

    payload = other_client.get(f"/support/{ticket_id}/messages?after=0").get_json()
    assert payload["status"] == "open"
    assert len(payload["messages"]) == 1
    assert payload["messages"][0]["mine"] is True and not payload["messages"][0]["staff"]

    empty = other_client.get(f"/support/{ticket_id}/messages?after={first_id}").get_json()
    assert empty["messages"] == []

    closed = other_client.post(f"/support/{ticket_id}/close", follow_redirects=True).get_data(as_text=True)
    assert "Обращение закрыто" in closed and "Открыть заново" in closed

    blocked = other_client.post(
        f"/support/{ticket_id}/reply", data={"message": "Ещё вопрос"}, follow_redirects=True
    ).get_data(as_text=True)
    assert "Откройте его заново, чтобы продолжить переписку" in blocked

    reopened = other_client.post(f"/support/{ticket_id}/reopen", follow_redirects=True)
    assert "открыто заново" in reopened.get_data(as_text=True)


def test_ticket_validation(app, user_client, other_client):
    short = other_client.post("/support/new", data={"topic": "operations", "message": "коротко"})
    assert short.status_code == 200 and "от 10 до 2000" in short.get_data(as_text=True)
    invalid_kind = other_client.post("/support/new", data={"topic": "unknown", "message": _form()["message"]})
    assert invalid_kind.status_code == 200
    with app.app_context():
        assert db.session.query(SupportTicket).count() == 0


def test_admin_grants_and_revokes_helper_rights(app, user_client, other_client):
    bob_id = _user_id(app, "bob")
    granted = _grant_helper(user_client, app, "bob").get_data(as_text=True)
    assert "теперь помощник горячей линии" in granted

    with app.app_context():
        assert db.session.get(User, bob_id).is_helper is True
        log = db.session.query(AdminLog).filter_by(action="role_helper", target="@bob").one()
        assert log.actor.username == "alice"

    filtered = user_client.get("/admin/users?role=helper").get_data(as_text=True)
    assert "bob@example.com" in filtered and "помощник" in filtered

    detail = user_client.get(f"/admin/users/{bob_id}").get_data(as_text=True)
    assert "Снять права помощника" in detail

    revoked = _grant_helper(user_client, app, "bob").get_data(as_text=True)
    assert "теперь не помощник" in revoked
    with app.app_context():
        assert db.session.get(User, bob_id).is_helper is False
        assert (
            db.session.query(AdminLog)
            .filter_by(action="role_helper_off", target="@bob")
            .one()
            .actor.username
            == "alice"
        )


def test_admin_cannot_change_own_helper_rights(app, user_client):
    alice_id = _user_id(app, "alice")
    html = user_client.post(f"/admin/users/{alice_id}/helper", follow_redirects=True).get_data(as_text=True)
    assert "Нельзя изменить собственные права помощника" in html


def test_make_helper_cli(app, user_client, other_client):
    result = app.test_cli_runner().invoke(args=["make-helper", "bob"])
    assert result.exit_code == 0 and "помощник" in result.output
    with app.app_context():
        assert db.session.query(User).filter_by(username="bob").one().is_helper is True


def test_nav_has_support_and_badge_for_staff(app, user_client, other_client):
    other_client.post("/support/new", data=_form(), follow_redirects=True)
    html = user_client.get("/").get_data(as_text=True)
    assert "Поддержка" in html and 'class="nav-badge"' in html

    # Обычный пользователь тоже видит раздел, но без счётчика чужих обращений.
    bob_home = other_client.get("/").get_data(as_text=True)
    assert "Поддержка" in bob_home
    assert "Очередь обращений" not in bob_home


def test_urgent_ticket_sorts_first_and_staff_can_toggle(app, user_client, other_client):
    other_client.post(
        "/support/new",
        data={"topic": "account", "message": "Обычный вопрос про вход и пароль."},
        follow_redirects=True,
    )
    other_client.post(
        "/support/new",
        data={
            "topic": "operations",
            "message": "Срочный вопрос: не получается добавить операцию.",
            "urgent": "y",
        },
        follow_redirects=True,
    )
    with app.app_context():
        tickets = db.session.query(SupportTicket).order_by(SupportTicket.id).all()
        assert tickets[0].priority == "normal"
        assert tickets[1].priority == "urgent"
        urgent_id = tickets[1].id

    queue = user_client.get("/support/").get_data(as_text=True)
    assert "Срочно" in queue and "Срочные" in queue
    # Срочное обращение выше обычного, несмотря на более позднее создание.
    assert queue.index("Операции и категории") < queue.index("Вход и аккаунт")

    urgent_view = user_client.get("/support/?view=urgent").get_data(as_text=True)
    assert "Операции и категории" in urgent_view and "Вход и аккаунт" not in urgent_view

    assert other_client.post(f"/support/{urgent_id}/priority").status_code == 403

    toggled = user_client.post(
        f"/support/{urgent_id}/priority", follow_redirects=True
    ).get_data(as_text=True)
    assert "Срочность снята" in toggled
    with app.app_context():
        assert db.session.get(SupportTicket, urgent_id).priority == "normal"


def test_internal_notes_are_hidden_from_author(app, user_client, other_client):
    other_client.post("/support/new", data=_form(), follow_redirects=True)
    ticket_id = _ticket_id(app)

    sent = user_client.post(
        f"/support/{ticket_id}/reply",
        data={
            "message": "Внутренняя проверка: операция есть в выписке, жду ответ банка.",
            "internal": "y",
        },
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Внутренняя заметка добавлена" in sent
    assert "Внутренняя проверка" in sent

    with app.app_context():
        ticket = db.session.get(SupportTicket, ticket_id)
        assert ticket.status == "open" and ticket.seen_by_user is True
        note = db.session.query(SupportMessage).filter_by(is_internal=True).one()
        assert note.is_staff is True and note.author_name == "alice"
        note_id = note.id
        public_id = (
            db.session.query(SupportMessage).filter_by(is_internal=False).one().id
        )

    author_page = other_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "Внутренняя проверка" not in author_page
    author_payload = other_client.get(
        f"/support/{ticket_id}/messages?after={public_id}"
    ).get_json()
    assert author_payload["messages"] == []

    staff_page = user_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "Внутренняя проверка" in staff_page and "заметка" in staff_page
    staff_payload = user_client.get(
        f"/support/{ticket_id}/messages?after={public_id}"
    ).get_json()
    assert [item["id"] for item in staff_payload["messages"]] == [note_id]
    assert staff_payload["messages"][0]["internal"] is True

    # Заметку можно оставить и после закрытия — она не попадёт автору.
    other_client.post(f"/support/{ticket_id}/close", follow_redirects=True)
    closed_note = user_client.post(
        f"/support/{ticket_id}/reply",
        data={"message": "Итог для команды: вопрос решён.", "internal": "y"},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Внутренняя заметка добавлена" in closed_note
    author_closed = other_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "Итог для команды" not in author_closed


def test_rating_after_close_and_average(app, user_client, other_client):
    other_client.post("/support/new", data=_form(), follow_redirects=True)
    ticket_id = _ticket_id(app)

    early = other_client.post(
        f"/support/{ticket_id}/rate", data={"rating": "5"}, follow_redirects=True
    ).get_data(as_text=True)
    assert "после закрытия" in early

    user_client.post(
        f"/support/{ticket_id}/reply",
        data={"message": "Проверил — всё исправлено, попробуйте ещё раз."},
        follow_redirects=True,
    )
    other_client.post(f"/support/{ticket_id}/close", follow_redirects=True)

    page = other_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "Как мы справились" in page and "Отлично" in page

    rated = other_client.post(
        f"/support/{ticket_id}/rate",
        data={"rating": "5", "comment": "Очень помогли, спасибо!"},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Спасибо за оценку" in rated
    with app.app_context():
        ticket = db.session.get(SupportTicket, ticket_id)
        assert ticket.rating == 5
        assert ticket.rating_comment == "Очень помогли, спасибо!"
        assert ticket.rated_at is not None

    staff_page = user_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "5/5" in staff_page and "Очень помогли, спасибо!" in staff_page

    closed_queue = user_client.get("/support/?view=closed").get_data(as_text=True)
    assert "средняя оценка 5,0" in closed_queue

    # Оценить может только автор обращения.
    assert (
        user_client.post(
            f"/support/{ticket_id}/rate", data={"rating": "1"}
        ).status_code
        == 403
    )

    # Оценку можно изменить: сохраняется последний вариант и новый комментарий.
    changed = other_client.post(
        f"/support/{ticket_id}/rate",
        data={"rating": "4", "comment": "В целом хорошо, но ждал дольше обычного."},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Спасибо за оценку" in changed
    with app.app_context():
        ticket = db.session.get(SupportTicket, ticket_id)
        assert ticket.rating == 4
        assert ticket.rating_comment == "В целом хорошо, но ждал дольше обычного."


def test_faq_search_and_topics(user_client):
    anonymous = user_client.application.test_client()
    assert anonymous.get("/support/faq").status_code == 302

    page = user_client.get("/support/faq").get_data(as_text=True)
    assert "База знаний" in page and "Как сменить пароль" in page

    found = user_client.get("/support/faq?q=импорт").get_data(as_text=True)
    assert "Как импортировать выписку банка" in found
    assert "Как сменить пароль" not in found

    accounts = user_client.get("/support/faq?topic=accounts").get_data(as_text=True)
    assert "Как добавить карту, вклад или кредит" in accounts
    assert "Как сменить пароль" not in accounts

    empty = user_client.get("/support/faq?q=абракадабра").get_data(as_text=True)
    assert "Ничего не нашлось" in empty


def test_queue_search_and_quick_replies(app, user_client, other_client):
    other_client.post("/support/new", data=_form(topic="account"), follow_redirects=True)
    carol = app.test_client()
    register(carol, "carol", "carol@example.com")
    carol.post(
        "/support/new",
        data={"topic": "operations", "message": "Не получается добавить операцию."},
        follow_redirects=True,
    )

    found = user_client.get("/support/?q=carol").get_data(as_text=True)
    assert "Операции и категории" in found and "Вход и аккаунт" not in found

    nothing = user_client.get("/support/?q=zzz").get_data(as_text=True)
    assert "Ничего не найдено" in nothing

    with app.app_context():
        ticket_id = (
            db.session.query(SupportTicket)
            .filter(SupportTicket.subject == "Операции и категории")
            .one()
            .id
        )

    staff_page = user_client.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "data-canned" in staff_page and "Внутренняя заметка" in staff_page

    author_page = carol.get(f"/support/{ticket_id}").get_data(as_text=True)
    assert "data-canned" not in author_page
    assert "Внутренняя заметка" not in author_page
