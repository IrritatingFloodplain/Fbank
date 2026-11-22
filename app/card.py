"""Настройка внешнего вида банковской карты на главной странице.

Модуль не зависит от Flask и базы данных (как и themes.py). Пользователь выбирает готовый
стиль или собирает свой из двух цветов, узор, подписи на карте и то, что на ней показывать.
Настройки хранятся в поле users.card_settings в виде JSON; сохраняется только то, что
отличается от стандартных значений.

Безопасность: цвета проходят строгую проверку #RRGGBB, а все подписи — очистку от управляющих
символов и ограничение длины. В CSS попадают только проверенные цвета и фиксированные ключи
стилей, поэтому внедрить посторонний код через настройки карты нельзя.
"""
from __future__ import annotations

import json
import re

from .themes import contrast_ratio, hex_to_rgb, normalize_hex

STYLE_CLASSIC = "classic"
STYLE_CUSTOM = "custom"

# Готовые стили: ключ -> (название, цвет 1, цвет 2). У «classic» цвета берутся из темы пользователя.
# Палитра мягкая и нейтральная: песочное золото, приглушённые природные оттенки и графит.
PRESETS: dict[str, tuple[str, str | None, str | None]] = {
    STYLE_CLASSIC: ("Цвет темы", None, None),
    "aurora": ("Песок", "#efe0b8", "#d8c07a"),
    "sunset": ("Терракота", "#e6b8a6", "#c98274"),
    "ocean": ("Шалфей", "#bcd8d0", "#7fa79d"),
    "forest": ("Мята", "#cfe3cf", "#84a98c"),
    "gold": ("Золото", "#ecd9a8", "#b99a55"),
    "graphite": ("Графит", "#4a463f", "#12100c"),
    STYLE_CUSTOM: ("Свой", None, None),
}
STYLE_CHOICES = [(key, value[0]) for key, value in PRESETS.items()]

# Разновидности карт. Тип задаёт подпись на карте и её фактуру; цвета по-прежнему
# выбираются стилем, поэтому типы не конфликтуют с оформлением темы.
TYPE_DEBIT = "debit"
TYPE_CREDIT = "credit"
TYPE_SAVINGS = "savings"
TYPE_INVESTMENT = "investment"
TYPE_PREMIUM = "premium"
TYPE_VIRTUAL = "virtual"

CARD_TYPES: dict[str, dict[str, str]] = {
    TYPE_DEBIT: {
        "label": "Дебетовая",
        "tag": "DEBIT",
        "note": "Повседневные расчёты",
        "icon": "bi-credit-card-2-front",
    },
    TYPE_CREDIT: {
        "label": "Кредитная",
        "tag": "CREDIT",
        "note": "Кредитная линия",
        "icon": "bi-credit-card",
    },
    TYPE_SAVINGS: {
        "label": "Сберегательная",
        "tag": "SAVINGS",
        "note": "Накопления и резерв",
        "icon": "bi-safe2",
    },
    TYPE_INVESTMENT: {
        "label": "Инвестиционная",
        "tag": "INVEST",
        "note": "Капитал и активы",
        "icon": "bi-graph-up-arrow",
    },
    TYPE_PREMIUM: {
        "label": "Премиальная",
        "tag": "PRIVATE",
        "note": "Привилегированное обслуживание",
        "icon": "bi-gem",
    },
    TYPE_VIRTUAL: {
        "label": "Виртуальная",
        "tag": "VIRTUAL",
        "note": "Оплата в интернете",
        "icon": "bi-phone",
    },
}
CARD_TYPE_CHOICES = [(key, value["label"]) for key, value in CARD_TYPES.items()]

PATTERNS = {"none": "Без узора", "waves": "Волны", "dots": "Точки", "grid": "Сетка"}
PATTERN_CHOICES = list(PATTERNS.items())

NUMBER_AUTO = "auto"
NUMBER_CUSTOM = "custom"
NUMBER_HIDDEN = "hidden"
NUMBER_MODES = {
    NUMBER_AUTO: "Номер по умолчанию",
    NUMBER_CUSTOM: "Свои четыре цифры",
    NUMBER_HIDDEN: "Не показывать номер",
}
NUMBER_CHOICES = list(NUMBER_MODES.items())

# Максимальная длина подписей на карте.
BRAND_MAX = 16
CAPTION_MAX = 24
HOLDER_MAX = 22

DEFAULTS: dict = {
    "card_type": TYPE_DEBIT,
    "style": STYLE_CLASSIC,
    "color1": "#dcc37e",
    "color2": "#a89a6e",
    "pattern": "none",
    "brand": "FinanceTracker",
    "caption": "Текущий баланс",
    "holder": "",  # пусто — имя пользователя
    "number_mode": NUMBER_AUTO,
    "number_digits": "",
    "show_chip": True,
    "hide_balance": False,
}
TEXT_LIMITS = {"brand": BRAND_MAX, "caption": CAPTION_MAX, "holder": HOLDER_MAX}

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")
_SPACES_RE = re.compile(r"\s+")
_DIGITS_RE = re.compile(r"^\d{4}$")
HIDDEN_BALANCE = "•••••"


def clean_text(value, limit: int) -> str:
    """Обычный текст без управляющих символов и двойных пробелов, не длиннее limit."""
    if not isinstance(value, str):
        return ""
    return _SPACES_RE.sub(" ", _CONTROL_RE.sub("", value)).strip()[:limit]


def _clean(data) -> dict:
    """Проверяет произвольный словарь настроек и возвращает полный набор значений."""
    source = data if isinstance(data, dict) else {}
    result = dict(DEFAULTS)
    if source.get("card_type") in CARD_TYPES:
        result["card_type"] = source["card_type"]
    if source.get("style") in PRESETS:
        result["style"] = source["style"]
    for key in ("color1", "color2"):
        color = normalize_hex(source.get(key))
        if color:
            result[key] = color
    if source.get("pattern") in PATTERNS:
        result["pattern"] = source["pattern"]
    for key, limit in TEXT_LIMITS.items():
        if key in source:
            text = clean_text(source[key], limit)
            if text or key == "holder":  # пустое имя владельца = имя пользователя
                result[key] = text
    if source.get("number_mode") in NUMBER_MODES:
        result["number_mode"] = source["number_mode"]
    digits = source.get("number_digits")
    if isinstance(digits, str) and _DIGITS_RE.match(digits.strip()):
        result["number_digits"] = digits.strip()
    for key in ("show_chip", "hide_balance"):
        if isinstance(source.get(key), bool):
            result[key] = source[key]
    if result["number_mode"] == NUMBER_CUSTOM and not result["number_digits"]:
        result["number_mode"] = NUMBER_AUTO
    return result


def parse_settings(raw) -> dict:
    """Настройки из JSON в базе; всё лишнее и некорректное молча отбрасывается."""
    if not raw:
        return dict(DEFAULTS)
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return dict(DEFAULTS)
    return _clean(data)


def dump_settings(settings: dict) -> str | None:
    """JSON для базы: только отличия от стандартных значений (None, если менять нечего)."""
    cleaned = _clean(settings)
    diff = {key: value for key, value in cleaned.items() if value != DEFAULTS[key]}
    return json.dumps(diff, ensure_ascii=True, sort_keys=True, separators=(",", ":")) if diff else None


# --------------------------------------------------------------------------
# Цвета и CSS
# --------------------------------------------------------------------------
def gradient_text_color(color1: str, color2: str) -> str:
    """Цвет текста поверх градиента: белый, пока он достаточно контрастен (от 3:1, как для
    крупного текста), иначе тёмный. Так карта остаётся «светлой по тексту» везде, где это читаемо."""
    r1, g1, b1 = hex_to_rgb(color1)
    r2, g2, b2 = hex_to_rgb(color2)
    middle = f"#{(r1 + r2) // 2:02x}{(g1 + g2) // 2:02x}{(b1 + b2) // 2:02x}"
    return "#ffffff" if contrast_ratio(middle, "#ffffff") >= 3 else "#111111"


def style_colors(settings: dict) -> tuple[str, str] | None:
    """Два цвета градиента или None, если карта следует цвету темы."""
    style = settings["style"]
    if style == STYLE_CLASSIC:
        return None
    if style == STYLE_CUSTOM:
        return settings["color1"], settings["color2"]
    _, color1, color2 = PRESETS[style]
    return color1, color2


def _rule(selector: str, color1: str, color2: str) -> str:
    return (
        f"{selector} {{ --card-c1: {color1}; --card-c2: {color2}; "
        f"--card-fg: {gradient_text_color(color1, color2)}; }}\n"
    )


def build_css(settings: dict) -> str:
    """Правила для theme.css: переменные цветов готовых стилей и «своего» стиля пользователя."""
    parts = []
    for key, (_, color1, color2) in PRESETS.items():
        if color1 and color2:
            parts.append(_rule(f'[data-card-style="{key}"]', color1, color2))
    safe = _clean(settings)
    parts.append(_rule(f'[data-card-style="{STYLE_CUSTOM}"]', safe["color1"], safe["color2"]))
    return "".join(parts)


# --------------------------------------------------------------------------
# Данные для шаблона
# --------------------------------------------------------------------------
def build_view(raw, username: str, user_id: int) -> dict:
    """Всё, что нужно шаблону для показа карты (подписи, номер, флаги)."""
    settings = parse_settings(raw)
    card_type = CARD_TYPES[settings["card_type"]]
    if settings["number_mode"] == NUMBER_CUSTOM:
        number = f"•••• {settings['number_digits']}"
    elif settings["number_mode"] == NUMBER_HIDDEN:
        number = ""
    else:
        number = f"•••• {user_id % 10000:04d}"
    return {
        **settings,
        "holder_text": (settings["holder"] or username).upper(),
        "number_text": number,
        "type_label": card_type["label"],
        "type_tag": card_type["tag"],
        "type_note": card_type["note"],
    }


def preview_payload(username: str, user_id: int) -> dict:
    """Данные для скрипта живого предпросмотра в редакторе карты."""
    return {
        "presets": {key: {"label": label, "c1": c1, "c2": c2} for key, (label, c1, c2) in PRESETS.items()},
        "types": {key: {"label": meta["label"], "tag": meta["tag"], "note": meta["note"]} for key, meta in CARD_TYPES.items()},
        "defaultHolder": username.upper(),
        "autoNumber": f"•••• {user_id % 10000:04d}",
        "hiddenBalance": HIDDEN_BALANCE,
        "limits": TEXT_LIMITS,
    }
