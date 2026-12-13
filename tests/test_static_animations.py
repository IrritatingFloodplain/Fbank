"""Анимации: правила на месте и учитывают «уменьшить движение»."""


def test_css_has_animation_rules(client):
    css = client.get("/static/css/style.css").get_data(as_text=True)
    for needle in ("@keyframes ft-rise", "html.theme-animating", "prefers-reduced-motion"):
        assert needle in css, needle


def test_js_has_transition_logic(client):
    js = client.get("/static/js/main.js").get_data(as_text=True)
    for needle in ("theme-animating", "startViewTransition", "prefers-reduced-motion", "ft-navigation-scroll", "ft-navigation-target", "window.scrollTo"):
        assert needle in js, needle


def test_navigation_is_not_delayed(client):
    """Переход по ссылке начинается сразу: никаких setTimeout перед location.assign."""
    js = client.get("/static/js/main.js").get_data(as_text=True)
    assert "is-leaving" not in js and "location.assign" not in js
