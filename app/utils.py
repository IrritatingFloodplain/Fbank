"""Вспомогательные функции приложения."""
import os
import secrets
from pathlib import Path
from urllib.parse import urljoin, urlparse

from flask import abort, current_app, flash, request
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from .extensions import db


def load_or_create_secret_key(instance_dir: Path) -> str:
    """Возвращает ключ из instance/secret_key.txt, создавая его при первом запуске."""
    key_file = Path(instance_dir) / "secret_key.txt"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    key = secrets.token_hex(32)
    key_file.write_text(key, encoding="utf-8")
    try:
        os.chmod(key_file, 0o600)
    except OSError:  # например, на Windows
        pass
    return key


def is_safe_redirect_target(target) -> bool:
    """Разрешает только относительные пути своего сайта (защита от open redirect)."""
    if not target or "\\" in target or not target.startswith("/") or target.startswith("//"):
        return False
    host_url = urlparse(request.host_url)
    redirect_url = urlparse(urljoin(request.host_url, target))
    return redirect_url.scheme in ("http", "https") and host_url.netloc == redirect_url.netloc


def get_owned_or_404(model, object_id):
    """Возвращает объект, только если он принадлежит текущему пользователю.

    Для чужих и несуществующих объектов ответ одинаковый (404), чтобы нельзя было
    узнать, существует ли запись с таким ID.
    """
    obj = db.session.get(model, object_id)
    if obj is None or obj.user_id != current_user.id:
        abort(404)
    return obj


def commit_session() -> bool:
    """Фиксирует транзакцию; при ошибке БД откатывает и показывает сообщение."""
    try:
        db.session.commit()
        return True
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Ошибка базы данных при сохранении")
        flash("Не удалось сохранить изменения из-за ошибки базы данных. Попробуйте ещё раз.", "danger")
        return False
