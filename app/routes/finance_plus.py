"""FinanceTracker 2.0: goals, recurring payments, calendar, transfers and insights."""
import datetime as dt
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select

from ..extensions import db
from ..models import (Account, AccountEntry, Budget, Goal, GoalContribution,
                      PlannedEvent, RecurringPayment, Transfer, FinancialSnapshot)
from ..services import get_totals, list_accounts

bp = Blueprint("finance_plus", __name__)


def _cents(value, allow_zero=False):
    try:
        raw = str(value or "").strip().replace(" ", "").replace(",", ".")
        amount = Decimal(raw).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        cents = int(amount * 100)
        if cents < (0 if allow_zero else 1):
            return None
        return cents
    except (InvalidOperation, ValueError, TypeError):
        return None


def _date(value, fallback=None):
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return fallback


def _owned_goal(goal_id):
    return db.session.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == current_user.id))


def _owned_account(account_id):
    return db.session.scalar(select(Account).where(Account.id == account_id, Account.user_id == current_user.id))


@bp.route("/goals", methods=["GET", "POST"])
@login_required
def goals():
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:100]
        target = _cents(request.form.get("target"))
        date = _date(request.form.get("target_date"))
        if not title or not target:
            flash("Укажи название цели и корректную сумму.", "warning")
        else:
            db.session.add(Goal(user_id=current_user.id, title=title, target_cents=target, target_date=date))
            db.session.commit()
            flash("Цель создана.", "success")
        return redirect(url_for("finance_plus.goals"))
    items = db.session.scalars(select(Goal).where(Goal.user_id == current_user.id).order_by(Goal.is_completed, Goal.created_at.desc())).all()
    return render_template("finance_plus/goals.html", goals=items)


@bp.post("/goals/<int:goal_id>/contribute")
@login_required
def contribute(goal_id):
    goal = _owned_goal(goal_id)
    if goal is None:
        from flask import abort
        abort(404)
    amount = _cents(request.form.get("amount"))
    if not amount:
        flash("Введи корректную сумму пополнения.", "warning")
    else:
        goal.current_cents += amount
        goal.is_completed = goal.current_cents >= goal.target_cents
        db.session.add(GoalContribution(goal_id=goal.id, amount_cents=amount, note=request.form.get("note", "")[:180]))
        db.session.commit()
        flash("Взнос добавлен. Отличная работа!", "success")
    return redirect(url_for("finance_plus.goals"))


@bp.post("/goals/<int:goal_id>/delete")
@login_required
def delete_goal(goal_id):
    goal = _owned_goal(goal_id)
    if goal is None:
        from flask import abort
        abort(404)
    db.session.delete(goal); db.session.commit()
    flash("Цель удалена.", "info")
    return redirect(url_for("finance_plus.goals"))


@bp.route("/recurring", methods=["GET", "POST"])
@login_required
def recurring():
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:100]
        amount = _cents(request.form.get("amount"))
        frequency = request.form.get("frequency", "monthly")
        kind = request.form.get("kind", "expense")
        date = _date(request.form.get("next_date"), dt.date.today())
        if not title or not amount or frequency not in {"weekly", "monthly", "quarterly", "yearly"} or kind not in {"income", "expense"}:
            flash("Проверь название, сумму и периодичность.", "warning")
        else:
            db.session.add(RecurringPayment(user_id=current_user.id, title=title, amount_cents=amount, frequency=frequency, kind=kind, next_date=date, note=request.form.get("note", "")[:180]))
            db.session.commit(); flash("Регулярный платёж добавлен.", "success")
        return redirect(url_for("finance_plus.recurring"))
    items = db.session.scalars(select(RecurringPayment).where(RecurringPayment.user_id == current_user.id).order_by(RecurringPayment.is_active.desc(), RecurringPayment.next_date)).all()
    return render_template("finance_plus/recurring.html", items=items)


@bp.post("/recurring/<int:item_id>/toggle")
@login_required
def toggle_recurring(item_id):
    item = db.session.scalar(select(RecurringPayment).where(RecurringPayment.id == item_id, RecurringPayment.user_id == current_user.id))
    if item is None:
        from flask import abort
        abort(404)
    item.is_active = not item.is_active; db.session.commit()
    return redirect(url_for("finance_plus.recurring"))


@bp.post("/recurring/<int:item_id>/delete")
@login_required
def delete_recurring(item_id):
    item = db.session.scalar(select(RecurringPayment).where(RecurringPayment.id == item_id, RecurringPayment.user_id == current_user.id))
    if item is None:
        from flask import abort
        abort(404)
    db.session.delete(item); db.session.commit()
    return redirect(url_for("finance_plus.recurring"))


@bp.route("/calendar", methods=["GET", "POST"])
@login_required
def calendar():
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:120]
        date = _date(request.form.get("event_date"))
        amount = _cents(request.form.get("amount", "0"), allow_zero=True)
        kind = request.form.get("kind", "expense")
        if not title or not date or amount is None or kind not in {"income", "expense"}:
            flash("Проверь название, дату и сумму события.", "warning")
        else:
            db.session.add(PlannedEvent(user_id=current_user.id, title=title, event_date=date, amount_cents=amount, kind=kind, note=request.form.get("note", "")[:255]))
            db.session.commit(); flash("Событие добавлено в календарь.", "success")
        return redirect(url_for("finance_plus.calendar"))
    today = dt.date.today()
    start, end = today - dt.timedelta(days=7), today + dt.timedelta(days=45)
    events = db.session.scalars(select(PlannedEvent).where(PlannedEvent.user_id == current_user.id, PlannedEvent.event_date.between(start, end)).order_by(PlannedEvent.event_date)).all()
    recurring_items = db.session.scalars(select(RecurringPayment).where(RecurringPayment.user_id == current_user.id, RecurringPayment.is_active.is_(True))).all()
    return render_template("finance_plus/calendar.html", events=events, recurring_items=recurring_items, today=today)


@bp.post("/calendar/<int:event_id>/delete")
@login_required
def delete_event(event_id):
    event = db.session.scalar(select(PlannedEvent).where(PlannedEvent.id == event_id, PlannedEvent.user_id == current_user.id))
    if event is None:
        from flask import abort
        abort(404)
    db.session.delete(event); db.session.commit()
    return redirect(url_for("finance_plus.calendar"))


@bp.route("/transfers", methods=["GET", "POST"])
@login_required
def transfers():
    accounts = list_accounts(current_user.id)
    if request.method == "POST":
        source = _owned_account(request.form.get("from_account", type=int))
        target = _owned_account(request.form.get("to_account", type=int))
        amount = _cents(request.form.get("amount"))
        if not source or not target or source.id == target.id or not amount:
            flash("Выбери два разных своих счёта и корректную сумму.", "warning")
        elif source.balance_cents < amount:
            flash("На исходном счёте недостаточно средств по указанному балансу.", "danger")
        else:
            source.balance_cents -= amount; target.balance_cents += amount
            transfer = Transfer(user_id=current_user.id, from_account_id=source.id, to_account_id=target.id, amount_cents=amount, note=request.form.get("note", "")[:180])
            db.session.add(transfer); db.session.flush()
            db.session.add(AccountEntry(user_id=current_user.id, account_id=source.id, amount_cents=-amount, entry_type="transfer_out", reference_id=transfer.id, note=transfer.note))
            db.session.add(AccountEntry(user_id=current_user.id, account_id=target.id, amount_cents=amount, entry_type="transfer_in", reference_id=transfer.id, note=transfer.note))
            db.session.commit(); flash("Перевод между счетами выполнен.", "success")
        return redirect(url_for("finance_plus.transfers"))
    rows = db.session.scalars(select(Transfer).where(Transfer.user_id == current_user.id).order_by(Transfer.transfer_date.desc(), Transfer.id.desc()).limit(30)).all()
    account_names = {a.id: a.title for a in accounts}
    return render_template("finance_plus/transfers.html", accounts=accounts, transfers=rows, account_names=account_names)


@bp.route("/insights", methods=["GET", "POST"])
@login_required
def insights():
    today = dt.date.today(); month_start = today.replace(day=1)
    totals = get_totals(current_user.id, month_start, today)
    accounts = list_accounts(current_user.id)
    assets = sum(a.balance_cents for a in accounts if a.kind not in {"credit", "loan", "mortgage"})
    liabilities = sum(a.balance_cents for a in accounts if a.kind in {"credit", "loan", "mortgage"})
    net_worth = assets - liabilities
    budget_rows = db.session.scalars(select(Budget).where(Budget.user_id == current_user.id, Budget.year == today.year, Budget.month == today.month)).all()
    overall = next((b for b in budget_rows if b.category_id is None), None)
    budget_ratio = min(1.0, totals.expense / overall.amount_cents) if overall and overall.amount_cents else 0
    savings_rate = (totals.income - totals.expense) / totals.income if totals.income else 0
    months_left = 12 - today.month
    projection = net_worth + (totals.income - totals.expense) * months_left
    scenario = None
    if request.method == "POST":
        saving = _cents(request.form.get("monthly_saving"), allow_zero=True)
        horizon = request.form.get("months", type=int)
        if saving is not None and horizon and 1 <= horizon <= 120:
            scenario = saving * horizon
        else:
            flash("Укажи ежемесячную сумму и срок от 1 до 120 месяцев.", "warning")
    # Keep a daily point-in-time snapshot without overwriting historical dates.
    snap = db.session.scalar(select(FinancialSnapshot).where(FinancialSnapshot.user_id == current_user.id, FinancialSnapshot.snapshot_date == today))
    if snap is None:
        db.session.add(FinancialSnapshot(user_id=current_user.id, snapshot_date=today, assets_cents=assets, liabilities_cents=liabilities, net_worth_cents=net_worth)); db.session.commit()
    return render_template("finance_plus/insights.html", totals=totals, assets=assets, liabilities=liabilities, net_worth=net_worth, budget_ratio=budget_ratio, savings_rate=savings_rate, projection=projection, scenario=scenario)
