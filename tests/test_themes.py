"""Темы оформления: расчёт цветов, хранение изменений, защита CSS (чистая логика)."""
import json

from app.themes import (
    COLOR_KEYS,
    DEFAULT_THEME,
    THEMES,
    build_css,
    contrast_ratio,
    contrast_warnings,
    default_colors,
    diff_from_defaults,
    dump_overrides,
    is_dark,
    luminance,
    normalize_hex,
    on_color,
    parse_overrides,
    resolve_colors,
    theme_mode,
    user_theme,
    valid_theme,
)


def test_normalize_hex():
    assert normalize_hex("#ABCDEF") == "#abcdef"
    assert normalize_hex("  #1D2433 ") == "#1d2433"
    assert normalize_hex("#abc") == "#aabbcc"
    for bad in ("", None, 5, "red", "#12345", "#1234567", "#gggggg", "1d2433", "#fff;}body{x:y", "url(x)"):
        assert normalize_hex(bad) is None, bad


def test_luminance_and_contrast():
    assert luminance("#ffffff") == 1.0 and luminance("#000000") == 0.0
    assert round(contrast_ratio("#000000", "#ffffff"), 1) == 21.0
    assert contrast_ratio("#777777", "#777777") == 1.0
    assert is_dark("#000000") and is_dark("#121212") and not is_dark("#ffffff") and not is_dark("#f4f6fb")


def test_on_color_picks_readable_text():
    assert on_color("#2563eb") == "#ffffff"
    assert on_color("#ffff00") == "#111111"
    assert on_color("#000000") == "#ffffff"


def test_both_themes_are_complete_and_readable():
    assert DEFAULT_THEME == "white" and set(THEMES) == {"white", "black"}
    for key, theme in THEMES.items():
        assert set(theme["colors"]) == set(COLOR_KEYS), key
        assert all(normalize_hex(v) == v for v in theme["colors"].values()), key
        assert contrast_warnings(theme["colors"]) == [], key  # стандартные темы без замечаний
    assert theme_mode(THEMES["white"]["colors"]) == "light"
    assert theme_mode(THEMES["black"]["colors"]) == "dark"


def test_parse_overrides_drops_garbage():
    assert parse_overrides(None) == {} and parse_overrides("") == {} and parse_overrides("not json") == {}
    assert parse_overrides("[1, 2]") == {} and parse_overrides('"x"') == {}
    raw = json.dumps({
        "white": {"primary": "#FF0000", "nope": "#000000", "text": "red;}body{display:none", "bg": 5},
        "pink": {"primary": "#ff00ff"},
        "black": "oops",
    })
    assert parse_overrides(raw) == {"white": {"primary": "#ff0000"}}


def test_dump_and_resolve_roundtrip():
    overrides = {"white": {"primary": "#FF0000"}, "black": {}, "unknown": {"bg": "#000000"}}
    dumped = dump_overrides(overrides)
    assert json.loads(dumped) == {"white": {"primary": "#ff0000"}}
    assert dump_overrides({}) is None and dump_overrides({"white": {"bad": "#fff"}}) is None

    parsed = parse_overrides(dumped)
    colors = resolve_colors("white", parsed)
    assert colors["primary"] == "#ff0000" and colors["bg"] == default_colors("white")["bg"]
    assert resolve_colors("black", parsed) == default_colors("black")  # изменения не «протекают» в другую тему


def test_diff_keeps_only_changes():
    colors = default_colors("black")
    colors["primary"] = "#00FF00"
    colors["text"] = "garbage"
    assert diff_from_defaults("black", colors) == {"primary": "#00ff00"}
    assert diff_from_defaults("black", default_colors("black")) == {}


def test_user_theme_falls_back_to_default():
    key, colors = user_theme("neon", '{"white": {"primary": "#123456"}}')
    assert key == "white" and colors["primary"] == "#123456"
    key, colors = user_theme("black", None)
    assert key == "black" and colors == default_colors("black")
    assert valid_theme(None) == "white" and valid_theme("black") == "black"


def test_build_css_is_safe_and_complete():
    css = build_css(default_colors("black"))
    for key in COLOR_KEYS:
        assert f"--ft-{key}:" in css
    assert "--ft-primary-rgb: 224, 201, 138;" in css and "--ft-on-primary:" in css
    assert css.startswith(":root, :root[data-bs-theme] {") and css.rstrip().endswith("}")
    assert "rgba(0, 0, 0, 0.62)" in css  # тёмная тема — густая тень

    hostile = default_colors("white")
    hostile["primary"] = "red;} body{display:none} :root{"
    hostile["bg"] = "</style><script>alert(1)</script>"
    css = build_css(hostile)
    assert "display:none" not in css and "<" not in css and css.count("{") == 1 and css.count("}") == 1
    assert f"--ft-primary: {default_colors('white')['primary']};" in css  # вместо мусора — стандартный цвет


def test_contrast_warnings():
    bad = default_colors("white")
    bad["text"] = "#f4f6fb"
    messages = contrast_warnings(bad)
    assert any("фоне страницы" in m for m in messages) and any("карточках" in m for m in messages)
    ugly = default_colors("black")
    ugly["muted"] = ugly["surface"]
    assert any("Второстепенный" in m for m in contrast_warnings(ugly))
