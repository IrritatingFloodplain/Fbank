"""Страница аналитики за выбранный период."""
import datetime as dt

from flask import Blueprint, flash, render_template, request
from flask_login import current_user, login_required

from ..services import analytics_report, parse_period, shift_month

bp = Blueprint("analytics", __name__)


def _presets(today: dt.date) -> list[dict]:
    """Быстрые периоды для кнопок над формой."""
    this_start = today.replace(day=1)
    prev_year, prev_month = shift_month(today.year, today.month, -1)
    prev_start = dt.date(prev_year, prev_month, 1)
    prev_end = this_start - dt.timedelta(days=1)
    three_year, three_month = shift_month(today.year, today.month, -2)
    return [
        {"label": "Этот месяц", "date_from": this_start, "date_to": today},
        {"label": "Прошлый месяц", "date_from": prev_start, "date_to": prev_end},
        {"label": "3 месяца", "date_from": dt.date(three_year, three_month, 1), "date_to": today},
        {"label": "С начала года", "date_from": dt.date(today.year, 1, 1), "date_to": today},
    ]


@bp.route("/")
@login_required
def index():
    today = dt.date.today()
    start, end, errors = parse_period(request.args, today)
    for message in errors:
        flash(message, "warning")
    report = analytics_report(current_user.id, start, end)
    return render_template("analytics/index.html", report=report, presets=_presets(today))
