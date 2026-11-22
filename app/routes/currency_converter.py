"""Конвертер валют, доступных в настройках FinanceTracker."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..money import CURRENCIES, DEFAULT_CURRENCY
from ..rates import RateError, get_rate

bp = Blueprint("currency_converter", __name__)


def _amount(raw: str) -> Decimal | None:
    text = (raw or "").strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not text or len(text) > 24:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0 or value > Decimal("999999999999"):
        return None
    return value


@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    amount_text = "100"
    source = current_user.currency if current_user.currency in CURRENCIES else DEFAULT_CURRENCY
    target = "USD" if source != "USD" else "EUR"
    result = None
    rate_text = None
    updated = None
    error = None

    if request.method == "POST":
        amount_text = request.form.get("amount", "").strip()
        source = request.form.get("source", "")
        target = request.form.get("target", "")
        amount = _amount(amount_text)
        if amount is None:
            error = "Введите корректную неотрицательную сумму."
        elif source not in CURRENCIES or target not in CURRENCIES:
            error = "Выберите валюты из списка."
        else:
            try:
                rate = get_rate(source, target)
                result = (amount * rate.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                rate_text = rate.value_text
                updated = rate.updated
            except RateError as exc:
                error = str(exc)

    return render_template(
        "currency_converter/index.html",
        currencies=CURRENCIES,
        amount=amount_text,
        source=source,
        target=target,
        result=result,
        rate_text=rate_text,
        updated=updated,
        error=error,
    )
