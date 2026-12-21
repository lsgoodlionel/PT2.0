"""Flagged R01b HTTP candidate. No default route or numbered migration."""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
from typing import Optional

from fastapi import Depends, Header, Query, Request
from pydantic import BaseModel

from .domain import now, valid_until
from .session_candidate_storage import lock_actor_sessions, verify_isolated_session_columns


PUBLIC_ID = re.compile(r"^[A-Za-z0-9_-]{22}$")


class SessionItem(BaseModel):
    session_id: str
    is_current: bool
    created_at: Optional[str]
    expires_at: str
    display_label: str


class SessionPage(BaseModel):
    items: list[SessionItem]
    next_cursor: Optional[str]


class SessionRevoked(BaseModel):
    revoked: bool
    current_session_active: bool


class OtherSessionsRevoked(BaseModel):
    completed: bool
    current_session_active: bool


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def register_session_candidate_routes(app, database, actor, verify_csrf,
                                      require_same_origin, ApiError, revocation_ledger=None):
    verify_isolated_session_columns(database)
    secret = os.environ.get("PTBE_R01B_CURSOR_KEY", "")
    if len(secret) < 32:
        raise RuntimeError("R01b candidate cursor key missing")
    secret = secret.encode()

    def error(status, code, message):
        raise ApiError(status, code, message)

    def revoke_external(session_hash):
        if revocation_ledger is not None:
            try:
                revocation_ledger.revoke(session_hash)
            except Exception as exc:
                raise ApiError(503, "AUTHORITY_UNAVAILABLE", "撤权依据不可用") from exc

    def current_locked(conn, request, actor_id):
        cookie = request.cookies.get("pt_session", "")
        if not cookie:
            error(401, "AUTH_REQUIRED", "需要登录")
        row = conn.execute(
            "SELECT s.session_hash,s.public_id,s.csrf_hash,s.expires_at,"
            "s.auth_epoch AS session_epoch,a.auth_epoch,a.active,ac.email_verified_at "
            "FROM sessions s JOIN actors a ON a.id=s.actor_id "
            "JOIN accounts ac ON ac.actor_id=a.id "
            "WHERE s.session_hash=? AND s.actor_id=? AND s.revoked=0",
            (_hash(cookie), actor_id),
        ).fetchone()
        if (not row or not row["active"] or not row["email_verified_at"] or
                not row["public_id"] or not valid_until(row["expires_at"]) or
                row["session_epoch"] != row["auth_epoch"]):
            error(401, "AUTH_REQUIRED", "需要登录")
        return row

    def guard_write(request, session_row):
        if not request.headers.get("Origin"):
            error(403, "CSRF_REQUIRED", "请求校验失败")
        require_same_origin(request)
        verify_csrf(request, {**dict(session_row), "_auth_method": "cookie"})
        key = request.headers.get("Idempotency-Key", "")
        if not key or len(key) > 200:
            error(422, "VALIDATION_FAILED", "无效的幂等键")
        return key

    def encode_cursor(actor_id, epoch, current_id, kind, created_at, last_id):
        payload = {"actor": _hash(actor_id), "epoch": epoch, "current": current_id,
                   "kind": kind, "created": created_at, "last": last_id}
        encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":"))
                                           .encode()).rstrip(b"=")
        signature = hmac.new(secret, encoded, hashlib.sha256).digest()
        return (encoded + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()

    def decode_cursor(value, actor_id, epoch, current_id):
        if len(value) > 512 or value.count(".") != 1:
            error(422, "VALIDATION_FAILED", "无效的续页位置")
        try:
            encoded, supplied = (part.encode() for part in value.split("."))
            actual = base64.urlsafe_b64decode(supplied + b"=" * (-len(supplied) % 4))
            raw = base64.urlsafe_b64decode(encoded + b"=" * (-len(encoded) % 4))
            if (base64.urlsafe_b64encode(actual).rstrip(b"=") != supplied or
                    base64.urlsafe_b64encode(raw).rstrip(b"=") != encoded or
                    not hmac.compare_digest(actual, hmac.new(secret, encoded, hashlib.sha256).digest())):
                raise ValueError("invalid signature")
            data = json.loads(raw)
            if (data.get("actor") != _hash(actor_id) or data.get("epoch") != epoch or
                    data.get("current") != current_id or data.get("kind") not in ("current", "other") or
                    not isinstance(data.get("last"), str) or
                    (data["kind"] == "other" and not PUBLIC_ID.fullmatch(data["last"])) or
                    (data["kind"] == "other" and data.get("created") is not None and
                     not isinstance(data["created"], str))):
                raise ValueError("wrong cursor scope")
            return data
        except (binascii.Error, UnicodeError, ValueError, TypeError, KeyError):
            error(422, "VALIDATION_FAILED", "无效的续页位置")

    def replay(conn, actor_id, action, key, digest):
        row = conn.execute("SELECT request_hash,response_json FROM idempotency "
                           "WHERE actor_id=? AND action=? AND key=?",
                           (actor_id, action, key)).fetchone()
        if row and row["request_hash"] != digest:
            error(409, "IDEMPOTENCY_KEY_REUSED", "幂等键已用于其他请求")
        return json.loads(row["response_json"]) if row else None

    def record(conn, actor_id, action, key, digest, body):
        conn.execute("INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) "
                     "VALUES (?,?,?,?,?)",
                     (actor_id, action, key, digest, json.dumps(body, ensure_ascii=False)))

    @app.get("/api/v1/auth/sessions", response_model=SessionPage)
    def list_sessions(request: Request, limit: int = Query(default=20, ge=1, le=50),
                      cursor: Optional[str] = None, subject=Depends(actor)):
        with database.connection() as conn:
            current = current_locked(conn, request, subject["id"])
            position = decode_cursor(cursor, subject["id"], current["auth_epoch"],
                                     current["public_id"]) if cursor else None
            items = []
            if position is None:
                items.append({"session_id": current["public_id"], "is_current": True,
                              "created_at": conn.execute("SELECT created_at FROM sessions WHERE session_hash=?",
                                                         (current["session_hash"],)).fetchone()["created_at"],
                              "expires_at": current["expires_at"], "display_label": "当前会话"})
            slots = limit - len(items)
            query = ("SELECT public_id,created_at,expires_at FROM sessions WHERE actor_id=? "
                     "AND session_hash<>? AND revoked=0 AND auth_epoch=? AND expires_at>? ")
            params = [subject["id"], current["session_hash"], current["auth_epoch"], now()]
            if position and position["kind"] == "other":
                if position["created"] is None:
                    query += "AND created_at IS NULL AND public_id>? "
                    params.append(position["last"])
                else:
                    query += ("AND (created_at<? OR created_at IS NULL OR "
                              "(created_at=? AND public_id>?)) ")
                    params.extend((position["created"], position["created"], position["last"]))
            query += ("ORDER BY CASE WHEN created_at IS NULL THEN 1 ELSE 0 END, "
                      "created_at DESC, public_id LIMIT ?")
            params.append(slots + 1)
            others = conn.execute(query, tuple(params)).fetchall()
            for row in others[:slots]:
                items.append({"session_id": row["public_id"], "is_current": False,
                              "created_at": row["created_at"], "expires_at": row["expires_at"],
                              "display_label": "其他浏览器会话"})
            next_cursor = None
            if len(others) > slots:
                last = items[-1]
                next_cursor = encode_cursor(subject["id"], current["auth_epoch"],
                                            current["public_id"],
                                            "current" if last["is_current"] else "other",
                                            last["created_at"], last["session_id"])
            return {"items": items, "next_cursor": next_cursor}

    @app.post("/api/v1/auth/sessions/revoke-others", response_model=OtherSessionsRevoked)
    def revoke_others(request: Request, subject=Depends(actor)):
        with database.transaction() as conn:
            lock_actor_sessions(conn, database, subject["id"])
            current = current_locked(conn, request, subject["id"])
            key = guard_write(request, current)
            action = "auth.sessions.revoke_others"
            digest = _hash("all-other:" + current["public_id"])
            previous = replay(conn, subject["id"], action, key, digest)
            if previous is not None:
                return previous
            targets = conn.execute("SELECT public_id,session_hash FROM sessions WHERE actor_id=? AND session_hash<>? "
                                   "AND revoked=0 AND auth_epoch=? AND expires_at>?",
                                   (subject["id"], current["session_hash"], current["auth_epoch"], now())).fetchall()
            for target in targets:
                revoke_external(target["session_hash"])
                conn.execute("UPDATE sessions SET revoked=1 WHERE public_id=?", (target["public_id"],))
                conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                             (subject["id"], action, target["public_id"], "success", now()))
            body = {"completed": True, "current_session_active": True}
            record(conn, subject["id"], action, key, digest, body)
            return body

    @app.post("/api/v1/auth/sessions/{session_id}/revoke", response_model=SessionRevoked)
    def revoke_one(session_id: str, request: Request, subject=Depends(actor)):
        if not PUBLIC_ID.fullmatch(session_id):
            error(422, "VALIDATION_FAILED", "无效的会话标识")
        with database.transaction() as conn:
            lock_actor_sessions(conn, database, subject["id"])
            current = current_locked(conn, request, subject["id"])
            key = guard_write(request, current)
            target_query = "SELECT public_id,session_hash,revoked FROM sessions WHERE actor_id=? AND public_id=?"
            if database.postgres:
                target_query += " FOR UPDATE"
            target = conn.execute(target_query, (subject["id"], session_id)).fetchone()
            if not target:
                error(404, "RESOURCE_NOT_FOUND", "资源不存在")
            if session_id == current["public_id"]:
                error(409, "SESSION_CURRENT_USE_LOGOUT", "当前会话请使用退出登录")
            action = "auth.sessions.revoke_one"
            digest = _hash("one:" + session_id)
            previous = replay(conn, subject["id"], action, key, digest)
            if previous is not None:
                return previous
            if not target["revoked"]:
                revoke_external(target["session_hash"])
                conn.execute("UPDATE sessions SET revoked=1 WHERE public_id=?", (session_id,))
                conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                             (subject["id"], action, session_id, "success", now()))
            body = {"revoked": True, "current_session_active": True}
            record(conn, subject["id"], action, key, digest, body)
            return body
