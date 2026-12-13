"""Настройки профиля: имя пользователя, e-mail, пароль."""
from flask import Blueprint, Response, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from .. import card as card_lib
from ..forms import CardForm, ChangePasswordForm, CurrencyForm, ProfileForm, ThemeForm
from ..rates import RateError, get_rate
from ..services import ServiceError, convert_user_amounts, get_totals
from ..themes import (
    COLOR_FIELDS,
    DEFAULT_THEME,
    THEMES,
    build_css,
    contrast_warnings,
    default_colors,
    diff_from_defaults,
    dump_overrides,
    normalize_hex,
    parse_overrides,
    resolve_colors,
    user_theme,
)
from ..utils import commit_session

bp = Blueprint("settings", __name__)


def _theme_payload() -> dict:
    """Данные для живого предпросмотра темы на странице настроек (читает main.js)."""
    overrides = parse_overrides(current_user.theme_colors)
    return {
        "current": user_theme(current_user.theme, current_user.theme_colors)[0],
        "themes": {
            key: {
                "label": theme["label"],
                "defaults": default_colors(key),
                "colors": resolve_colors(key, overrides),
            }
            for key, theme in THEMES.items()
        },
    }


def _render(profile_form=None, password_form=None, currency_form=None, theme_form=None):
    if theme_form is None:
        key, colors = user_theme(current_user.theme, current_user.theme_colors)
        theme_form = ThemeForm(
            formdata=None,
            data={"theme": key, **{f"color_{name}": value for name, value in colors.items()}},
        )
    return render_template(
        "settings/index.html",
        profile_form=profile_form
        or ProfileForm(formdata=None, obj=current_user, user=current_user),
        password_form=password_form or ChangePasswordForm(formdata=None, user=current_user),
        currency_form=currency_form or CurrencyForm(formdata=None, data={"currency": current_user.currency}),
        theme_form=theme_form,
        theme_fields=COLOR_FIELDS,
        theme_payload=_theme_payload(),
    )


@bp.route("/")
@login_required
def index():
    return _render()


@bp.route("/profile", methods=["POST"])
@login_required
def update_profile():
    form = ProfileForm(user=current_user)
    if form.validate_on_submit():
        current_user.username = form.username.data
        current_user.email = form.email.data
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Имя пользователя или e-mail уже заняты.", "danger")
        else:
            flash("Профиль обновлён.", "success")
            return redirect(url_for("settings.index"))
    return _render(profile_form=form)


@bp.route("/password", methods=["POST"])
@login_required
def change_password():
    form = ChangePasswordForm(user=current_user)
    if form.validate_on_submit():
        current_user.set_password(form.new_password.data)
        if commit_session():
            flash("Пароль изменён.", "success")
            return redirect(url_for("settings.index"))
    return _render(password_form=form)


@bp.route("/currency", methods=["POST"])
@login_required
def change_currency():
    """Меняет валюту и автоматически пересчитывает все денежные данные."""
    form = CurrencyForm()
    if form.validate_on_submit():
        old, new = current_user.currency, form.currency.data
        if new == old:
            flash(f"Валюта уже установлена: {new}.", "info")
            return redirect(url_for("settings.index"))
        try:
            rate = get_rate(old, new)
            transactions, budgets, other_records = convert_user_amounts(current_user.id, rate.value)
        except (RateError, ServiceError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return _render(currency_form=form)
        current_user.currency = new
        if commit_session():
            when = f" (данные на {rate.updated:%d.%m.%Y})" if rate.updated else ""
            flash(
                f"Валюта изменена на {new}. Суммы пересчитаны по курсу "
                f"1 {old} = {rate.value_text} {new}{when}. "
                f"операций — {transactions}, бюджетов — {budgets}, "
                f"других финансовых записей — {other_records}.",
                "success",
            )
            return redirect(url_for("settings.index"))
    return _render(currency_form=form)


def _wants_json() -> bool:
    """Автосохранение темы: страница шлёт форму через fetch и ждёт короткий JSON-ответ."""
    return request.headers.get("X-Requested-With") == "fetch"


@bp.route("/theme", methods=["POST"])
@login_required
def change_theme():
    """Сохраняет выбранную тему и свои цвета (или сбрасывает цвета выбранной темы).

    Обычная отправка формы — с сообщением и перенаправлением; автосохранение (fetch) — JSON.
    """
    form = ThemeForm()
    if form.validate_on_submit():
        theme = form.theme.data
        overrides = parse_overrides(current_user.theme_colors)
        if form.reset.data:
            overrides.pop(theme, None)
            message = f"Цвета темы «{THEMES[theme]['label']}» сброшены к стандартным."
        else:
            chosen = {name: normalize_hex(getattr(form, f"color_{name}").data) for name, _ in COLOR_FIELDS}
            changes = diff_from_defaults(theme, {k: v for k, v in chosen.items() if v})
            if changes:
                overrides[theme] = changes
            else:
                overrides.pop(theme, None)
            message = f"Оформление сохранено: тема «{THEMES[theme]['label']}»."
        current_user.theme = theme
        current_user.theme_colors = dump_overrides(overrides)
        if commit_session():
            colors = resolve_colors(theme, overrides)
            warnings = [w + " Вы можете изменить цвет или сбросить тему." for w in contrast_warnings(colors)]
            if _wants_json():
                return jsonify(ok=True, colors=colors, warnings=warnings)
            flash(message, "success")
            for warning in warnings:
                flash(warning, "warning")
            return redirect(url_for("settings.index"))
        if _wants_json():
            return jsonify(ok=False, error="Не удалось сохранить оформление."), 500
    elif _wants_json():
        return jsonify(ok=False, error="Не удалось сохранить оформление.", errors=form.errors), 400
    return _render(theme_form=form)


def _render_card(form=None):
    settings = card_lib.parse_settings(current_user.card_settings)
    if form is None:
        form = CardForm(formdata=None, data=settings)
    return render_template(
        "settings/card.html",
        form=form,
        card=card_lib.build_view(current_user.card_settings, current_user.username, current_user.id),
        balance_cents=get_totals(current_user.id).balance,
        card_payload=card_lib.preview_payload(current_user.username, current_user.id),
        presets=card_lib.PRESETS,
        patterns=card_lib.PATTERNS,
        card_types=card_lib.CARD_TYPES,
    )


@bp.route("/card", methods=["GET", "POST"])
@login_required
def card():
    """Редактор банковской карты: стиль, цвета, узор, подписи; показывает живой предпросмотр."""
    if request.method == "GET":
        return _render_card()
    form = CardForm()
    if form.validate_on_submit():
        current_user.card_settings = card_lib.dump_settings(form.to_settings())
        if commit_session():
            flash("Карта сохранена.", "success")
            return redirect(url_for("dashboard.index"))
    return _render_card(form)


@bp.route("/card/reset", methods=["POST"])
@login_required
def card_reset():
    """Возвращает карте стандартное оформление (форма содержит только CSRF-токен)."""
    form = FlaskForm()
    if form.validate_on_submit():
        current_user.card_settings = None
        if commit_session():
            flash("Оформление карты сброшено к стандартному.", "success")
            return redirect(url_for("dashboard.index"))
    return redirect(url_for("settings.card"))


@bp.route("/theme.css")
def theme_css():
    """Таблица стилей с цветами темы текущего пользователя.

    CSP запрещает inline-стили, поэтому цвета отдаются отдельным файлом. Браузер каждый раз
    проверяет актуальность по ETag, но тело заново не скачивает, если тема не менялась.
    """
    if current_user.is_authenticated:
        _, colors = user_theme(current_user.theme, current_user.theme_colors)
    else:
        colors = default_colors(DEFAULT_THEME)
    # Цвета готовых стилей карты нужны всем; «свой» стиль берётся из настроек пользователя.
    card_settings = card_lib.parse_settings(current_user.card_settings if current_user.is_authenticated else None)
    response = Response(build_css(colors) + card_lib.build_css(card_settings), mimetype="text/css")
    response.cache_control.private = True
    response.cache_control.no_cache = True
    response.add_etag()
    return response.make_conditional(request)
