"""Скорость загрузки: всё своё, без CDN, с кэшем и сжатием."""
import re


def test_pages_do_not_depend_on_cdn(user_client, client):
    for page in (client.get("/login"), client.get("/register"), user_client.get("/"), user_client.get("/analytics/")):
        html = page.get_data(as_text=True)
        assert "cdn.jsdelivr.net" not in html
        assert "cdn.jsdelivr.net" not in page.headers["Content-Security-Policy"]


def test_scripts_are_deferred(user_client):
    html = user_client.get("/").get_data(as_text=True)
    scripts = re.findall(r"<script[^>]*src=[^>]*>", html)
    assert scripts and all("defer" in tag for tag in scripts)


def test_static_assets_are_versioned_and_cached(client):
    html = client.get("/login").get_data(as_text=True)
    href = re.search(r'href="(/static/css/style\.css\?v=\d+)"', html).group(1)
    r = client.get(href)
    assert r.status_code == 200
    assert "max-age=31536000" in r.headers["Cache-Control"]


def test_vendor_files_are_served(client):
    for path in ("vendor/base.min.css", "vendor/bootstrap.bundle.min.js", "vendor/chart.umd.min.js",
                 "vendor/fonts/manrope-cyrillic-wght-normal.woff2", "vendor/fonts/bootstrap-icons.woff2"):
        assert client.get("/static/" + path).status_code == 200, path


def test_html_and_static_are_gzipped(client):
    r = client.get("/login", headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("Content-Encoding") == "gzip"
    css = client.get("/static/vendor/base.min.css", headers={"Accept-Encoding": "gzip"})
    assert css.headers.get("Content-Encoding") == "gzip"
    assert int(css.headers["Content-Length"]) < 60_000
    plain = client.get("/login")
    assert "Content-Encoding" not in plain.headers


def test_theme_style_uses_csp_nonce(user_client):
    r = user_client.get("/")
    html = r.get_data(as_text=True)
    nonce = re.search(r"<style nonce=\"([^\"]+)\">", html).group(1)
    assert f"'nonce-{nonce}'" in r.headers["Content-Security-Policy"]
