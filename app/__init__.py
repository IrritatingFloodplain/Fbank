"""FinanceTracker — веб-приложение для учёта личных финансов (фабрика приложения)."""
import datetime as dt
from pathlib import Path

from flask import Flask, jsonify, request
from flask_login import current_user
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix

from config import BASE_DIR, Config

from .db_init import init_db, register_cli
from .errors import register_error_handlers
from .extensions import csrf, db, login_manager
from .models import KIND_LABELS, SupportTicket
from .money import DEFAULT_CURRENCY, currency_symbol, format_amount, format_money
from .routes import register_blueprints
from .support import is_staff as is_support_staff
from .themes import DEFAULT_THEME, default_colors, theme_mode, user_theme
from .utils import load_or_create_secret_key

# Bootstrap, иконки и Chart.js загружаются с CDN jsDelivr.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' https://cdn.jsdelivr.net",
        "style-src 'self' https://cdn.jsdelivr.net",
        "font-src 'self' https://cdn.jsdelivr.net data:",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_path=str(BASE_DIR / "instance"))
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = load_or_create_secret_key(Path(app.instance_path))

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    if app.config.get("TRUST_PROXY"):
        # Render завершает TLS на своём прокси и передаёт исходную схему в заголовке.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    _register_healthcheck(app)
    _register_template_helpers(app)
    _register_security_headers(app)
    register_error_handlers(app)
    register_blueprints(app)
    register_cli(app)

    with app.app_context():
        init_db()
    return app


def _register_healthcheck(app: Flask) -> None:
    """Проверка живости для Render и внешнего мониторинга (без авторизации)."""

    @app.get("/healthz")
    def healthz():
        try:
            db.session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify(status="error"), 503
        return jsonify(status="ok")


def _user_currency() -> str:
    """Валюта текущего пользователя (для гостей — по умолчанию)."""
    if current_user.is_authenticated:
        return current_user.currency or DEFAULT_CURRENCY
    return DEFAULT_CURRENCY


def _user_theme() -> tuple[str, dict]:
    """(тема, итоговые цвета) текущего пользователя; для гостей — стандартная белая."""
    if current_user.is_authenticated:
        return user_theme(current_user.theme, current_user.theme_colors)
    return DEFAULT_THEME, default_colors(DEFAULT_THEME)


def _money_filter(cents) -> str:
    return format_money(cents, _user_currency())


def _support_badge() -> int:
    """Счётчик для меню: помощнику — обращения без ответа, автору — новые ответы."""
    if not current_user.is_authenticated:
        return 0
    try:
        if current_user.is_admin or current_user.is_helper:
            stmt = select(func.count(SupportTicket.id)).where(
                SupportTicket.status == "open"
            )
        else:
            stmt = select(func.count(SupportTicket.id)).where(
                SupportTicket.user_id == current_user.id,
                SupportTicket.status == "answered",
                SupportTicket.seen_by_user.is_(False),
            )
        return int(db.session.scalar(stmt) or 0)
    except SQLAlchemyError:
        return 0


def _register_template_helpers(app: Flask) -> None:
    app.add_template_filter(_money_filter, "money")
    app.add_template_filter(format_amount, "amount")
    app.add_template_filter(lambda value: value.strftime("%d.%m.%Y") if value else "", "date_ru")

    @app.context_processor
    def inject_globals():
        code = _user_currency()
        theme_key, theme_colors = _user_theme()
        return {
            "theme_key": theme_key,
            "theme_mode": theme_mode(theme_colors),
            "KIND_LABELS": KIND_LABELS,
            "current_year": dt.date.today().year,
            "currency_code": code,
            "currency_sign": currency_symbol(code),
            "support_badge": _support_badge(),
            "support_staff": is_support_staff(current_user),
        }


def _register_security_headers(app: Flask) -> None:
    @app.after_request
    def set_headers(response):
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.endpoint != "static":
            # Страницы с личными данными не должны кэшироваться браузером.
            response.headers.setdefault("Cache-Control", "no-store")
        return response
