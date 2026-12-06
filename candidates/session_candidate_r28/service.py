"""Isolated R01b session service, never registered on the product app."""

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone


PUBLIC_ID = re.compile(r"^[A-Za-z0-9_-]{22}$")
NO_STORE = {"Cache-Control": "no-store"}


@dataclass(frozen=True)
class Request:
    session_cookie: str
    csrf_cookie: str = ""
    csrf_header: str = ""
    origin: str = ""
    fetch_site: str = "same-origin"
    idempotency_key: str = ""


@dataclass(frozen=True)
class Result:
    status: int
    body: dict
    headers: dict


class Rejected(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA = """
CREATE TABLE actors (
  id TEXT PRIMARY KEY, active INTEGER NOT NULL, email_verified INTEGER NOT NULL,
  auth_epoch INTEGER NOT NULL
);
CREATE TABLE sessions (
  session_hash TEXT PRIMARY KEY, public_id TEXT NOT NULL UNIQUE,
  actor_id TEXT NOT NULL REFERENCES actors(id), csrf_hash TEXT NOT NULL,
  created_at INTEGER, expires_at INTEGER NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0, auth_epoch INTEGER NOT NULL
);
CREATE INDEX sessions_actor_live ON sessions(actor_id,revoked,expires_at);
CREATE TABLE idempotency (
  actor_id TEXT NOT NULL, action TEXT NOT NULL, key TEXT NOT NULL,
  request_hash TEXT NOT NULL, response_json TEXT NOT NULL,
  PRIMARY KEY(actor_id,action,key)
);
CREATE TABLE audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL,
  action TEXT NOT NULL, target_public_id TEXT NOT NULL
);
"""


def initialize(path):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def write_transaction(path):
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _timestamp(value):
    if value is None:
        return None
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


class SessionService:
    def __init__(self, path, *, expected_origin, cursor_secret):
        if not expected_origin or len(cursor_secret) < 16:
            raise ValueError("synthetic service configuration incomplete")
        self.path = path
        self.expected_origin = expected_origin
        self.cursor_secret = cursor_secret

    def seed_actor(self, actor_id):
        with write_transaction(self.path) as conn:
            conn.execute("INSERT INTO actors VALUES (?,1,1,1)", (actor_id,))

    def create_session(self, actor_id, *, now, expires_at, created_at=None):
        """Synthetic login writer uses the same BEGIN IMMEDIATE lock as revoke-all."""
        cookie = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        public_id = secrets.token_urlsafe(16)
        with write_transaction(self.path) as conn:
            actor = conn.execute("SELECT active,email_verified,auth_epoch FROM actors WHERE id=?",
                                 (actor_id,)).fetchone()
            if not actor or not actor["active"] or not actor["email_verified"]:
                raise Rejected(401, "AUTH_REQUIRED")
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,0,?)",
                         (_hash(cookie), public_id, actor_id, _hash(csrf),
                          now if created_at is None else created_at, expires_at,
                          actor["auth_epoch"]))
        return cookie, csrf, public_id

    def _actor(self, conn, request, now):
        if not request.session_cookie:
            raise Rejected(401, "AUTH_REQUIRED")
        row = conn.execute(
            "SELECT s.session_hash,s.public_id,s.actor_id,s.csrf_hash,s.expires_at,"
            "s.auth_epoch AS session_epoch,a.auth_epoch,a.active,a.email_verified "
            "FROM sessions s JOIN actors a ON a.id=s.actor_id "
            "WHERE s.session_hash=? AND s.revoked=0",
            (_hash(request.session_cookie),),
        ).fetchone()
        if not row or not row["active"] or not row["email_verified"] or \
                row["expires_at"] <= now or row["session_epoch"] != row["auth_epoch"]:
            raise Rejected(401, "AUTH_REQUIRED")
        return row

    def _write_guard(self, request, subject):
        if request.origin != self.expected_origin or request.fetch_site == "cross-site" or \
                not request.csrf_header or not request.csrf_cookie or \
                not hmac.compare_digest(request.csrf_header, request.csrf_cookie) or \
                not hmac.compare_digest(_hash(request.csrf_header), subject["csrf_hash"]):
            raise Rejected(403, "CSRF_REQUIRED")
        if not request.idempotency_key or len(request.idempotency_key) > 200:
            raise Rejected(422, "VALIDATION_FAILED")

    def _result(self, operation):
        try:
            return Result(200, operation(), NO_STORE.copy())
        except Rejected as error:
            return Result(error.status, {"error": {"code": error.code}}, NO_STORE.copy())

    def protected_probe(self, request, *, now):
        def run():
            conn = connect(self.path)
            try:
                self._actor(conn, request, now)
                return {"authorized": True}
            finally:
                conn.close()
        return self._result(run)

    def _sort_key(self, row, current_id):
        return (0 if row["public_id"] == current_id else 1,
                1 if row["created_at"] is None else 0,
                -(row["created_at"] or 0), row["public_id"])

    def _cursor(self, payload):
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":"))
                                           .encode()).rstrip(b"=")
        signature = hmac.new(self.cursor_secret, encoded, hashlib.sha256).digest()
        return (encoded + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()

    def _read_cursor(self, cursor, subject):
        if len(cursor) > 512 or cursor.count(".") != 1:
            raise Rejected(422, "VALIDATION_FAILED")
        try:
            encoded, supplied = (part.encode() for part in cursor.split("."))
            expected = hmac.new(self.cursor_secret, encoded, hashlib.sha256).digest()
            actual = base64.urlsafe_b64decode(supplied + b"=" * (-len(supplied) % 4))
            if base64.urlsafe_b64encode(actual).rstrip(b"=") != supplied:
                raise ValueError("noncanonical cursor signature")
            if not hmac.compare_digest(expected, actual):
                raise ValueError("bad signature")
            raw_payload = base64.urlsafe_b64decode(encoded + b"=" * (-len(encoded) % 4))
            if base64.urlsafe_b64encode(raw_payload).rstrip(b"=") != encoded:
                raise ValueError("noncanonical cursor payload")
            payload = json.loads(raw_payload)
            if (payload.get("actor") != _hash(subject["actor_id"]) or
                    payload.get("epoch") != subject["auth_epoch"] or
                    payload.get("current") != subject["public_id"] or
                    not isinstance(payload.get("last"), list) or len(payload["last"]) != 4):
                raise ValueError("wrong cursor scope")
            last = payload["last"]
            if (type(last[0]) is not int or type(last[1]) is not int or
                    type(last[2]) is not int or not isinstance(last[3], str)):
                raise ValueError("wrong cursor key")
            return tuple(payload["last"])
        except (binascii.Error, UnicodeError, ValueError, TypeError, KeyError):
            raise Rejected(422, "VALIDATION_FAILED") from None

    def list_sessions(self, request, *, now, limit=20, cursor=None):
        def run():
            if type(limit) is not int or not 1 <= limit <= 50:
                raise Rejected(422, "VALIDATION_FAILED")
            conn = connect(self.path)
            try:
                subject = self._actor(conn, request, now)
                last = self._read_cursor(cursor, subject) if cursor else None
                rows = conn.execute(
                    "SELECT public_id,created_at,expires_at FROM sessions "
                    "WHERE actor_id=? AND revoked=0 AND expires_at>? AND auth_epoch=?",
                    (subject["actor_id"], now, subject["auth_epoch"]),
                ).fetchall()
                rows = sorted(rows, key=lambda row: self._sort_key(row, subject["public_id"]))
                if last is not None:
                    rows = [row for row in rows if self._sort_key(row, subject["public_id"]) > last]
                page = rows[:limit]
                next_cursor = None
                if len(rows) > limit:
                    next_cursor = self._cursor({
                        "actor": _hash(subject["actor_id"]), "epoch": subject["auth_epoch"],
                        "current": subject["public_id"],
                        "last": self._sort_key(page[-1], subject["public_id"]),
                    })
                return {"items": [{
                    "session_id": row["public_id"],
                    "is_current": row["public_id"] == subject["public_id"],
                    "created_at": _timestamp(row["created_at"]),
                    "expires_at": _timestamp(row["expires_at"]),
                    "display_label": "当前会话" if row["public_id"] == subject["public_id"]
                                     else "其他浏览器会话",
                } for row in page], "next_cursor": next_cursor}
            finally:
                conn.close()
        return self._result(run)

    def _replay(self, conn, subject, action, key, digest):
        row = conn.execute("SELECT request_hash,response_json FROM idempotency "
                           "WHERE actor_id=? AND action=? AND key=?",
                           (subject["actor_id"], action, key)).fetchone()
        if row and row["request_hash"] != digest:
            raise Rejected(409, "IDEMPOTENCY_KEY_REUSED")
        return json.loads(row["response_json"]) if row else None

    def _record(self, conn, subject, action, key, digest, body):
        conn.execute("INSERT INTO idempotency VALUES (?,?,?,?,?)",
                     (subject["actor_id"], action, key, digest,
                      json.dumps(body, sort_keys=True)))

    def revoke_one(self, request, session_id, *, now):
        def run():
            if not isinstance(session_id, str) or not PUBLIC_ID.fullmatch(session_id):
                raise Rejected(422, "VALIDATION_FAILED")
            with write_transaction(self.path) as conn:
                subject = self._actor(conn, request, now)
                self._write_guard(request, subject)
                target = conn.execute("SELECT public_id,revoked FROM sessions "
                                      "WHERE actor_id=? AND public_id=?",
                                      (subject["actor_id"], session_id)).fetchone()
                if not target:
                    raise Rejected(404, "RESOURCE_NOT_FOUND")
                if target["public_id"] == subject["public_id"]:
                    raise Rejected(409, "SESSION_CURRENT_USE_LOGOUT")
                digest = _hash("one:" + session_id)
                replay = self._replay(conn, subject, "auth.sessions.revoke_one",
                                      request.idempotency_key, digest)
                if replay is not None:
                    return replay
                if not target["revoked"]:
                    conn.execute("UPDATE sessions SET revoked=1 WHERE public_id=?",
                                 (session_id,))
                    conn.execute("INSERT INTO audit(actor_id,action,target_public_id) VALUES (?,?,?)",
                                 (subject["actor_id"], "auth.sessions.revoke_one", session_id))
                body = {"revoked": True, "current_session_active": True}
                self._record(conn, subject, "auth.sessions.revoke_one",
                             request.idempotency_key, digest, body)
                return body
        return self._result(run)

    def revoke_others(self, request, *, now):
        def run():
            with write_transaction(self.path) as conn:
                subject = self._actor(conn, request, now)
                self._write_guard(request, subject)
                action = "auth.sessions.revoke_others"
                digest = _hash("all-other:" + subject["public_id"])
                replay = self._replay(conn, subject, action, request.idempotency_key, digest)
                if replay is not None:
                    return replay
                targets = conn.execute(
                    "SELECT public_id FROM sessions WHERE actor_id=? AND public_id<>? "
                    "AND revoked=0 AND expires_at>? AND auth_epoch=?",
                    (subject["actor_id"], subject["public_id"], now, subject["auth_epoch"]),
                ).fetchall()
                for target in targets:
                    conn.execute("UPDATE sessions SET revoked=1 WHERE public_id=?",
                                 (target["public_id"],))
                    conn.execute("INSERT INTO audit(actor_id,action,target_public_id) VALUES (?,?,?)",
                                 (subject["actor_id"], action, target["public_id"]))
                body = {"completed": True, "current_session_active": True}
                self._record(conn, subject, action, request.idempotency_key, digest, body)
                return body
        return self._result(run)
