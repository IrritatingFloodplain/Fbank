"""Горячая линия: обращения пользователей и чат с помощниками.

Пользователь открывает обращение, помощник (is_helper) или администратор видит
очередь, отвечает в чате, берёт обращение в работу и закрывает его. Чужое
обращение обычному пользователю недоступно (404), помощнику — доступно.
"""
from __future__ import annotations

import datetime as dt

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, select
from sqlalchemy.orm import joinedload

from .. import support as support_lib
from ..extensions import db
from ..forms import SupportRatingForm, SupportReplyForm, SupportTicketForm
from ..models import SupportMessage, SupportTicket
from ..utils import commit_session

bp = Blueprint("support", __name__)

QUEUE_VIEWS = ("open", "urgent", "mine", "all", "closed")


def _ticket_or_404(ticket_id: int, *, staff_only: bool = False) -> SupportTicket:
    ticket = db.session.get(SupportTicket, ticket_id)
    if ticket is None:
        abort(404)
    if staff_only:
        if not support_lib.is_staff(current_user):
            abort(403)
    elif not support_lib.can_view(current_user, ticket):
        # Чужое обращение неотличимо от несуществующего.
        abort(404)
    return ticket


def _message_counts(ticket_ids: list[int]) -> dict[int, int]:
    """Количество видимых автору сообщений для списка обращений одним запросом."""
    if not ticket_ids:
        return {}
    rows = db.session.execute(
        select(SupportMessage.ticket_id, func.count(SupportMessage.id))
        .where(
            SupportMessage.ticket_id.in_(ticket_ids),
            SupportMessage.is_internal.is_(False),
        )
        .group_by(SupportMessage.ticket_id)
    ).all()
    return {ticket_id: count for ticket_id, count in rows}


@bp.route("/")
@login_required
def index():
    if support_lib.is_staff(current_user):
        view = (request.args.get("view") or "open").strip()
        if view not in QUEUE_VIEWS:
            view = "open"
        query = (request.args.get("q") or "").strip()[:80]
        stmt = (
            select(SupportTicket)
            .options(joinedload(SupportTicket.user), joinedload(SupportTicket.assignee))
            .order_by(
                # Срочные обращения всегда выше обычных, дальше — свежие.
                case((SupportTicket.priority == "urgent", 0), else_=1),
                SupportTicket.updated_at.desc(),
                SupportTicket.id.desc(),
            )
        )
        if view == "open":
            stmt = stmt.where(SupportTicket.status == "open")
        elif view == "urgent":
            stmt = stmt.where(
                SupportTicket.priority == "urgent",
                SupportTicket.status != "closed",
            )
        elif view == "mine":
            stmt = stmt.where(
                SupportTicket.assignee_id == current_user.id,
                SupportTicket.status != "closed",
            )
        elif view == "closed":
            stmt = stmt.where(SupportTicket.status == "closed")
        tickets = list(db.session.scalars(stmt.limit(200)))
        if query:
            needle = query.casefold()
            tickets = [
                ticket
                for ticket in tickets
                if needle in ticket.subject.casefold()
                or needle in ticket.user.username.casefold()
                or needle in str(ticket.id)
            ]

        totals = db.session.execute(
            select(
                func.count(SupportTicket.id),
                func.sum(case((SupportTicket.status == "open", 1), else_=0)),
                func.sum(
                    case(
                        (
                            (SupportTicket.assignee_id == current_user.id)
                            & (SupportTicket.status != "closed"),
                            1,
                        ),
                        else_=0,
                    )
                ),
                func.sum(case((SupportTicket.status == "closed", 1), else_=0)),
                func.sum(
                    case(
                        (
                            (SupportTicket.priority == "urgent")
                            & (SupportTicket.status != "closed"),
                            1,
                        ),
                        else_=0,
                    )
                ),
            )
        ).one()
        rating_row = db.session.execute(
            select(func.avg(SupportTicket.rating), func.count(SupportTicket.rating)).where(
                SupportTicket.status == "closed"
            )
        ).one()
        return render_template(
            "support/index.html",
            staff=True,
            tickets=tickets,
            view=view,
            query=query,
            counts={
                "all": int(totals[0] or 0),
                "open": int(totals[1] or 0),
                "mine": int(totals[2] or 0),
                "closed": int(totals[3] or 0),
                "urgent": int(totals[4] or 0),
            },
            avg_rating=rating_row[0],
            avg_rating_text=support_lib.rating_average_text(rating_row[0]),
            rated_count=int(rating_row[1] or 0),
            message_counts=_message_counts([ticket.id for ticket in tickets]),
            status_labels=support_lib.STATUS_LABELS,
            topics=support_lib.TOPICS,
            priorities=support_lib.PRIORITIES,
            rating_labels=support_lib.RATING_LABELS,
        )

    tickets = list(
        db.session.scalars(
            select(SupportTicket)
            .options(joinedload(SupportTicket.assignee))
            .where(SupportTicket.user_id == current_user.id)
            .order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc())
        )
    )
    return render_template(
        "support/index.html",
        staff=False,
        tickets=tickets,
        view="own",
        query="",
        counts={
            "mine": sum(1 for ticket in tickets if ticket.status != "closed"),
            "answered": sum(
                1 for ticket in tickets if ticket.status == "answered" and not ticket.seen_by_user
            ),
            "closed": sum(1 for ticket in tickets if ticket.status == "closed"),
        },
        message_counts=_message_counts([ticket.id for ticket in tickets]),
        status_labels=support_lib.STATUS_LABELS,
        topics=support_lib.TOPICS,
        priorities=support_lib.PRIORITIES,
        rating_labels=support_lib.RATING_LABELS,
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    form = SupportTicketForm()
    if form.validate_on_submit():
        ticket = SupportTicket(
            user_id=current_user.id,
            subject=support_lib.topic_label(form.topic.data),
            status="open",
            priority="urgent" if form.urgent.data else "normal",
            seen_by_user=True,
        )
        db.session.add(ticket)
        db.session.flush()
        db.session.add(
            SupportMessage(
                ticket_id=ticket.id,
                author_id=current_user.id,
                author_name=current_user.username,
                is_staff=False,
                body=form.message.data,
            )
        )
        if commit_session():
            flash("Обращение отправлено. Ответ помощника появится в этом чате.", "success")
            return redirect(url_for("support.ticket", ticket_id=ticket.id))
    return render_template("support/new.html", form=form, topics=support_lib.TOPICS)


@bp.route("/<int:ticket_id>")
@login_required
def ticket(ticket_id):
    ticket = _ticket_or_404(ticket_id)
    staff = support_lib.is_staff(current_user)
    # Автор открыл ответ помощника — счётчик непрочитанных в меню сбрасывается.
    if ticket.user_id == current_user.id and ticket.status == "answered" and not ticket.seen_by_user:
        ticket.seen_by_user = True
        commit_session()
    stmt = (
        select(SupportMessage)
        .where(SupportMessage.ticket_id == ticket.id)
        .order_by(SupportMessage.id)
    )
    if not staff:
        # Внутренние заметки помощников автору не показываем никогда.
        stmt = stmt.where(SupportMessage.is_internal.is_(False))
    messages = list(db.session.scalars(stmt))
    rating_form = None
    if ticket.user_id == current_user.id and ticket.status == "closed":
        rating_form = SupportRatingForm(
            rating=str(ticket.rating) if ticket.rating else None,
            comment=ticket.rating_comment or "",
        )
    return render_template(
        "support/ticket.html",
        ticket=ticket,
        messages=messages,
        notes_count=sum(1 for message in messages if message.is_internal),
        reply_form=SupportReplyForm(),
        rating_form=rating_form,
        status=support_lib.status_meta(ticket.status),
        priority=support_lib.priority_meta(ticket.priority),
        staff=staff,
        topics=support_lib.TOPICS,
        rating_labels=support_lib.RATING_LABELS,
    )


@bp.route("/<int:ticket_id>/reply", methods=["POST"])
@login_required
def reply(ticket_id):
    ticket = _ticket_or_404(ticket_id)
    staff = support_lib.is_staff(current_user)
    form = SupportReplyForm()
    # Внутреннюю заметку помощник может оставить и в закрытом обращении.
    internal = bool(staff and form.internal.data)
    if ticket.status == "closed" and not internal:
        flash("Обращение закрыто. Откройте его заново, чтобы продолжить переписку.", "warning")
        return redirect(url_for("support.ticket", ticket_id=ticket.id))
    if not form.validate_on_submit():
        flash("Сообщение не отправлено: проверьте текст (до 2000 символов).", "danger")
        return redirect(url_for("support.ticket", ticket_id=ticket.id))

    db.session.add(
        SupportMessage(
            ticket_id=ticket.id,
            author_id=current_user.id,
            author_name=current_user.username,
            is_staff=staff,
            is_internal=internal,
            body=form.message.data,
        )
    )
    if internal:
        # Заметка не меняет статус и не сигналит автору — это рабочая пометка.
        if ticket.assignee_id is None:
            ticket.assignee_id = current_user.id
        ticket.touch()
        if commit_session():
            flash("Внутренняя заметка добавлена — автор её не увидит.", "success")
        return redirect(url_for("support.ticket", ticket_id=ticket.id))

    if staff:
        ticket.status = "answered"
        ticket.seen_by_user = False
        # Первый ответ помощника автоматически берёт обращение в работу.
        if ticket.assignee_id is None:
            ticket.assignee_id = current_user.id
    else:
        ticket.status = "open"
        ticket.seen_by_user = True
    ticket.touch()
    if commit_session():
        flash("Сообщение отправлено.", "success")
    return redirect(url_for("support.ticket", ticket_id=ticket.id))


@bp.route("/<int:ticket_id>/close", methods=["POST"])
@login_required
def close(ticket_id):
    ticket = _ticket_or_404(ticket_id)
    if ticket.status == "closed":
        flash("Обращение уже закрыто.", "info")
    else:
        ticket.status = "closed"
        ticket.seen_by_user = True
        ticket.touch()
        if commit_session():
            flash("Обращение закрыто. Спасибо за обратную связь!", "success")
    return redirect(url_for("support.ticket", ticket_id=ticket.id))


@bp.route("/<int:ticket_id>/reopen", methods=["POST"])
@login_required
def reopen(ticket_id):
    ticket = _ticket_or_404(ticket_id)
    if ticket.status != "closed":
        flash("Обращение и так открыто.", "info")
    else:
        ticket.status = "open"
        ticket.seen_by_user = True
        ticket.touch()
        if commit_session():
            flash("Обращение открыто заново — помощник сможет ответить.", "success")
    return redirect(url_for("support.ticket", ticket_id=ticket.id))


@bp.route("/<int:ticket_id>/assign", methods=["POST"])
@login_required
def assign(ticket_id):
    ticket = _ticket_or_404(ticket_id, staff_only=True)
    if ticket.assignee_id == current_user.id:
        ticket.assignee_id = None
        flash("Обращение снято с вас.", "info")
    else:
        ticket.assignee_id = current_user.id
        flash("Обращение взято в работу.", "success")
    ticket.touch()
    commit_session()
    return redirect(url_for("support.ticket", ticket_id=ticket.id))


@bp.route("/<int:ticket_id>/priority", methods=["POST"])
@login_required
def priority(ticket_id):
    """Помощник помечает обращение срочным или снимает срочность."""
    ticket = _ticket_or_404(ticket_id, staff_only=True)
    if ticket.status == "closed":
        flash("Закрытое обращение нельзя пометить срочным.", "info")
        return redirect(url_for("support.ticket", ticket_id=ticket.id))
    if ticket.priority == "urgent":
        ticket.priority = "normal"
        flash("Срочность снята.", "info")
    else:
        ticket.priority = "urgent"
        flash("Обращение помечено срочным — оно поднимется в очереди.", "success")
    ticket.touch()
    commit_session()
    return redirect(url_for("support.ticket", ticket_id=ticket.id))


@bp.route("/<int:ticket_id>/rate", methods=["POST"])
@login_required
def rate(ticket_id):
    """Автор оценивает помощь после закрытия обращения."""
    ticket = _ticket_or_404(ticket_id)
    if ticket.user_id != current_user.id:
        abort(403)
    if ticket.status != "closed":
        flash("Оценить помощь можно после закрытия обращения.", "warning")
        return redirect(url_for("support.ticket", ticket_id=ticket.id))
    form = SupportRatingForm()
    if not form.validate_on_submit():
        flash("Оценка не сохранена: выберите вариант и проверьте комментарий.", "danger")
        return redirect(url_for("support.ticket", ticket_id=ticket.id))
    ticket.rating = int(form.rating.data)
    ticket.rating_comment = form.comment.data or None
    ticket.rated_at = dt.datetime.now(dt.timezone.utc)
    if commit_session():
        flash("Спасибо за оценку! Она поможет сделать поддержку лучше.", "success")
    return redirect(url_for("support.ticket", ticket_id=ticket.id))


@bp.route("/faq")
@login_required
def faq():
    """База знаний: типовые вопросы и поиск по ним."""
    query = (request.args.get("q") or "").strip()[:80]
    topic = (request.args.get("topic") or "").strip()
    if topic not in support_lib.TOPICS:
        topic = ""
    articles = support_lib.faq_articles(query=query, topic=topic or None)
    groups = []
    for key, meta in support_lib.TOPICS.items():
        items = [article for article in articles if article["topic"] == key]
        if items:
            groups.append((key, meta, items))
    return render_template(
        "support/faq.html",
        query=query,
        topic=topic,
        groups=groups,
        total=len(articles),
        topics=support_lib.TOPICS,
        topic_counts=support_lib.faq_counts(),
        total_articles=len(support_lib.FAQ_ARTICLES),
    )


@bp.route("/<int:ticket_id>/messages")
@login_required
def messages_json(ticket_id):
    """Новые сообщения для живого обновления чата (main.js опрашивает раз в 7 секунд)."""
    ticket = _ticket_or_404(ticket_id)
    staff = support_lib.is_staff(current_user)
    try:
        after = max(0, int(request.args.get("after") or 0))
    except (TypeError, ValueError):
        after = 0
    stmt = (
        select(SupportMessage)
        .where(SupportMessage.ticket_id == ticket.id, SupportMessage.id > after)
        .order_by(SupportMessage.id)
    )
    if not staff:
        stmt = stmt.where(SupportMessage.is_internal.is_(False))
    rows = db.session.scalars(stmt)
    return jsonify(
        {
            "status": ticket.status,
            "status_label": support_lib.status_meta(ticket.status)["label"],
            "messages": [
                {
                    "id": message.id,
                    "author": message.author_name,
                    "staff": bool(message.is_staff),
                    "internal": bool(message.is_internal),
                    "body": message.body,
                    "time": message.created_at.strftime("%d.%m %H:%M"),
                    "mine": message.author_id == current_user.id,
                }
                for message in rows
            ],
        }
    )
