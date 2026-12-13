"""Хранение серверных Flask-сессий в общей SQL-базе данных."""
from __future__ import annotations

import datetime as dt
import secrets
import threading
import time

from flask import request
from flask.sessions import SessionInterface, SessionMixin, TaggedJSONSerializer
from sqlalchemy import delete, update
from werkzeug.datastructures import CallbackDict

from .extensions import db
from .models import ServerSession


class DatabaseSession(CallbackDict, SessionMixin):
    """Словарь сессии, отслеживающий чтение и изменение данных."""

    def __init__(self, initial=None, sid: str | None = None, new: bool = False):
        def on_update(_session):
            self.modified = True

        super().__init__(initial, on_update)
        self.sid = sid
        self.new = new
        self.modified = False
        self.accessed = False
        self.expires_at: dt.datetime | None = None
        self.clear_cookie = False

    def __getitem__(self, key):
        self.accessed = True
        return super().__getitem__(key)

    def get(self, key, default=None):
        self.accessed = True
        return super().get(key, default)

    def setdefault(self, key, default=None):
        self.accessed = True
        return super().setdefault(key, default)

    def __contains__(self, key):
        self.accessed = True
        return super().__contains__(key)

    def __iter__(self):
        self.accessed = True
        return super().__iter__()

    def keys(self):
        self.accessed = True
        return super().keys()

    def values(self):
        self.accessed = True
        return super().values()

    def items(self):
        self.accessed = True
        return super().items()


class SQLAlchemySessionInterface(SessionInterface):
    """В cookie хранится только случайный ID, данные лежат в таблице server_sessions."""

    session_class = DatabaseSession
    serializer = TaggedJSONSerializer()

    def __init__(self, cleanup_interval: int = 3600):
        self.cleanup_interval = max(60, int(cleanup_interval))
        self._cleanup_lock = threading.Lock()
        self._last_cleanup = 0.0

    @staticmethod
    def _utcnow() -> dt.datetime:
        # В модели используется DateTime без timezone для совместимости SQLite/PostgreSQL.
        return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)

    def _cleanup_expired(self, app) -> None:
        """Удаляет просроченные записи не чаще одного раза за интервал на процесс."""
        now_monotonic = time.monotonic()
        if now_monotonic - self._last_cleanup < self.cleanup_interval:
            return
        with self._cleanup_lock:
            now_monotonic = time.monotonic()
            if now_monotonic - self._last_cleanup < self.cleanup_interval:
                return
            self._last_cleanup = now_monotonic
            try:
                db.session.execute(
                    delete(ServerSession).where(ServerSession.expires_at <= self._utcnow())
                )
                db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.exception("Не удалось очистить просроченные сессии")

    def open_session(self, app, request):
        self._cleanup_expired(app)
        sid = request.cookies.get(self.get_cookie_name(app), "")
        had_cookie = bool(sid)
        if sid and len(sid) <= 64:
            try:
                record = db.session.get(ServerSession, sid)
                if record is not None:
                    if record.expires_at > self._utcnow():
                        data = self.serializer.loads(record.data)
                        session = self.session_class(data, sid=sid)
                        session.expires_at = record.expires_at
                        # Флаг уже записан в БД; повторная установка пометила бы
                        # каждую сессию изменённой и вызывала UPDATE на каждом запросе.
                        return session
                    db.session.delete(record)
                    db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.exception("Не удалось прочитать серверную сессию")
                # Повреждённую запись не оставляем, чтобы ошибка не повторялась.
                try:
                    db.session.execute(delete(ServerSession).where(ServerSession.id == sid))
                    db.session.commit()
                except Exception:
                    db.session.rollback()
        session = self.session_class(sid=secrets.token_urlsafe(32), new=True)
        session.clear_cookie = had_cookie
        return session

    def regenerate(self, session: DatabaseSession) -> None:
        """Меняет ID сессии после входа/выхода, предотвращая фиксацию сессии."""
        old_sid = getattr(session, "sid", None)
        if old_sid:
            db.session.execute(delete(ServerSession).where(ServerSession.id == old_sid))
        session.sid = secrets.token_urlsafe(32)
        session.new = True
        session.modified = True

    def save_session(self, app, session: DatabaseSession, response) -> None:
        name = self.get_cookie_name(app)
        domain = self.get_cookie_domain(app)
        path = self.get_cookie_path(app)

        if session.accessed:
            response.vary.add("Cookie")

        if not session:
            if session.modified:
                try:
                    db.session.execute(delete(ServerSession).where(ServerSession.id == session.sid))
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                    app.logger.exception("Не удалось удалить серверную сессию")
                response.delete_cookie(
                    name,
                    domain=domain,
                    path=path,
                    secure=self.get_cookie_secure(app),
                    httponly=self.get_cookie_httponly(app),
                    samesite=self.get_cookie_samesite(app),
                )
            elif session.clear_cookie:
                response.delete_cookie(
                    name,
                    domain=domain,
                    path=path,
                    secure=self.get_cookie_secure(app),
                    httponly=self.get_cookie_httponly(app),
                    samesite=self.get_cookie_samesite(app),
                )
            return

        now = self._utcnow()
        # Вошедший пользователь (session.permanent) — полный срок, остальные — короткий.
        if session.permanent:
            lifetime = app.permanent_session_lifetime
        else:
            lifetime = dt.timedelta(
                seconds=max(60, int(app.config.get("ANONYMOUS_SESSION_LIFETIME_SECONDS", 7200)))
            )
        expires_at = now + lifetime

        # Не делаем UPDATE/COMMIT на каждом GET. Содержимое записывается только
        # при изменении; срок жизни продлевается не чаще одного раза в сутки.
        if not session.new and not session.modified:
            if not session.permanent:
                return  # срок анонимной сессии не продлевается
            refresh_window = dt.timedelta(
                seconds=max(0, int(app.config.get("SESSION_REFRESH_WINDOW_SECONDS", 86400)))
            )
            if session.expires_at is None or session.expires_at - now > refresh_window:
                return
            try:
                db.session.execute(
                    update(ServerSession)
                    .where(
                        ServerSession.id == session.sid,
                        ServerSession.expires_at > now,
                    )
                    .values(expires_at=expires_at)
                )
                db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.exception("Не удалось продлить срок серверной сессии")
                return
            session.expires_at = expires_at
            response.set_cookie(
                name,
                session.sid,
                expires=self.get_expiration_time(app, session),
                httponly=self.get_cookie_httponly(app),
                secure=self.get_cookie_secure(app),
                samesite=self.get_cookie_samesite(app),
                domain=domain,
                path=path,
            )
            response.vary.add("Cookie")
            return
        try:
            serialized = self.serializer.dumps(dict(session))
            record = db.session.get(ServerSession, session.sid)
            if record is None:
                db.session.add(
                    ServerSession(id=session.sid, data=serialized, expires_at=expires_at)
                )
            else:
                record.data = serialized
                record.expires_at = expires_at
            db.session.commit()
            session.expires_at = expires_at
        except Exception:
            db.session.rollback()
            app.logger.exception("Не удалось сохранить серверную сессию")
            return

        response.set_cookie(
            name,
            session.sid,
            expires=self.get_expiration_time(app, session),
            httponly=self.get_cookie_httponly(app),
            secure=self.get_cookie_secure(app),
            samesite=self.get_cookie_samesite(app),
            domain=domain,
            path=path,
        )
        response.vary.add("Cookie")
