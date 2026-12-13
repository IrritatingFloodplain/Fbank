"""Fbank — веб-приложение для учёта личных финансов (фабрика приложения)."""
import datetime as dt
import gzip
import secrets
from pathlib import Path

from flask import Flask, g, jsonify, request, url_for
from flask_login import current_user
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix

from config import BASE_DIR, Config

from .db_init import init_db, register_cli
from .errors import register_error_handlers
from . import card as card_lib
from .extensions import csrf, db, login_manager
from .models import KIND_LABELS, SupportTicket
from .money import DEFAULT_CURRENCY, currency_symbol, format_amount, format_money
from .routes import register_blueprints
from .support import is_staff as is_support_staff
from .themes import DEFAULT_THEME, build_css, default_colors, theme_mode, user_theme
from .utils import load_or_create_secret_key

# Bootstrap, иконки, шрифт и Chart.js раздаются самим приложением (app/static/vendor): без
# обращений к сторонним серверам страница открывается быстрее и не зависит от CDN.
# Стили темы пользователя вставляются в страницу inline-блоком с одноразовым nonce.
CSP_TEMPLATE = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'nonce-{nonce}'",
        "font-src 'self'",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
STATIC_MAX_AGE = 31_536_000  # файлы статики подписаны версией в адресе (?v=…), кэшируем на год
GZIP_TYPES = ("text/html", "text/css", "application/javascript", "text/javascript", "application/json", "image/svg+xml")
_gzip_cache: dict[tuple, bytes] = {}


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_path=str(BASE_DIR / "instance"))
    app.config.from_object(Config)
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = STATIC_MAX_AGE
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
    _register_compression(app)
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


def _csp_nonce() -> str:
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


_ASSET_VERSIONS: dict[str, int] = {}


def _asset_url(filename: str) -> str:
    """Адрес файла статики с версией (время изменения): браузер кэширует его надолго."""
    from flask import current_app

    version = _ASSET_VERSIONS.get(filename)
    if version is None:
        try:
            version = int((Path(current_app.static_folder) / filename).stat().st_mtime)
        except OSError:
            version = 0
        if not current_app.debug:
            _ASSET_VERSIONS[filename] = version
    return url_for("static", filename=filename, v=version)


def _register_template_helpers(app: Flask) -> None:
    app.add_template_filter(_money_filter, "money")
    app.add_template_filter(format_amount, "amount")
    app.add_template_filter(lambda value: value.strftime("%d.%m.%Y") if value else "", "date_ru")

    @app.context_processor
    def inject_globals():
        code = _user_currency()
        theme_key, theme_colors = _user_theme()
        inline_css = ""
        if current_user.is_authenticated:
            # Цвета темы и карты вставляются прямо в HTML: это на один запрос меньше на каждой странице.
            card_settings = card_lib.parse_settings(current_user.card_settings)
            inline_css = build_css(theme_colors) + card_lib.build_css(card_settings)
        return {
            "theme_key": theme_key,
            "theme_mode": theme_mode(theme_colors),
            "theme_bg": theme_colors["bg"],
            "theme_inline_css": inline_css,
            "csp_nonce": _csp_nonce(),
            "asset": _asset_url,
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
        response.headers.setdefault("Content-Security-Policy", CSP_TEMPLATE.format(nonce=_csp_nonce()))
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.endpoint != "static":
            # Страницы с личными данными не должны кэшироваться браузером.
            response.headers.setdefault("Cache-Control", "no-store")
        return response


def _register_compression(app: Flask) -> None:
    """gzip для HTML, CSS, JS и JSON: страницы и файлы статики приходят в несколько раз меньше."""

    @app.after_request
    def compress(response):
        if (
            response.status_code != 200
            or "Content-Encoding" in response.headers
            or "gzip" not in request.headers.get("Accept-Encoding", "")
            or "Range" in request.headers
            or (response.mimetype or "") not in GZIP_TYPES
        ):
            return response
        is_static = request.endpoint == "static"
        if response.direct_passthrough:
            if not is_static:
                return response
            response.direct_passthrough = False
        data = response.get_data()
        if len(data) < 600:
            return response
        key = (request.path, response.headers.get("ETag")) if is_static else None
        packed = _gzip_cache.get(key) if key else None
        if packed is None:
            packed = gzip.compress(data, compresslevel=6 if is_static else 4, mtime=0)
            if key:
                _gzip_cache[key] = packed
        response.set_data(packed)
        response.headers["Content-Encoding"] = "gzip"
        response.headers["Content-Length"] = str(len(packed))
        response.headers.add("Vary", "Accept-Encoding")
        return response
