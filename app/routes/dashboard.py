"""Главная страница."""
import datetime as dt

from flask import Blueprint, render_template, request
from flask_login import current_user, login_required

from .. import accounts as accounts_lib
from .. import card as card_lib
from ..services import build_dashboard, list_accounts, parse_month
from ..site_content import slogan_of_the_day

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def index():
    year, month = parse_month(request.args.get("month"), dt.date.today())
    data = build_dashboard(current_user.id, year, month)
    card = card_lib.build_view(current_user.card_settings, current_user.username, current_user.id)
    account_items = accounts_lib.view_all(list_accounts(current_user.id))
    return render_template(
        "dashboard/index.html",
        card=card,
        slogan=slogan_of_the_day(),
        accounts=account_items,
        account_summary=accounts_lib.summarize(account_items),
        account_kinds=accounts_lib.KINDS,
        **data,
    )
