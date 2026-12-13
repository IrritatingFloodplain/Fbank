"""Обработчики ошибок: аккуратные страницы 400/403/404/500."""
from flask import Flask, render_template
from flask_wtf.csrf import CSRFError
from sqlalchemy.exc import SQLAlchemyError

from .extensions import db


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(CSRFError)
    def handle_csrf_error(error):
        return render_template("errors/400.html", reason=error.description), 400

    @app.errorhandler(400)
    def handle_bad_request(error):
        return render_template("errors/400.html", reason=None), 400

    @app.errorhandler(403)
    def handle_forbidden(error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def handle_not_found(error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def handle_too_large(error):
        return render_template("errors/413.html"), 413

    @app.errorhandler(SQLAlchemyError)
    def handle_database_error(error):
        db.session.rollback()
        app.logger.exception("Необработанная ошибка базы данных")
        return render_template("errors/500.html"), 500

    @app.errorhandler(500)
    def handle_server_error(error):
        db.session.rollback()
        return render_template("errors/500.html"), 500
