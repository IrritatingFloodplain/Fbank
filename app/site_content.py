"""Содержимое, которое правит администратор: тексты экранов входа и лозунги.

Значения хранятся в таблице site_settings (ключ — значение), поэтому новые тексты
можно добавлять без миграций: неизвестные ключи просто игнорируются.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from .extensions import db
from .models import SiteSetting, Slogan

# Тексты по умолчанию. Ключи совпадают с полями формы SiteContentForm.
TEXT_DEFAULTS: dict[str, str] = {
    "login_title": "Деньги под контролем",
    "login_accent": "под",
    "register_title": "Начните вести учёт сегодня",
    "register_accent": "сегодня",
    "point_1": "Доходы, расходы и бюджеты в одном месте",
    "point_2": "Импорт выписок банка из CSV",
    "point_3": "Своя карта, тема и цвета",
}

# Лозунги, которые создаются при первом запуске (дальше их можно менять в админке).
DEFAULT_SLOGANS: tuple[tuple[str, str], ...] = (
    ("Порядок в деньгах начинается с одного взгляда на них.", "Правило дома"),
    ("Считайте не траты, а решения, которые за ними стоят.", ""),
    ("Спокойствие — тоже доход. Просто его не видно в отчёте.", ""),
    ("Тот, кто знает свой месяц, не боится своего года.", ""),
    ("Дисциплина в мелочах освобождает в главном.", ""),
)


def get_texts() -> dict[str, str]:
    """Тексты лендинга: значения по умолчанию, поверх — сохранённые в базе."""
    values = dict(TEXT_DEFAULTS)
    for setting in db.session.scalars(select(SiteSetting)):
        if setting.key in values:
            values[setting.key] = setting.value
    return values


def save_texts(values: dict[str, str]) -> None:
    """Сохраняет только известные ключи. Commit делает вызывающий код."""
    existing = {item.key: item for item in db.session.scalars(select(SiteSetting))}
    for key in TEXT_DEFAULTS:
        value = (values.get(key) or "").strip()
        setting = existing.get(key)
        if setting is None:
            db.session.add(SiteSetting(key=key, value=value))
        else:
            setting.value = value


def active_slogans() -> list[Slogan]:
    return list(
        db.session.scalars(select(Slogan).where(Slogan.is_active.is_(True)).order_by(Slogan.id))
    )


def slogan_of_the_day(day: dt.date | None = None) -> Slogan | None:
    """Один и тот же лозунг в течение дня, затем следующий по кругу."""
    slogans = active_slogans()
    if not slogans:
        return None
    day = day or dt.date.today()
    return slogans[day.toordinal() % len(slogans)]


def seed_defaults() -> None:
    """Создаёт стартовые лозунги, если их ещё нет. Commit делает вызывающий код."""
    has_slogans = db.session.scalar(select(func.count(Slogan.id))) or 0
    if not has_slogans:
        for text, author in DEFAULT_SLOGANS:
            db.session.add(Slogan(text=text, author=author, is_active=True))
