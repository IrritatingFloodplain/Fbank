"""Регистрация, вход и выход."""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..forms import LoginForm, RegistrationForm
from ..models import User
from ..services import create_default_categories
from ..site_content import get_texts
from ..utils import is_safe_redirect_target

bp = Blueprint("auth", __name__)


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    form = RegistrationForm()
    if form.validate_on_submit():
        # Первый зарегистрированный пользователь становится администратором сервиса.
        first_user = (db.session.scalar(select(func.count(User.id))) or 0) == 0
        user = User(
            username=form.username.data,
            email=form.email.data,
            currency=form.currency.data or "EUR",
            is_admin=first_user,
        )
        user.set_password(form.password.data)
        db.session.add(user)
        try:
            # Пользователь и его стандартные категории сохраняются одной транзакцией.
            db.session.flush()
            create_default_categories(user.id)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Пользователь с таким именем или e-mail уже существует.", "danger")
        except SQLAlchemyError:
            db.session.rollback()
            flash("Не удалось создать аккаунт из-за ошибки базы данных. Попробуйте ещё раз.", "danger")
        else:
            login_user(user)
            flash("Аккаунт создан. Добро пожаловать в FinanceTracker!", "success")
            return redirect(url_for("dashboard.index"))
    return render_template("auth/register.html", form=form, site=get_texts())


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    form = LoginForm()
    if form.validate_on_submit():
        identifier = form.login.data.strip().lower()
        user = db.session.scalar(
            select(User).where(
                or_(func.lower(User.username) == identifier, func.lower(User.email) == identifier)
            )
        )
        if user is not None and user.check_password(form.password.data):
            if user.is_blocked:
                flash("Аккаунт заблокирован. Обратитесь к администратору сервиса.", "danger")
                return render_template("auth/login.html", form=form, site=get_texts())
            login_user(user, remember=form.remember.data)
            flash(f"С возвращением, {user.username}!", "success")
            target = request.args.get("next")
            if is_safe_redirect_target(target):
                return redirect(target)
            return redirect(url_for("dashboard.index"))
        # Сообщение одинаково для неверного логина и пароля.
        flash("Неверное имя пользователя или пароль.", "danger")
    return render_template("auth/login.html", form=form, site=get_texts())


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("Вы вышли из аккаунта.", "info")
    return redirect(url_for("auth.login"))
