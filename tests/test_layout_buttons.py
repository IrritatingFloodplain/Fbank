"""Расположение и стиль кнопок: единые элементы на всех страницах."""
import datetime as dt

from .conftest import add_tx


def _html(client, url):
    return client.get(url).get_data(as_text=True)


def test_sidebar_has_primary_add_button_and_mobile_dock(user_client):
    html = _html(user_client, "/")
    assert 'class="btn btn-primary btn-lg sidebar-cta"' in html
    dock = html.split('class="dock d-lg-none"')[1].split("</nav>")[0]
    for path in ("/", "/transactions/", "/transactions/add", "/budgets/"):
        assert f'href="{path}"' in dock, path
    assert 'data-bs-target="#mobileMenu"' in dock
    assert "fab" not in html.replace("fabric", "")


def test_guest_pages_have_no_dock_or_sidebar(client):
    html = _html(client, "/login")
    assert "dock" not in html and "sidebar-cta" not in html


def test_dashboard_quick_actions_layout(user_client):
    html = _html(user_client, "/")
    quick = html.split("Быстрые действия")[1]
    assert "quick-split" in quick and "quick-grid" in quick
    assert "/transactions/add?kind=income" in quick and "/transactions/add?kind=expense" in quick
    for path in ("/budgets/", "/analytics/", "/transactions/import", "/transactions/export.csv"):
        assert f'href="{path}' in quick, path


def test_operation_form_uses_segmented_switch_back_button_and_action_bar(user_client):
    html = _html(user_client, "/transactions/add")
    assert 'class="segmented segmented-block"' in html and "segmented-income" in html and "segmented-expense" in html
    assert 'class="back-btn"' in html and 'class="form-actions"' in html
    assert html.index("Отмена") < html.index("Сохранить</button>")  # главное действие — справа


def test_row_actions_are_icon_group_and_delete_modal_has_ghost_cancel(app, user_client):
    add_tx(user_client, app, "alice", "expense", "10", "Продукты", dt.date.today())
    html = _html(user_client, "/transactions/")
    assert 'class="row-actions"' in html and "btn-icon-danger" in html
    assert 'class="btn btn-ghost" data-bs-dismiss="modal"' in html


def test_every_form_page_has_back_button_and_action_bar(user_client):
    for url in ("/transactions/add", "/transactions/import", "/settings/card"):
        html = _html(user_client, url)
        assert 'class="back-btn"' in html and 'class="form-actions"' in html, url


def test_settings_links_to_card_editor(user_client):
    html = _html(user_client, "/settings/")
    assert 'href="/settings/card"' in html and "Настроить карту" in html


def test_button_system_in_css(client):
    css = client.get("/static/css/style.css").get_data(as_text=True)
    for needle in (".btn-icon", ".row-actions", ".segmented", ".form-actions", ".dock", ".btn-soft", ".btn-ghost", ".back-btn"):
        assert needle in css, needle


def test_desktop_has_top_tabs_and_profile_pill(user_client):
    html = _html(user_client, "/")
    tabs = html.split('class="topnav d-none d-lg-flex"')[1].split("</nav>")[0]
    for path in ("/", "/transactions/", "/budgets/", "/analytics/", "/support/"):
        assert f'href="{path}"' in tabs, path
    assert "topnav-link active" in tabs
    assert "logout-text" in html
