"""Админка: обзор сервиса, пользователи, лозунги, тексты и журнал действий.

Доступ только для current_user.is_admin. Все изменения проходят через формы с CSRF
и записываются в журнал AdminLog — чтобы было видно, кто и что сделал.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import joinedload

from ..db_init import SCHEMA_VERSION
from ..extensions import db
from ..forms import SiteContentForm, SloganForm
from ..models import AdminLog, Budget, Category, Slogan, SupportTicket, Transaction, User
from ..services import MONTH_SHORT, month_key, shift_month
from ..site_content import TEXT_DEFAULTS, get_texts, save_texts, slogan_of_the_day
from ..utils import commit_session, is_safe_redirect_target

bp = Blueprint("admin", __name__)

USERS_PER_PAGE = 15
AUDIT_PER_PAGE = 30

ACTION_LABELS = {
    "role_admin": "Выдал права администратора",
    "role_user": "Снял права администратора",
    "role_helper": "Выдал права помощника",
    "role_helper_off": "Снял права помощника",
    "block": "Заблокировал аккаунт",
    "unblock": "Разблокировал аккаунт",
    "delete_user": "Удалил аккаунт",
    "slogan_create": "Добавил лозунг",
    "slogan_update": "Изменил лозунг",
    "slogan_toggle": "Переключил лозунг",
    "slogan_delete": "Удалил лозунг",
    "content_update": "Обновил тексты экранов входа",
}


def admin_required(view):
    """Только администратор: иначе 403 (для гостя — обычный редирект на вход)."""

    @login_required
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapper


def _log(action: str, target: str = "", detail: str = "") -> None:
    """Добавляет запись в журнал. Commit делает вызывающий код."""
    db.session.add(
        AdminLog(
            actor_id=current_user.id,
            action=action,
            target=(target or "")[:255],
            detail=(detail or "")[:1000],
        )
    )


def _redirect_back(endpoint: str, **values):
    target = request.form.get("next")
    if is_safe_redirect_target(target):
        return redirect(target)
    return redirect(url_for(endpoint, **values))


def _admin_count() -> int:
    return db.session.scalar(select(func.count(User.id)).where(User.is_admin.is_(True))) or 0


def _helper_count() -> int:
    return db.session.scalar(select(func.count(User.id)).where(User.is_helper.is_(True))) or 0


def _transaction_count(user_id: int) -> int:
    return db.session.scalar(select(func.count(Transaction.id)).where(Transaction.user_id == user_id)) or 0


@dataclass
class AdminFilters:
    q: str = ""
    role: str = ""
    page: int = 1

    def query_args(self, **overrides) -> dict:
        data = {
            "q": self.q or None,
            "role": self.role or None,
            "page": self.page if self.page > 1 else None,
        }
        data.update(overrides)
        return {key: value for key, value in data.items() if value not in (None, "")}


def _parse_filters(args) -> AdminFilters:
    role = (args.get("role") or "").strip()
    if role not in {"admin", "helper", "user", "blocked"}:
        role = ""
    try:
        page = max(1, int(args.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    return AdminFilters(q=(args.get("q") or "").strip()[:80], role=role, page=page)


# --------------------------------------------------------------------------
# Обзор
# --------------------------------------------------------------------------
@bp.route("/")
@admin_required
def index():
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    start_30 = now - dt.timedelta(days=30)

    users_total = db.session.scalar(select(func.count(User.id))) or 0
    users_new = db.session.scalar(select(func.count(User.id)).where(User.created_at >= start_30)) or 0
    admins_total = _admin_count()
    helpers_total = _helper_count()
    blocked_total = db.session.scalar(select(func.count(User.id)).where(User.is_blocked.is_(True))) or 0

    tx_total = db.session.scalar(select(func.count(Transaction.id))) or 0
    tx_30 = db.session.scalar(select(func.count(Transaction.id)).where(Transaction.created_at >= start_30)) or 0
    authors_30 = db.session.scalar(
        select(func.count(func.distinct(Transaction.user_id))).where(Transaction.created_at >= start_30)
    ) or 0

    budgets_total = db.session.scalar(select(func.count(Budget.id))) or 0
    categories_total = db.session.scalar(select(func.count(Category.id))) or 0
    slogans_total = db.session.scalar(select(func.count(Slogan.id))) or 0
    slogans_active = db.session.scalar(
        select(func.count(Slogan.id)).where(Slogan.is_active.is_(True))
    ) or 0

    # Ряд из шести месяцев: регистрации и операции. Ширина полос — в процентах от максимума.
    first_year, first_month = shift_month(now.year, now.month, -5)
    series_start = dt.datetime(first_year, first_month, 1)
    reg_key = month_key(User.created_at)
    reg_rows = dict(
        db.session.execute(
            select(reg_key, func.count(User.id))
            .where(User.created_at >= series_start)
            .group_by(reg_key)
        ).all()
    )
    tx_key = month_key(Transaction.created_at)
    tx_rows = dict(
        db.session.execute(
            select(tx_key, func.count(Transaction.id))
            .where(Transaction.created_at >= series_start)
            .group_by(tx_key)
        ).all()
    )
    months = []
    year, month = first_year, first_month
    for _ in range(6):
        key = f"{year:04d}-{month:02d}"
        months.append(
            {
                "label": f"{MONTH_SHORT[month - 1]} {year}",
                "registrations": int(reg_rows.get(key, 0)),
                "operations": int(tx_rows.get(key, 0)),
            }
        )
        year, month = shift_month(year, month, 1)
    peak = max([1] + [item["registrations"] for item in months] + [item["operations"] for item in months])
    for item in months:
        item["reg_width"] = round(item["registrations"] * 100 / peak)
        item["ops_width"] = round(item["operations"] * 100 / peak)

    recent_users = list(
        db.session.scalars(select(User).order_by(User.created_at.desc(), User.id.desc()).limit(5))
    )
    recent_logs = list(
        db.session.scalars(
            select(AdminLog).options(joinedload(AdminLog.actor)).order_by(AdminLog.created_at.desc(), AdminLog.id.desc()).limit(6)
        )
    )
    top_users = db.session.execute(
        select(User, func.count(Transaction.id).label("tx_count"))
        .join(Transaction, Transaction.user_id == User.id)
        .group_by(User.id)
        .order_by(func.count(Transaction.id).desc(), User.username)
        .limit(5)
    ).all()

    return render_template(
        "admin/index.html",
        users_total=users_total,
        users_new=users_new,
        admins_total=admins_total,
        helpers_total=helpers_total,
        blocked_total=blocked_total,
        tx_total=tx_total,
        tx_30=tx_30,
        authors_30=authors_30,
        budgets_total=budgets_total,
        categories_total=categories_total,
        slogans_total=slogans_total,
        slogans_active=slogans_active,
        months=months,
        recent_users=recent_users,
        recent_logs=recent_logs,
        top_users=top_users,
        slogan_today=slogan_of_the_day(),
        schema_version=SCHEMA_VERSION,
        action_labels=ACTION_LABELS,
    )


# --------------------------------------------------------------------------
# Пользователи
# --------------------------------------------------------------------------
@bp.route("/users")
@admin_required
def users():
    filters = _parse_filters(request.args)
    stmt = select(User).order_by(User.created_at.desc(), User.id.desc())
    if filters.q:
        like = f"%{filters.q.lower()}%"
        stmt = stmt.where(
            or_(func.lower(User.username).like(like), func.lower(User.email).like(like))
        )
    if filters.role == "admin":
        stmt = stmt.where(User.is_admin.is_(True))
    elif filters.role == "helper":
        stmt = stmt.where(User.is_helper.is_(True))
    elif filters.role == "blocked":
        stmt = stmt.where(User.is_blocked.is_(True))
    elif filters.role == "user":
        stmt = stmt.where(User.is_admin.is_(False))

    pagination = db.paginate(stmt, page=filters.page, per_page=USERS_PER_PAGE, error_out=False)
    # Счётчики операций считаем отдельным запросом для текущей страницы.
    page_ids = [user.id for user in pagination.items]
    tx_counts: dict[int, int] = {}
    if page_ids:
        tx_counts = dict(
            db.session.execute(
                select(Transaction.user_id, func.count(Transaction.id))
                .where(Transaction.user_id.in_(page_ids))
                .group_by(Transaction.user_id)
            ).all()
        )
    return render_template(
        "admin/users.html",
        filters=filters,
        pagination=pagination,
        tx_counts=tx_counts,
        users_total=db.session.scalar(select(func.count(User.id))) or 0,
        admins_total=_admin_count(),
        helpers_total=_helper_count(),
    )


@bp.route("/users/<int:user_id>")
@admin_required
def user_detail(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    totals_rows = db.session.execute(
        select(Transaction.kind, func.coalesce(func.sum(Transaction.amount_cents), 0))
        .where(Transaction.user_id == user.id)
        .group_by(Transaction.kind)
    )
    totals = {kind: int(total) for kind, total in totals_rows}
    recent = list(
        db.session.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(Transaction.user_id == user.id)
            .order_by(Transaction.date.desc(), Transaction.id.desc())
            .limit(8)
        )
    )
    logs = list(
        db.session.scalars(
            select(AdminLog)
            .options(joinedload(AdminLog.actor))
            .where(AdminLog.target == f"@{user.username}")
            .order_by(AdminLog.created_at.desc(), AdminLog.id.desc())
            .limit(10)
        )
    )
    return render_template(
        "admin/user_detail.html",
        user=user,
        income_cents=totals.get("income", 0),
        expense_cents=totals.get("expense", 0),
        balance_cents=totals.get("income", 0) - totals.get("expense", 0),
        tx_count=_transaction_count(user.id),
        categories_count=db.session.scalar(
            select(func.count(Category.id)).where(Category.user_id == user.id)
        ) or 0,
        budgets_count=db.session.scalar(
            select(func.count(Budget.id)).where(Budget.user_id == user.id)
        ) or 0,
        support_count=db.session.scalar(
            select(func.count(SupportTicket.id)).where(SupportTicket.user_id == user.id)
        ) or 0,
        recent=recent,
        logs=logs,
        action_labels=ACTION_LABELS,
        is_last_admin=user.is_admin and _admin_count() <= 1,
    )


@bp.route("/users/<int:user_id>/role", methods=["POST"])
@admin_required
def toggle_role(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    if user.id == current_user.id:
        flash("Нельзя изменить собственную роль.", "danger")
        return _redirect_back("admin.users")
    if user.is_admin and _admin_count() <= 1:
        flash("В сервисе должен остаться хотя бы один администратор.", "danger")
        return _redirect_back("admin.users")
    user.is_admin = not user.is_admin
    action = "role_admin" if user.is_admin else "role_user"
    _log(action, f"@{user.username}", f"Пользователь id={user.id}")
    if commit_session():
        flash(
            f"Пользователь {user.username} теперь {'администратор' if user.is_admin else 'обычный пользователь'}.",
            "success",
        )
    return _redirect_back("admin.users")


@bp.route("/users/<int:user_id>/helper", methods=["POST"])
@admin_required
def toggle_helper(user_id):
    """Выдать или снять права помощника горячей линии."""
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    if user.id == current_user.id:
        flash("Нельзя изменить собственные права помощника.", "danger")
        return _redirect_back("admin.users")
    user.is_helper = not user.is_helper
    action = "role_helper" if user.is_helper else "role_helper_off"
    _log(action, f"@{user.username}", f"Пользователь id={user.id}")
    if commit_session():
        flash(
            f"Пользователь {user.username} теперь "
            f"{'помощник горячей линии' if user.is_helper else 'не помощник'}.",
            "success",
        )
    return _redirect_back("admin.users")


@bp.route("/users/<int:user_id>/block", methods=["POST"])
@admin_required
def toggle_block(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    if user.id == current_user.id:
        flash("Нельзя заблокировать собственный аккаунт.", "danger")
        return _redirect_back("admin.users")
    if user.is_admin and _admin_count() <= 1 and not user.is_blocked:
        flash("Нельзя заблокировать последнего администратора.", "danger")
        return _redirect_back("admin.users")
    user.is_blocked = not user.is_blocked
    _log("block" if user.is_blocked else "unblock", f"@{user.username}", f"Пользователь id={user.id}")
    if commit_session():
        flash(
            f"Аккаунт {user.username} {'заблокирован' if user.is_blocked else 'разблокирован'}.",
            "success" if not user.is_blocked else "warning",
        )
    return _redirect_back("admin.users")


@bp.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def delete_user(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    if user.id == current_user.id:
        flash("Нельзя удалить собственный аккаунт через админку.", "danger")
        return _redirect_back("admin.users")
    if user.is_admin and _admin_count() <= 1:
        flash("Нельзя удалить последнего администратора.", "danger")
        return _redirect_back("admin.users")

    username = user.username
    tx_count = _transaction_count(user.id)
    # Порядок важен: операции ссылаются на категории с RESTRICT, поэтому сначала они.
    db.session.execute(delete(Transaction).where(Transaction.user_id == user.id))
    db.session.execute(delete(Budget).where(Budget.user_id == user.id))
    db.session.execute(delete(Category).where(Category.user_id == user.id))
    db.session.execute(delete(User).where(User.id == user.id))
    _log(
        "delete_user",
        f"@{username}",
        f"Удалено операций: {tx_count}; пользователь id={user_id}",
    )
    if commit_session():
        flash(f"Аккаунт {username} удалён вместе с данными.", "success")
        return redirect(url_for("admin.users"))
    return _redirect_back("admin.users")


# --------------------------------------------------------------------------
# Лозунги
# --------------------------------------------------------------------------
@bp.route("/slogans")
@admin_required
def slogans():
    items = list(db.session.scalars(select(Slogan).order_by(Slogan.is_active.desc(), Slogan.id.desc())))
    return render_template(
        "admin/slogans.html",
        slogans=items,
        form=SloganForm(),
        slogan_today=slogan_of_the_day(),
        active_count=sum(1 for item in items if item.is_active),
    )


@bp.route("/slogans", methods=["POST"])
@admin_required
def slogan_create():
    form = SloganForm()
    if form.validate_on_submit():
        slogan = Slogan(text=form.text.data, author=form.author.data or "", is_active=True)
        db.session.add(slogan)
        _log("slogan_create", (form.text.data or "")[:120])
        if commit_session():
            flash("Лозунг добавлен и включён.", "success")
            return redirect(url_for("admin.slogans"))
    items = list(db.session.scalars(select(Slogan).order_by(Slogan.is_active.desc(), Slogan.id.desc())))
    return render_template(
        "admin/slogans.html",
        slogans=items,
        form=form,
        slogan_today=slogan_of_the_day(),
        active_count=sum(1 for item in items if item.is_active),
    )


@bp.route("/slogans/<int:slogan_id>/edit", methods=["GET", "POST"])
@admin_required
def slogan_edit(slogan_id):
    slogan = db.session.get(Slogan, slogan_id)
    if slogan is None:
        abort(404)
    form = SloganForm(obj=slogan)
    if form.validate_on_submit():
        slogan.text = form.text.data
        slogan.author = form.author.data or ""
        _log("slogan_update", slogan.text[:120], f"Лозунг id={slogan.id}")
        if commit_session():
            flash("Лозунг обновлён.", "success")
            return redirect(url_for("admin.slogans"))
    return render_template("admin/slogan_form.html", form=form, slogan=slogan)


@bp.route("/slogans/<int:slogan_id>/toggle", methods=["POST"])
@admin_required
def slogan_toggle(slogan_id):
    slogan = db.session.get(Slogan, slogan_id)
    if slogan is None:
        abort(404)
    slogan.is_active = not slogan.is_active
    _log("slogan_toggle", slogan.text[:120], "Включён" if slogan.is_active else "Выключен")
    if commit_session():
        flash(
            f"Лозунг {'включён' if slogan.is_active else 'выключен'}.",
            "success" if slogan.is_active else "info",
        )
    return _redirect_back("admin.slogans")


@bp.route("/slogans/<int:slogan_id>/delete", methods=["POST"])
@admin_required
def slogan_delete(slogan_id):
    slogan = db.session.get(Slogan, slogan_id)
    if slogan is None:
        abort(404)
    text = slogan.text
    db.session.delete(slogan)
    _log("slogan_delete", text[:120])
    if commit_session():
        flash("Лозунг удалён.", "success")
    return redirect(url_for("admin.slogans"))


# --------------------------------------------------------------------------
# Тексты экранов входа
# --------------------------------------------------------------------------
@bp.route("/content", methods=["GET", "POST"])
@admin_required
def content():
    form = SiteContentForm(data=get_texts() if request.method == "GET" else None)
    if form.validate_on_submit():
        save_texts({key: getattr(form, key).data for key in TEXT_DEFAULTS})
        _log("content_update", "Экраны входа и регистрации")
        if commit_session():
            flash("Тексты сохранены — они сразу видны на экранах входа.", "success")
            return redirect(url_for("admin.content"))
    return render_template("admin/content.html", form=form)


# --------------------------------------------------------------------------
# Журнал действий
# --------------------------------------------------------------------------
@bp.route("/audit")
@admin_required
def audit():
    try:
        page = max(1, int(request.args.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    stmt = (
        select(AdminLog)
        .options(joinedload(AdminLog.actor))
        .order_by(AdminLog.created_at.desc(), AdminLog.id.desc())
    )
    pagination = db.paginate(stmt, page=page, per_page=AUDIT_PER_PAGE, error_out=False)
    return render_template(
        "admin/audit.html",
        pagination=pagination,
        page=page,
        action_labels=ACTION_LABELS,
    )
