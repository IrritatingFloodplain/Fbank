"""Конфигурация приложения FinanceTracker.

Все чувствительные значения берутся из переменных окружения (файл .env).
В исходном коде секретных ключей нет.
"""
import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Загружаем переменные из .env (если файл существует).
load_dotenv(BASE_DIR / ".env")


def _env_flag(name: str, default: bool = False) -> bool:
    """Читает булево значение из переменной окружения (1/true/yes/on)."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def normalize_database_url(url: str) -> str:
    """Приводит URL базы к формату SQLAlchemy.

    Render (и Heroku) выдают `postgres://...` без указания драйвера, а SQLAlchemy
    требует явный: для psycopg 3 это `postgresql+psycopg://`. SQLite и уже
    готовые URL возвращаются без изменений.
    """
    url = (url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _database_uri() -> str:
    """DATABASE_URL из окружения или локальный файл SQLite по умолчанию."""
    configured = os.environ.get("DATABASE_URL")
    if configured and configured.strip():
        return normalize_database_url(configured)
    return "sqlite:///" + (BASE_DIR / "instance" / "finance.db").as_posix()


_DATABASE_URI = _database_uri()


class Config:
    # Если SECRET_KEY не задан в окружении, приложение один раз сгенерирует
    # случайный ключ и сохранит его в instance/secret_key.txt (см. app/utils.py).
    SECRET_KEY = os.environ.get("SECRET_KEY") or None

    SQLALCHEMY_DATABASE_URI = _DATABASE_URI
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Для облачной PostgreSQL соединение может «уснуть» — проверяем его перед
    # использованием и пересоздаём раз в несколько минут.
    SQLALCHEMY_ENGINE_OPTIONS = (
        {"pool_pre_ping": True, "pool_recycle": 280}
        if not _DATABASE_URI.startswith("sqlite")
        else {}
    )

    # Сессии и cookie.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_flag("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = _env_flag("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)

    # За обратным прокси (Render) приложение должно доверять X-Forwarded-*.
    TRUST_PROXY = _env_flag("TRUST_PROXY", False)
    PREFERRED_URL_SCHEME = os.environ.get(
        "PREFERRED_URL_SCHEME",
        "https" if SESSION_COOKIE_SECURE else "http",
    )

    # CSRF-токен живёт 8 часов, чтобы долго открытая форма не ломалась.
    WTF_CSRF_TIME_LIMIT = 60 * 60 * 8

    # Метод хеширования паролей (werkzeug.security.generate_password_hash).
    PASSWORD_HASH_METHOD = "scrypt"

    # Пагинация списка операций.
    TRANSACTIONS_PER_PAGE = 15

    # Ограничение размера запроса (защита от слишком больших тел запросов).
    MAX_CONTENT_LENGTH = 1024 * 1024
