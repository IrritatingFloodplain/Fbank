"""Анимации: правила на месте и учитывают «уменьшить движение»."""


def test_css_has_animation_rules(client):
    css = client.get("/static/css/style.css").get_data(as_text=True)
    for needle in ("@keyframes ft-rise", "body.is-leaving .content", "html.theme-animating", "prefers-reduced-motion"):
        assert needle in css, needle


def test_js_has_transition_logic(client):
    js = client.get("/static/js/main.js").get_data(as_text=True)
    for needle in ("is-leaving", "theme-animating", "startViewTransition", "prefers-reduced-motion", "ft-navigation-scroll", "ft-navigation-target", "window.scrollTo"):
        assert needle in js, needle
