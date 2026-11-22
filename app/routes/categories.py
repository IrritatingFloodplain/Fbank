"""Управление категориями."""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..forms import CategoryForm, CategoryRenameForm
from ..models import EXPENSE, INCOME, Category
from ..services import (
    ServiceError,
    category_transaction_counts,
    create_category,
    delete_category,
    list_categories,
    rename_category,
)
from ..utils import commit_session, get_owned_or_404

bp = Blueprint("categories", __name__)


def _render_index(form):
    categories = list_categories(current_user.id)
    return render_template(
        "categories/index.html",
        form=form,
        income_categories=[c for c in categories if c.kind == INCOME],
        expense_categories=[c for c in categories if c.kind == EXPENSE],
        counts=category_transaction_counts(current_user.id),
    )


@bp.route("/")
@login_required
def index():
    return _render_index(CategoryForm(user_id=current_user.id))


@bp.route("/create", methods=["POST"])
@login_required
def create():
    form = CategoryForm(user_id=current_user.id)
    if form.validate_on_submit():
        try:
            create_category(current_user.id, form.name.data, form.kind.data)
        except ServiceError as exc:
            flash(str(exc), "danger")
        else:
            if commit_session():
                flash("Категория добавлена.", "success")
                return redirect(url_for("categories.index"))
    return _render_index(form)


@bp.route("/<int:category_id>/edit", methods=["GET", "POST"])
@login_required
def edit(category_id):
    category = get_owned_or_404(Category, category_id)
    form = CategoryRenameForm(obj=category, category=category)
    if form.validate_on_submit():
        try:
            rename_category(category, form.name.data)
        except ServiceError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        else:
            if commit_session():
                flash("Категория переименована.", "success")
                return redirect(url_for("categories.index"))
    return render_template("categories/edit.html", form=form, category=category)


@bp.route("/<int:category_id>/delete", methods=["POST"])
@login_required
def delete(category_id):
    category = get_owned_or_404(Category, category_id)
    reassign_to = request.form.get("reassign_to", type=int)
    try:
        moved, budgets_removed = delete_category(category, reassign_to)
    except ServiceError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("categories.index"))
    if commit_session():
        message = "Категория удалена."
        if moved:
            message += f" Перенесено операций: {moved}."
        if budgets_removed:
            message += f" Удалено бюджетов категории: {budgets_removed}."
        flash(message, "success")
    return redirect(url_for("categories.index"))
