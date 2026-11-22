"""Бюджеты на месяц: общий и по категориям."""
import datetime as dt

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..forms import BudgetAmountForm, BudgetForm
from ..models import Budget
from ..money import amount_for_input
from ..services import (
    ServiceError,
    budget_statuses,
    month_title,
    month_value,
    parse_month,
    set_budget,
    shift_month,
)
from ..utils import commit_session, get_owned_or_404

bp = Blueprint("budgets", __name__)


def _render_index(form, year, month):
    prev_year, prev_month = shift_month(year, month, -1)
    next_year, next_month = shift_month(year, month, 1)
    return render_template(
        "budgets/index.html",
        form=form,
        statuses=budget_statuses(current_user.id, year, month),
        month_title=month_title(year, month),
        month_value=month_value(year, month),
        prev_month_value=month_value(prev_year, prev_month),
        next_month_value=month_value(next_year, next_month),
    )


@bp.route("/")
@login_required
def index():
    year, month = parse_month(request.args.get("month"), dt.date.today())
    form = BudgetForm(user_id=current_user.id)
    form.month.data = month_value(year, month)
    return _render_index(form, year, month)


@bp.route("/save", methods=["POST"])
@login_required
def save():
    form = BudgetForm(user_id=current_user.id)
    if form.validate_on_submit():
        year, month = form.period
        category_id = form.category_id.data or None
        try:
            _, created = set_budget(current_user.id, category_id, year, month, form.amount_cents)
        except ServiceError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        else:
            if commit_session():
                flash("Бюджет создан." if created else "Бюджет обновлён.", "success")
                return redirect(url_for("budgets.index", month=month_value(year, month)))
    year, month = parse_month(form.month.data, dt.date.today())
    return _render_index(form, year, month)


@bp.route("/<int:budget_id>/edit", methods=["GET", "POST"])
@login_required
def edit(budget_id):
    budget = get_owned_or_404(Budget, budget_id)
    form = BudgetAmountForm()
    if request.method == "GET":
        form.amount.data = amount_for_input(budget.amount_cents)
    if form.validate_on_submit():
        budget.amount_cents = form.amount_cents
        if commit_session():
            flash("Бюджет обновлён.", "success")
            return redirect(url_for("budgets.index", month=month_value(budget.year, budget.month)))
    title = "Общий бюджет на месяц" if budget.category_id is None else budget.category.name
    return render_template(
        "budgets/edit.html",
        form=form,
        budget=budget,
        title=title,
        period=month_title(budget.year, budget.month),
    )


@bp.route("/<int:budget_id>/delete", methods=["POST"])
@login_required
def delete(budget_id):
    budget = get_owned_or_404(Budget, budget_id)
    period = month_value(budget.year, budget.month)
    db.session.delete(budget)
    if commit_session():
        flash("Бюджет удалён.", "success")
    return redirect(url_for("budgets.index", month=period))
