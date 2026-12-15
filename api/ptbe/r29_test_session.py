"""Synthetic same-origin session adapter; never mounted by the product app."""

import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import urlsplit


def install_test_session_schema(database):
    with database.transaction() as conn:
        conn.execute("CREATE TABLE r29_test_sessions (session_hash TEXT PRIMARY KEY,"
                     "actor_id TEXT NOT NULL REFERENCES actors(id), csrf_hash TEXT NOT NULL,"
                     "expires_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0,"
                     "auth_epoch INTEGER NOT NULL)")


class TestSessionAdapter:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def _hash(value):
        return hashlib.sha256(value.encode()).hexdigest()

    def _current(self, request):
        cookie = request.cookies.get("pt_session")
        if not cookie:
            return None
        with self.database.connection() as conn:
            row = conn.execute(
                "SELECT s.actor_id,s.csrf_hash,s.expires_at,s.revoked,s.auth_epoch,"
                "a.active,a.auth_epoch AS current_epoch FROM r29_test_sessions s "
                "JOIN actors a ON a.id=s.actor_id WHERE s.session_hash=?",
                (self._hash(cookie),)).fetchone()
        if not row or row["revoked"] or not row["active"] or row["auth_epoch"] != row["current_epoch"]:
            return None
        try:
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            if expires.tzinfo is None or expires <= datetime.now(timezone.utc):
                return None
        except ValueError:
            return None
        return row

    def resolve_subject(self, request):
        row = self._current(request)
        return row["actor_id"] if row else None

    def verify_write(self, request, actor_id):
        row = self._current(request)
        if not row or row["actor_id"] != actor_id:
            return False
        origin = request.headers.get("origin", "")
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        if (parsed.scheme != request.url.scheme or parsed.netloc != request.headers.get("host") or
                parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
            return False
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return False
        csrf_header = request.headers.get("X-CSRF-Token", "")
        csrf_cookie = request.cookies.get("pt_csrf", "")
        return bool(csrf_header and csrf_cookie and
                    hmac.compare_digest(csrf_header, csrf_cookie) and
                    hmac.compare_digest(self._hash(csrf_header), row["csrf_hash"]))

    @staticmethod
    def set_test_cookies(response, session_value, csrf_value):
        response.set_cookie("pt_session", session_value, httponly=True, secure=True,
                            samesite="lax", path="/")
        response.set_cookie("pt_csrf", csrf_value, httponly=False, secure=True,
                            samesite="lax", path="/")
