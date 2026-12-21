"""Feature-gated, local-mail account recovery HTTP candidate."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from .email_activation import normalize_email
from .recovery_service import RecoveryRejected, complete_recovery, request_recovery
from .e4_revocation import RevocationUnavailable


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)


class RecoveryComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    challenge: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=1024)


class RecoveryAccepted(BaseModel):
    accepted: Literal[True]


class RecoveryCompleted(BaseModel):
    recovered: Literal[True]
    requires_login: Literal[True]


def _positive_setting(name, default, maximum):
    try:
        value = int(os.environ.get(name, default))
    except ValueError as exc:
        raise RuntimeError("invalid recovery rate configuration") from exc
    if not 1 <= value <= maximum:
        raise RuntimeError("invalid recovery rate configuration")
    return value


def register_recovery_routes(app, database, mail_sink, require_same_origin, ApiError,
                             revocation_ledger=None):
    secret = os.environ.get("PTBE_RECOVERY_RATE_KEY", "")
    if len(secret.encode()) < 32:
        raise RuntimeError("recovery rate key unavailable")
    window = _positive_setting("PTBE_RECOVERY_RATE_WINDOW_SECONDS", 900, 86400)
    email_limit = _positive_setting("PTBE_RECOVERY_EMAIL_LIMIT", 5, 1000)
    network_limit = _positive_setting("PTBE_RECOVERY_NETWORK_LIMIT", 30, 10000)

    def check_rate(request, email, action):
        peer = request.client.host if request.client else "unknown"
        current = datetime.now(timezone.utc)
        specs = ((f"{action}_email", email, email_limit),
                 (f"{action}_network", peer, network_limit))
        blocked = False
        with database.transaction() as conn:
            for kind, value, limit in specs:
                digest = hmac.new(secret.encode(), f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()
                if database.postgres:
                    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (kind + digest,))
                row = conn.execute("SELECT attempts,window_started_at,blocked_until "
                                   "FROM account_recovery_rate_limits WHERE bucket_kind=? AND bucket_key=?",
                                   (kind, digest)).fetchone()
                start = (datetime.fromisoformat(row["window_started_at"].replace("Z", "+00:00"))
                         if row else current)
                attempts = row["attempts"] + 1 if row and current - start < timedelta(seconds=window) else 1
                if attempts == 1:
                    start = current
                until = current + timedelta(seconds=window) if attempts > limit else None
                if row and row["blocked_until"]:
                    prior = datetime.fromisoformat(row["blocked_until"].replace("Z", "+00:00"))
                    if prior > current:
                        until = max(prior, until) if until else prior
                conn.execute("INSERT INTO account_recovery_rate_limits "
                             "(bucket_kind,bucket_key,attempts,window_started_at,blocked_until) "
                             "VALUES (?,?,?,?,?) ON CONFLICT(bucket_kind,bucket_key) DO UPDATE SET "
                             "attempts=excluded.attempts,window_started_at=excluded.window_started_at,"
                             "blocked_until=excluded.blocked_until",
                             (kind, digest, attempts, start.isoformat(), until.isoformat() if until else None))
                blocked = blocked or until is not None
        if blocked:
            raise ApiError(429, "RATE_LIMITED", "请稍后重试")

    @app.post("/api/v1/auth/request-recovery", status_code=202, response_model=RecoveryAccepted)
    def request_route(payload: RecoveryRequest, request: Request):
        require_same_origin(request)
        try:
            email = normalize_email(payload.email)
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_FAILED", "请求格式无效") from exc
        if mail_sink is None:
            raise ApiError(503, "RECOVERY_UNAVAILABLE", "邮件服务暂不可用")
        check_rate(request, email, "request")
        return request_recovery(database, email, mail_sink)

    @app.post("/api/v1/auth/complete-recovery", response_model=RecoveryCompleted)
    def complete_route(payload: RecoveryComplete, request: Request, response: Response):
        require_same_origin(request)
        try:
            email = normalize_email(payload.email)
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_FAILED", "请求格式无效") from exc
        check_rate(request, email, "complete")
        try:
            result = complete_recovery(database, email, payload.challenge, payload.new_password,
                                       revocation_ledger=revocation_ledger)
        except RevocationUnavailable as exc:
            raise ApiError(503, "AUTHORITY_UNAVAILABLE", "撤权依据不可用") from exc
        except RecoveryRejected as exc:
            raise ApiError(401, "RECOVERY_INVALID", "找回凭证无效或已过期") from exc
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_FAILED", "请求格式无效") from exc
        response.delete_cookie("pt_session", path="/")
        response.delete_cookie("pt_csrf", path="/")
        return result
