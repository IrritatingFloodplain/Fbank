"""Регистрация всех blueprint-ов приложения."""
from flask import Flask

from .admin import bp as admin_bp
from .accounts import bp as accounts_bp
from .analytics import bp as analytics_bp
from .auth import bp as auth_bp
from .budgets import bp as budgets_bp
from .categories import bp as categories_bp
from .dashboard import bp as dashboard_bp
from .settings import bp as settings_bp
from .support import bp as support_bp
from .transactions import bp as transactions_bp
from .finance_plus import bp as finance_plus_bp
from .currency_converter import bp as currency_converter_bp


def register_blueprints(app: Flask) -> None:
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(transactions_bp, url_prefix="/transactions")
    app.register_blueprint(finance_plus_bp, url_prefix="/plus")
    app.register_blueprint(currency_converter_bp, url_prefix="/converter")
    app.register_blueprint(accounts_bp, url_prefix="/accounts")
    app.register_blueprint(categories_bp, url_prefix="/categories")
    app.register_blueprint(budgets_bp, url_prefix="/budgets")
    app.register_blueprint(analytics_bp, url_prefix="/analytics")
    app.register_blueprint(settings_bp, url_prefix="/settings")
    app.register_blueprint(support_bp, url_prefix="/support")
    app.register_blueprint(admin_bp, url_prefix="/admin")
