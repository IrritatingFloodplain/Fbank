"""Счета и карты: карты, счета, вклады, кредиты и ипотека пользователя."""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import accounts as accounts_lib
from ..extensions import db
from ..forms import AccountForm
from ..models import Account
from ..money import amount_for_input
from ..services import list_accounts
from ..utils import commit_session, get_owned_or_404

bp = Blueprint("accounts", __name__)


def _render_index():
    items = accounts_lib.view_all(list_accounts(current_user.id))
    return render_template(
        "accounts/index.html",
        accounts=items,
        summary=accounts_lib.summarize(items),
        kinds=accounts_lib.KINDS,
    )


@bp.route("/")
@login_required
def index():
    return _render_index()


def _fill_from_account(form: AccountForm, account: Account) -> AccountForm:
    """Заполняет форму для редактирования (GET); при POST данные формы важнее."""
    form.kind.data = account.kind if account.kind in accounts_lib.KINDS else accounts_lib.DEFAULT_KIND
    form.title.data = account.title
    form.institution.data = account.institution
    form.amount.data = amount_for_input(account.balance_cents)
    form.limit.data = amount_for_input(account.limit_cents) if account.limit_cents is not None else ""
    form.rate.data = accounts_lib.rate_text(account.rate)
    form.sync_labels()
    return form


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    """Открытие нового продукта. Первый продукт автоматически становится основным."""
    kind = request.args.get("kind")
    form = AccountForm(account_kind=kind if kind in accounts_lib.KINDS else accounts_lib.DEFAULT_KIND)
    if request.method == "POST":
        form = AccountForm()
    if form.validate_on_submit():
        meta = accounts_lib.KINDS[form.kind.data]
        account = Account(
            user_id=current_user.id,
            kind=form.kind.data,
            title=form.title.data or meta["label"],
            institution=form.institution.data or "",
            balance_cents=form.amount_cents or 0,
            limit_cents=form.limit_cents,
            rate=form.rate_value,
            is_primary=not list_accounts(current_user.id),
        )
        db.session.add(account)
        if commit_session():
            flash(f"Продукт «{account.title}» открыт.", "success")
            return redirect(url_for("accounts.index"))
    return render_template(
        "accounts/form.html", form=form, kinds=accounts_lib.KINDS, account=None
    )


@bp.route("/<int:account_id>/edit", methods=["GET", "POST"])
@login_required
def edit(account_id):
    account = get_owned_or_404(Account, account_id)
    if request.method == "GET":
        form = _fill_from_account(AccountForm(account_kind=account.kind), account)
    else:
        form = AccountForm()
    if form.validate_on_submit():
        meta = accounts_lib.KINDS[form.kind.data]
        account.kind = form.kind.data
        account.title = form.title.data or meta["label"]
        account.institution = form.institution.data or ""
        account.balance_cents = form.amount_cents or 0
        account.limit_cents = form.limit_cents
        account.rate = form.rate_value
        if commit_session():
            flash(f"Продукт «{account.title}» обновлён.", "success")
            return redirect(url_for("accounts.index"))
    return render_template(
        "accounts/form.html", form=form, kinds=accounts_lib.KINDS, account=account
    )


@bp.route("/<int:account_id>/primary", methods=["POST"])
@login_required
def make_primary(account_id):
    """Выбирает продукт для показа в окне карты на главной."""
    account = get_owned_or_404(Account, account_id)
    for item in list_accounts(current_user.id):
        item.is_primary = item.id == account.id
    if commit_session():
        flash(f"«{account.title}» теперь основной продукт.", "success")
    return redirect(url_for("accounts.index"))


@bp.route("/<int:account_id>/delete", methods=["POST"])
@login_required
def delete(account_id):
    account = get_owned_or_404(Account, account_id)
    title = account.title
    was_primary = account.is_primary
    db.session.delete(account)
    if was_primary:
        db.session.flush()
        remaining = list_accounts(current_user.id)
        if remaining:
            remaining[0].is_primary = True
    if commit_session():
        flash(f"Продукт «{title}» удалён.", "success")
    return redirect(url_for("accounts.index"))
