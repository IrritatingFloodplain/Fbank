"""Доходы и расходы: список, добавление, редактирование, удаление, экспорт CSV."""
import datetime as dt
import re
import secrets
import time
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..forms import ImportUploadForm, TransactionForm
from ..import_service import default_fallbacks, execute_import, plan_import
from ..importer import (
    AMOUNT_SIGNED,
    AMOUNT_SPLIT,
    DATE_DMY,
    DATE_MDY,
    FIELDS,
    ImportFormatError,
    ImportOptions,
    guess_amount_mode,
    guess_mapping,
    parse_rows,
    read_statement,
)
from ..models import EXPENSE, INCOME, KINDS, Transaction
from ..money import amount_for_input
from ..services import (
    ServiceError,
    create_transaction,
    get_filtered_totals,
    list_categories,
    parse_transaction_filters,
    transactions_select,
    transactions_to_csv,
    update_transaction,
)
from ..utils import commit_session, get_owned_or_404, is_safe_redirect_target

bp = Blueprint("transactions", __name__)


@bp.route("/")
@login_required
def index():
    filters, errors = parse_transaction_filters(request.args)
    for message in errors:
        flash(message, "warning")
    pagination = db.paginate(
        transactions_select(current_user.id, filters),
        page=filters.page,
        per_page=current_app.config["TRANSACTIONS_PER_PAGE"],
        error_out=False,
    )
    return render_template(
        "transactions/index.html",
        filters=filters,
        pagination=pagination,
        totals=get_filtered_totals(current_user.id, filters),
        categories=list_categories(current_user.id),
    )


@bp.route("/add", methods=["GET", "POST"])
@login_required
def add():
    form = TransactionForm(user_id=current_user.id)
    if request.method == "GET":
        preset_kind = request.args.get("kind")
        if preset_kind in KINDS:
            form.kind.data = preset_kind
    if form.validate_on_submit():
        try:
            create_transaction(
                current_user.id,
                kind=form.kind.data,
                amount_cents=form.amount_cents,
                category_id=form.category_id.data,
                date=form.date.data,
                comment=form.comment.data,
            )
        except ServiceError as exc:
            flash(str(exc), "danger")
        else:
            if commit_session():
                flash("Операция добавлена.", "success")
                return redirect(url_for("transactions.index"))
    return render_template("transactions/form.html", form=form, mode="add")


@bp.route("/<int:transaction_id>/edit", methods=["GET", "POST"])
@login_required
def edit(transaction_id):
    tx = get_owned_or_404(Transaction, transaction_id)
    form = TransactionForm(obj=tx, user_id=current_user.id)
    if request.method == "GET":
        form.amount.data = amount_for_input(tx.amount_cents)
    if form.validate_on_submit():
        try:
            update_transaction(
                tx,
                kind=form.kind.data,
                amount_cents=form.amount_cents,
                category_id=form.category_id.data,
                date=form.date.data,
                comment=form.comment.data,
            )
        except ServiceError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        else:
            if commit_session():
                flash("Операция обновлена.", "success")
                return redirect(url_for("transactions.index"))
    return render_template("transactions/form.html", form=form, mode="edit", transaction=tx)


@bp.route("/<int:transaction_id>/delete", methods=["POST"])
@login_required
def delete(transaction_id):
    tx = get_owned_or_404(Transaction, transaction_id)
    db.session.delete(tx)
    if commit_session():
        flash("Операция удалена.", "success")
    target = request.form.get("next")
    if is_safe_redirect_target(target):
        return redirect(target)
    return redirect(url_for("transactions.index"))


@bp.route("/export.csv")
@login_required
def export_csv():
    """Экспорт операций текущего пользователя с учётом фильтров из URL."""
    filters, _ = parse_transaction_filters(request.args)
    rows = db.session.scalars(transactions_select(current_user.id, filters)).all()
    filename = f"transactions_{dt.date.today():%Y-%m-%d}.csv"
    return Response(
        transactions_to_csv(rows, current_user.currency),
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --------------------------------------------------------------------------
# Импорт истории из CSV-выписки другого банка
# --------------------------------------------------------------------------
IMPORT_MAX_BYTES = 900 * 1024
IMPORT_MAX_AGE_SECONDS = 2 * 60 * 60
_IMPORT_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

IMPORT_FIELD_LABELS = {
    "date": "Дата",
    "amount": "Сумма (минус — расход, плюс — доход)",
    "debit": "Списание (расход)",
    "credit": "Зачисление (доход)",
    "description": "Описание → комментарий",
    "category": "Категория из банка",
    "type": "Тип операции (необязательно)",
}


def _import_dir() -> Path:
    configured = current_app.config.get("IMPORT_DIR")
    path = Path(configured) if configured else Path(current_app.instance_path) / "imports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _import_path(token: str) -> Path | None:
    """Путь к загруженному файлу текущего пользователя; имя содержит id пользователя."""
    if not _IMPORT_TOKEN_RE.match(token or ""):
        return None
    return _import_dir() / f"{current_user.id}-{token}.csv"


def _cleanup_old_imports() -> None:
    cutoff = time.time() - IMPORT_MAX_AGE_SECONDS
    for file in _import_dir().glob("*.csv"):
        try:
            if file.stat().st_mtime < cutoff:
                file.unlink()
        except OSError:
            pass


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@bp.route("/import", methods=["GET", "POST"])
@login_required
def import_upload():
    """Шаг 1: загрузка файла выписки."""
    form = ImportUploadForm()
    if form.validate_on_submit():
        raw = form.file.data.read(IMPORT_MAX_BYTES + 1)
        if len(raw) > IMPORT_MAX_BYTES:
            flash("Файл слишком большой (не более 900 КБ). Разделите выписку на части по периодам.", "danger")
        else:
            try:
                parsed = read_statement(raw)
            except ImportFormatError as exc:
                flash(str(exc), "danger")
            else:
                _cleanup_old_imports()
                token = secrets.token_urlsafe(16)
                _import_path(token).write_text(parsed.text, encoding="utf-8")
                return redirect(url_for("transactions.import_review", token=token))
    return render_template("transactions/import_upload.html", form=form)


@bp.route("/import/<token>", methods=["GET", "POST"])
@login_required
def import_review(token):
    """Шаг 2: проверка колонок, предпросмотр и подтверждение импорта."""
    path = _import_path(token)
    if path is None or not path.is_file():
        abort(404)
    try:
        parsed = read_statement(path.read_bytes())
    except ImportFormatError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("transactions.import_upload"))

    categories = list_categories(current_user.id)
    fallbacks = default_fallbacks(categories)
    guessed = guess_mapping(parsed.headers)
    form = request.form

    if request.method == "POST":
        mapping = {name: _int_or_none(form.get(f"map_{name}")) for name in FIELDS}
        options = ImportOptions(
            mapping=mapping,
            amount_mode=AMOUNT_SPLIT if form.get("amount_mode") == AMOUNT_SPLIT else AMOUNT_SIGNED,
            date_order=DATE_MDY if form.get("date_order") == DATE_MDY else DATE_DMY,
            flip_sign=form.get("flip_sign") == "1",
        )
        skip_duplicates = form.get("skip_duplicates") == "1"
        create_categories = form.get("create_categories") == "1"
        fallback_expense = _int_or_none(form.get("fallback_expense"))
        fallback_income = _int_or_none(form.get("fallback_income"))
    else:
        options = ImportOptions(mapping=guessed, amount_mode=guess_amount_mode(guessed))
        skip_duplicates, create_categories = True, False
        fallback_expense, fallback_income = fallbacks[EXPENSE], fallbacks[INCOME]

    error, result, plan = None, None, None
    try:
        result = parse_rows(parsed, options)
        plan = plan_import(
            current_user.id,
            result.rows,
            skip_duplicates=skip_duplicates,
            create_categories=create_categories,
            fallback_expense_id=fallback_expense,
            fallback_income_id=fallback_income,
        )
    except (ImportFormatError, ServiceError) as exc:
        error = str(exc)

    if request.method == "POST" and form.get("do") == "import" and plan is not None:
        if not plan.to_import:
            flash("Нечего импортировать: все строки — дубликаты, нулевые или с ошибками.", "warning")
        else:
            try:
                summary = execute_import(current_user.id, plan)
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                current_app.logger.exception("Ошибка при импорте операций")
                flash("Не удалось сохранить операции из-за ошибки базы данных. Попробуйте ещё раз.", "danger")
            else:
                path.unlink(missing_ok=True)
                message = f"Импортировано операций: {summary.imported}."
                if summary.duplicates:
                    message += f" Пропущено дубликатов: {summary.duplicates}."
                if summary.categories_created:
                    message += f" Создано категорий: {summary.categories_created}."
                flash(message, "success")
                return redirect(url_for("transactions.index"))

    return render_template(
        "transactions/import_review.html",
        token=token,
        parsed=parsed,
        sample_rows=parsed.rows[:5],
        options=options,
        field_labels=IMPORT_FIELD_LABELS,
        skip_duplicates=skip_duplicates,
        create_categories=create_categories,
        fallback_expense=fallback_expense,
        fallback_income=fallback_income,
        categories=categories,
        result=result,
        plan=plan,
        error=error,
        preview_limit=15,
    )
