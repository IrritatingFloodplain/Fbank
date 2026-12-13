"""Темы оформления: «Светлая» и «Ночная» плюс собственные цвета пользователя.

Модуль не зависит от Flask и базы данных. Пользователь выбирает тему и может изменить
любой из восьми цветов; изменения хранятся для каждой темы отдельно (в виде JSON в поле
users.theme_colors) и хранят только то, что отличается от стандартных значений.

Безопасность: в CSS попадают только цвета, прошедшие строгую проверку формата #RRGGBB,
поэтому внедрить в стили посторонний код через настройки нельзя.
"""
from __future__ import annotations

import json
import re

THEME_WHITE = "white"
THEME_BLACK = "black"
DEFAULT_THEME = THEME_WHITE

# Порядок и подписи цветов, доступных для настройки.
COLOR_FIELDS: tuple[tuple[str, str], ...] = (
    ("primary", "Акцент (кнопки, ссылки, меню)"),
    ("bg", "Фон страницы"),
    ("surface", "Карточки и боковое меню"),
    ("text", "Основной текст"),
    ("muted", "Второстепенный текст"),
    ("border", "Границы"),
    ("income", "Доходы"),
    ("expense", "Расходы"),
)
COLOR_KEYS = tuple(key for key, _ in COLOR_FIELDS)

THEMES: dict[str, dict] = {
    THEME_WHITE: {
        "label": "Светлая",
        "colors": {
            "primary": "#dcc37e",
            "bg": "#f6f5f2",
            "surface": "#ffffff",
            "text": "#1c1b18",
            "muted": "#75726a",
            "border": "#e5e2db",
            "income": "#3f8f6f",
            "expense": "#c75b5f",
        },
    },
    THEME_BLACK: {
        "label": "Ночная",
        "colors": {
            "primary": "#e0c98a",
            "bg": "#141311",
            "surface": "#1d1c18",
            "text": "#f3f0e8",
            "muted": "#a8a397",
            "border": "#302d26",
            "income": "#63bf96",
            "expense": "#e0898c",
        },
    },
}

# Граница, при которой белый и чёрный текст одинаково контрастны: фон темнее — тема «тёмная».
DARK_LUMINANCE_LIMIT = 0.179

_HEX_RE = re.compile(r"^#[0-9a-f]{6}$")
_SHORT_HEX_RE = re.compile(r"^#[0-9a-f]{3}$")


# --------------------------------------------------------------------------
# Цвет
# --------------------------------------------------------------------------
def normalize_hex(value) -> str | None:
    """'#ABC' -> '#aabbcc'; всё, что не является цветом #RGB/#RRGGBB, -> None."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if _SHORT_HEX_RE.match(text):
        text = "#" + "".join(ch * 2 for ch in text[1:])
    return text if _HEX_RE.match(text) else None


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def luminance(value: str) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in hex_to_rgb(value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(first: str, second: str) -> float:
    a, b = luminance(first), luminance(second)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def is_dark(background: str) -> bool:
    return luminance(background) < DARK_LUMINANCE_LIMIT


def on_color(background: str) -> str:
    """Цвет текста поверх заданного фона: белый или почти чёрный — что контрастнее."""
    return "#ffffff" if contrast_ratio(background, "#ffffff") >= contrast_ratio(background, "#111111") else "#111111"


# --------------------------------------------------------------------------
# Настройки пользователя
# --------------------------------------------------------------------------
def valid_theme(key) -> str:
    return key if key in THEMES else DEFAULT_THEME


def default_colors(theme: str) -> dict[str, str]:
    return dict(THEMES[valid_theme(theme)]["colors"])


def parse_overrides(raw) -> dict[str, dict[str, str]]:
    """Разбирает JSON из базы; всё лишнее и некорректное молча отбрасывается."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, dict[str, str]] = {}
    for theme, colors in data.items():
        if theme not in THEMES or not isinstance(colors, dict):
            continue
        clean = {}
        for key, value in colors.items():
            normalized = normalize_hex(value)
            if key in COLOR_KEYS and normalized:
                clean[key] = normalized
        if clean:
            result[theme] = clean
    return result


def dump_overrides(overrides: dict[str, dict[str, str]]) -> str | None:
    """JSON для сохранения в базе (None, если менять нечего)."""
    cleaned = parse_overrides(json.dumps(overrides))
    return json.dumps(cleaned, ensure_ascii=True, sort_keys=True, separators=(",", ":")) if cleaned else None


def resolve_colors(theme: str, overrides: dict[str, dict[str, str]] | None = None) -> dict[str, str]:
    """Итоговые цвета темы: стандартные + изменения пользователя."""
    theme = valid_theme(theme)
    colors = default_colors(theme)
    colors.update((overrides or {}).get(theme, {}))
    return colors


def diff_from_defaults(theme: str, colors: dict[str, str]) -> dict[str, str]:
    """Оставляет только цвета, которые отличаются от стандартных для темы."""
    defaults = default_colors(theme)
    result = {}
    for key in COLOR_KEYS:
        normalized = normalize_hex(colors.get(key))
        if normalized and normalized != defaults[key]:
            result[key] = normalized
    return result


def user_theme(theme_key, raw_overrides) -> tuple[str, dict[str, str]]:
    """(ключ темы, итоговые цвета) по данным пользователя."""
    key = valid_theme(theme_key)
    return key, resolve_colors(key, parse_overrides(raw_overrides))


def theme_mode(colors: dict[str, str]) -> str:
    """Режим компонентов Bootstrap (data-bs-theme): dark или light — по яркости фона."""
    return "dark" if is_dark(colors["bg"]) else "light"


def _chroma(value: str) -> int:
    """Разброс между самым ярким и самым тёмным каналом: 0 у серого, велик у насыщенного."""
    r, g, b = hex_to_rgb(value)
    return max(r, g, b) - min(r, g, b)


def contrast_warnings(colors: dict[str, str]) -> list[str]:
    """Подсказки о плохо читаемых сочетаниях (не запрещают сохранение)."""
    warnings = []
    if contrast_ratio(colors["text"], colors["bg"]) < 4.5:
        warnings.append("Основной текст плохо читается на фоне страницы.")
    if contrast_ratio(colors["text"], colors["surface"]) < 4.5:
        warnings.append("Основной текст плохо читается на карточках.")
    if contrast_ratio(colors["muted"], colors["surface"]) < 3:
        warnings.append("Второстепенный текст почти сливается с карточками.")
    # Насыщенный акцент (например, фирменный жёлтый) виден даже при близкой яркости с карточкой.
    # Предупреждаем только о блёклых, почти серых оттенках, которые действительно теряются.
    if contrast_ratio(colors["primary"], colors["surface"]) < 3 and _chroma(colors["primary"]) < 60:
        warnings.append("Акцентный цвет плохо виден на карточках.")
    if contrast_ratio(colors["income"], colors["surface"]) < 3 or contrast_ratio(colors["expense"], colors["surface"]) < 3:
        warnings.append("Цвета доходов и расходов плохо видны на карточках.")
    return warnings


def build_css(colors: dict[str, str]) -> str:
    """CSS-переменные темы. Подключается после style.css и переопределяет его значения."""
    safe = {key: normalize_hex(colors.get(key)) or default_colors(DEFAULT_THEME)[key] for key in COLOR_KEYS}
    r, g, b = hex_to_rgb(safe["primary"])
    dark = is_dark(safe["bg"])
    lines = [f"  --ft-{key}: {safe[key]};" for key in COLOR_KEYS]
    lines += [
        f"  --ft-primary-rgb: {r}, {g}, {b};",
        f"  --ft-on-primary: {on_color(safe['primary'])};",
        f"  --ft-shadow-color: {'rgba(0, 0, 0, 0.62)' if dark else 'rgba(36, 30, 12, 0.12)'};",
    ]
    return ":root, :root[data-bs-theme] {\n" + "\n".join(lines) + "\n}\n"
