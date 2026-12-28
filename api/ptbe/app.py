import hashlib
import hmac
import json
import os
import secrets
import subprocess
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.openapi.utils import get_openapi

from .contracts import Decision, ProposalCreate, Transition
from .api_models import (ActivateRequest, ActivationView, HealthView, LoginRequest,
                         LogoutView, MeView, ProposalView, ResendActivationRequest,
                         ResendActivationView)
from .db import Database
from .domain import can_read, content_hash, has_role, new_id, now, valid_until
from .read_api import register_read_routes
from .ops_api import register_ops_routes
from .source_use_read_api import register_source_use_read_routes
from .passwords import DUMMY_HASH, verify_password
from .email_activation import ActivationRejected, CaptureMailSink, activate_account, resend_activation
from .export_api import register_export_routes
from .personal_tree_api import register_personal_tree_routes
from .share_api import register_share_routes


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, current_revision_id=None):
        self.status = status
        self.code = code
        self.message = message
        self.current_revision_id = current_revision_id


def request_hash(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def same_origin(request: Request, origin: str) -> bool:
    try:
        parsed = urlsplit(origin)
        scheme = request.headers.get("X-Forwarded-Proto", request.url.scheme)
        return (
            parsed.scheme in ("http", "https") and parsed.scheme == scheme and
            bool(parsed.hostname) and parsed.netloc == request.headers.get("host") and
            not parsed.username and not parsed.password and
            not parsed.path and not parsed.query and not parsed.fragment
        )
    except ValueError:
        return False


def check_idempotency(conn, actor_id, action, key, digest):
    row = conn.execute("SELECT request_hash, response_json FROM idempotency WHERE actor_id=? AND action=? AND key=?",
                       (actor_id, action, key)).fetchone()
    if row:
        if row["request_hash"] != digest:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "幂等键已用于其他请求")
        return json.loads(row["response_json"])
    return None


def save_idempotency(conn, actor_id, action, key, digest, response):
    conn.execute("INSERT INTO idempotency VALUES (?, ?, ?, ?, ?)",
                 (actor_id, action, key, digest, json.dumps(response, ensure_ascii=False)))


def proposal_response(row):
    return {"proposal_id": row["id"], "concept_id": row["concept_id"],
            "state": row["state"], "revision_id": row["revision_id"],
            "content_hash": row["content_hash"],
            "published_revision_id": row["published_revision_id"]}


def create_app(database_path=None, allow_synthetic_auth=False, mail_capture_path=None,
               smtp_settings_factory=None, alert_factory=None):
    database = Database(database_path or os.environ.get("PTBE_DATABASE_URL") or
                        os.environ.get("PTBE_DATABASE", "./.local/ptbe.sqlite3"),
                        mode=os.environ.get("PTBE_DATABASE_MODE", "migrate"))
    app = FastAPI(title="PT2.0 BE W1 API", version="1.0.0", openapi_url="/api/v1/openapi.json")
    app.state.database = database
    revocation_ledger = None
    if os.environ.get("PTBE_E4_REVOCATION_LEDGER"):
        from .e4_revocation import RevocationLedger
        revocation_ledger = RevocationLedger(
            os.environ["PTBE_E4_REVOCATION_LEDGER"],
            os.environ.get("PTBE_E4_REVOCATION_REALM"),
            int(os.environ.get("PTBE_E4_REVOCATION_MIN_REVISION", "-1")))
    session_candidate_enabled = (os.environ.get("PTBE_R01B_SESSIONS_CANDIDATE") == "1" and
                                 os.environ.get("APP_ENV", "").lower() != "production")
    capture_path = mail_capture_path or os.environ.get("PTBE_MAIL_CAPTURE")
    mail_sink = (CaptureMailSink(capture_path) if capture_path and
                 os.environ.get("APP_ENV", "").lower() != "production" else None)
    h01_delivery_enabled = (os.environ.get("PTBE_H01_DELIVERY_CANDIDATE") == "1" and
                            os.environ.get("APP_ENV", "").lower() in ("test", "development"))
    if h01_delivery_enabled:
        from .h01_delivery_candidate import LocalOaepEnvelope
        h01_envelope = LocalOaepEnvelope(os.environ["PTBE_H01_PUBLIC_KEY"],
                                         os.environ["PTBE_H01_PRIVATE_KEY"])

    @app.middleware("http")
    async def disable_api_cache(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/") and not request.url.path.endswith("/openapi.json"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        error = {"code": exc.code, "message": exc.message,
                 "request_id": request.headers.get("X-Request-Id") or new_id(),
                 "details": {}, "retryable": exc.status in (409, 503)}
        if exc.current_revision_id:
            error["current_revision_id"] = exc.current_revision_id
        return JSONResponse({"error": error}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        details = [{"location": [str(item) for item in error["loc"]], "type": error["type"]}
                   for error in exc.errors()]
        return JSONResponse({"error": {"code": "VALIDATION_FAILED", "message": "请求格式无效",
                                       "request_id": request.headers.get("X-Request-Id") or new_id(),
                                       "details": {"fields": details}, "retryable": False}}, status_code=422)

    def actor(request: Request):
        with database.connection() as conn:
            row = None
            authorization = request.headers.get("Authorization", "")
            if allow_synthetic_auth and authorization.startswith("Bearer "):
                token_hash = hashlib.sha256(authorization[7:].encode()).hexdigest()
                row = conn.execute("SELECT a.* FROM actors a JOIN tokens t ON t.actor_id=a.id "
                                   "LEFT JOIN accounts ac ON ac.actor_id=a.id "
                                   "WHERE t.token_hash=? AND t.revoked=0 AND a.active=1 "
                                   "AND (ac.actor_id IS NULL OR ac.email_verified_at IS NOT NULL)",
                                   (token_hash,)).fetchone()
                if row:
                    if revocation_ledger is not None:
                        raise ApiError(503, "AUTHORITY_UNAVAILABLE", "此认证入口未纳入恢复校验")
                    return {**dict(row), "_auth_method": "synthetic_bearer"}
            session_id = request.cookies.get("pt_session")
            if session_id:
                session_hash = hashlib.sha256(session_id.encode()).hexdigest()
                row = conn.execute("SELECT a.*,s.csrf_hash,s.expires_at,s.auth_epoch AS session_epoch "
                                   "FROM actors a JOIN accounts ac ON ac.actor_id=a.id "
                                   "JOIN sessions s ON s.actor_id=a.id "
                                   "WHERE s.session_hash=? AND s.revoked=0 AND a.active=1 "
                                   "AND ac.email_verified_at IS NOT NULL",
                                   (session_hash,)).fetchone()
                if row and valid_until(row["expires_at"]) and row["auth_epoch"] == row["session_epoch"]:
                    if revocation_ledger is not None:
                        try:
                            allowed = revocation_ledger.allows(session_hash, row["id"])
                        except Exception as exc:
                            raise ApiError(503, "AUTHORITY_UNAVAILABLE", "撤权依据不可用") from exc
                        if not allowed:
                            raise ApiError(401, "AUTH_REQUIRED", "需要登录")
                    return {**dict(row), "_auth_method": "cookie"}
            if not row:
                raise ApiError(401, "AUTH_REQUIRED", "需要登录")
            raise ApiError(401, "AUTH_REQUIRED", "需要登录")

    def verify_csrf(request: Request, subject):
        if subject["_auth_method"] == "cookie":
            csrf_token = request.headers.get("X-CSRF-Token", "")
            cookie_token = request.cookies.get("pt_csrf", "")
            supplied = hashlib.sha256(csrf_token.encode()).hexdigest()
            if (not csrf_token or not cookie_token or
                    not hmac.compare_digest(csrf_token, cookie_token) or
                    not hmac.compare_digest(supplied, subject["csrf_hash"])):
                raise ApiError(403, "CSRF_REQUIRED", "请求校验失败")

    def key(request: Request, value: str = Header(alias="Idempotency-Key"),
            csrf_token: str = Header(default="", alias="X-CSRF-Token"), subject=Depends(actor)):
        if not value or len(value) > 200:
            raise ApiError(422, "VALIDATION_FAILED", "无效的幂等键")
        verify_csrf(request, subject)
        return value

    def load_proposal(conn, proposal_id, *, for_decision=False):
        query = "SELECT * FROM proposals WHERE id=?"
        if for_decision and database.postgres:
            query += " FOR NO KEY UPDATE"
        row = conn.execute(query, (proposal_id,)).fetchone()
        if not row:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return row

    def current(row, expected):
        if row["revision_id"] != expected:
            raise ApiError(409, "REVISION_CONFLICT", "提案已更新", row["revision_id"])

    def audit(conn, actor_id, action, target_id, result):
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                     (actor_id, action, target_id, result, now()))

    @app.get("/api/v1/health", response_model=HealthView)
    def health():
        with database.connection() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok"}

    def me_payload(subject):
        with database.connection() as conn:
            qualifications = [dict(r) for r in conn.execute(
                "SELECT domain_code, level, expires_at FROM qualifications WHERE actor_id=?", (subject["id"],))
                if valid_until(r["expires_at"])]
            roles = [dict(r) for r in conn.execute(
                "SELECT role, domain_code, expires_at FROM role_grants WHERE actor_id=?", (subject["id"],))
                if valid_until(r["expires_at"])]
        capabilities = ["read_world"]
        if any(item["role"] == "professional_reviewer" for item in roles):
            capabilities.append("professional_review")
        if any(item["role"] == "knowledge_admin" for item in roles):
            capabilities.append("admin_review")
        if any(item["role"] == "knowledge_editor" for item in roles):
            capabilities.append("kb_candidate_edit")
        return {"account": {"id": subject["id"], "status": "active",
                            "read_level": f"L{subject['read_level']}",
                            "domain_qualifications": [f"{item['domain_code']}:L{item['level']}" for item in qualifications],
                            "capabilities": capabilities, "auth_epoch": subject["auth_epoch"]}}

    @app.get("/api/v1/me", response_model=MeView)
    def me(response: Response, subject=Depends(actor)):
        response.headers["Cache-Control"] = "no-store"
        return me_payload(subject)

    def require_same_origin(request):
        origin = request.headers.get("Origin")
        if (request.headers.get("Sec-Fetch-Site") == "cross-site" or
                (origin and not same_origin(request, origin))):
            raise ApiError(403, "CSRF_REQUIRED", "请求校验失败")

    if os.environ.get("PTBE_RECOVERY_CANDIDATE") == "1":
        from .recovery_api import register_recovery_routes
        register_recovery_routes(app, database, mail_sink, require_same_origin, ApiError,
                                 revocation_ledger)

    @app.post("/api/v1/auth/activate", response_model=ActivationView)
    def activate(payload: ActivateRequest, request: Request):
        require_same_origin(request)
        try:
            activate_account(database, payload.email, payload.challenge, payload.password)
        except ActivationRejected as exc:
            raise ApiError(401, "ACTIVATION_INVALID", "激活凭证无效或已过期") from exc
        return {"activated": True}

    @app.post("/api/v1/auth/resend-activation", response_model=ResendActivationView, status_code=202)
    def resend(payload: ResendActivationRequest, request: Request):
        require_same_origin(request)
        if h01_delivery_enabled:
            from .h01_delivery_candidate import request_resend
            try:
                request_resend(database, payload.email, h01_envelope)
            except ActivationRejected as exc:
                if str(exc) != "invalid_email":
                    raise ApiError(503, "MAIL_CAPTURE_UNAVAILABLE", "激活邮件暂不可用") from exc
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                raise ApiError(503, "MAIL_CAPTURE_UNAVAILABLE", "激活邮件暂不可用") from exc
            return {"accepted": True}
        if mail_sink is None:
            raise ApiError(503, "MAIL_CAPTURE_UNAVAILABLE", "激活邮件暂不可用")
        try:
            resend_activation(database, payload.email, mail_sink)
        except ActivationRejected as exc:
            if str(exc) != "invalid_email":
                raise ApiError(503, "MAIL_CAPTURE_UNAVAILABLE", "激活邮件暂不可用") from exc
        except OSError as exc:
            raise ApiError(503, "MAIL_CAPTURE_UNAVAILABLE", "激活邮件暂不可用") from exc
        return {"accepted": True}

    @app.post("/api/v1/auth/login", response_model=MeView)
    def login(payload: LoginRequest, request: Request, response: Response):
        require_same_origin(request)
        email = payload.email.strip().casefold()
        instant = datetime.now(timezone.utc)
        instant_text = instant.isoformat().replace("+00:00", "Z")
        blocked = False
        with database.transaction() as conn:
            failure = conn.execute("SELECT * FROM login_failures WHERE email=?", (email,)).fetchone()
            if failure and failure["blocked_until"] and valid_until(failure["blocked_until"]):
                blocked = True
            else:
                if failure and datetime.fromisoformat(failure["window_started_at"].replace("Z", "+00:00")) > instant - timedelta(minutes=15):
                    attempts, window_start = failure["attempts"] + 1, failure["window_started_at"]
                else:
                    attempts, window_start = 1, instant_text
                blocked_until = ((instant + timedelta(minutes=15)).isoformat().replace("+00:00", "Z")
                                 if attempts > 5 else None)
                conn.execute("INSERT INTO login_failures(email,attempts,window_started_at,blocked_until) "
                             "VALUES (?,?,?,?) ON CONFLICT(email) DO UPDATE SET attempts=excluded.attempts,"
                             "window_started_at=excluded.window_started_at,blocked_until=excluded.blocked_until",
                             (email, attempts, window_start, blocked_until))
                blocked = attempts > 5
        if blocked:
            raise ApiError(429, "RATE_LIMITED", "请稍后重试")
        with database.connection() as conn:
            account = conn.execute("SELECT a.*, ac.password_hash,ac.email_verified_at FROM accounts ac "
                                   "JOIN actors a ON a.id=ac.actor_id WHERE ac.email=?", (email,)).fetchone()
        valid = verify_password(payload.password, account["password_hash"] if account else DUMMY_HASH)
        if not valid or not account or not account["active"] or not account["email_verified_at"]:
            raise ApiError(401, "INVALID_CREDENTIALS", "账号或密码无效")
        session_id, csrf_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expiry = (instant + timedelta(hours=12)).isoformat().replace("+00:00", "Z")
        with database.transaction() as conn:
            if session_candidate_enabled:
                from .session_candidate_storage import lock_actor_sessions
                lock_actor_sessions(conn, database, account["id"])
            current = conn.execute("SELECT a.active,a.auth_epoch,ac.email_verified_at FROM actors a "
                                   "JOIN accounts ac ON ac.actor_id=a.id WHERE a.id=?",
                                   (account["id"],)).fetchone()
            if not current or not current["active"] or not current["email_verified_at"]:
                raise ApiError(401, "INVALID_CREDENTIALS", "账号或密码无效")
            previous = request.cookies.get("pt_session")
            if previous:
                if revocation_ledger is not None:
                    try:
                        revocation_ledger.revoke(hashlib.sha256(previous.encode()).hexdigest())
                    except Exception as exc:
                        raise ApiError(503, "AUTHORITY_UNAVAILABLE", "撤权依据不可用") from exc
                conn.execute("UPDATE sessions SET revoked=1 WHERE session_hash=?",
                             (hashlib.sha256(previous.encode()).hexdigest(),))
            conn.execute("INSERT INTO sessions(session_hash,actor_id,csrf_hash,expires_at,revoked,"
                         "auth_epoch,public_id,created_at) VALUES (?,?,?,?,0,?,?,?)",
                         (hashlib.sha256(session_id.encode()).hexdigest(), account["id"],
                          hashlib.sha256(csrf_token.encode()).hexdigest(), expiry,
                          current["auth_epoch"], secrets.token_urlsafe(16), instant_text))
            conn.execute("DELETE FROM login_failures WHERE email=?", (email,))
            audit(conn, account["id"], "auth.login", account["id"], "success")
        if revocation_ledger is not None:
            try:
                revocation_ledger.register(hashlib.sha256(session_id.encode()).hexdigest(), account["id"])
            except Exception as exc:
                raise ApiError(503, "AUTHORITY_UNAVAILABLE", "撤权依据不可用") from exc
        secure = os.environ.get("APP_ENV", "").lower() == "production" or os.environ.get("PTBE_COOKIE_SECURE") == "1"
        response.set_cookie("pt_session", session_id, max_age=43200, httponly=True,
                            secure=secure, samesite="lax", path="/")
        response.set_cookie("pt_csrf", csrf_token, max_age=43200, httponly=False,
                            secure=secure, samesite="lax", path="/")
        response.headers["Cache-Control"] = "no-store"
        return me_payload(dict(account))

    @app.post("/api/v1/auth/logout", response_model=LogoutView)
    def logout(request: Request, response: Response,
               csrf_token: str = Header(default="", alias="X-CSRF-Token"), subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        require_same_origin(request)
        verify_csrf(request, subject)
        session_id = request.cookies.get("pt_session")
        if revocation_ledger is not None:
            try:
                revocation_ledger.revoke(hashlib.sha256(session_id.encode()).hexdigest())
            except Exception as exc:
                raise ApiError(503, "AUTHORITY_UNAVAILABLE", "撤权依据不可用") from exc
        with database.transaction() as conn:
            if session_candidate_enabled:
                from .session_candidate_storage import lock_actor_sessions
                lock_actor_sessions(conn, database, subject["id"])
            conn.execute("UPDATE sessions SET revoked=1 WHERE session_hash=?",
                         (hashlib.sha256(session_id.encode()).hexdigest(),))
            audit(conn, subject["id"], "auth.logout", subject["id"], "success")
        response.delete_cookie("pt_session", path="/")
        response.delete_cookie("pt_csrf", path="/")
        response.headers["Cache-Control"] = "no-store"
        return {"logged_out": True}

    if session_candidate_enabled:
        from .session_017 import verify_session_cutover
        if not verify_session_cutover(database):
            raise RuntimeError("R01b session cutover guard missing")
        from .session_api_candidate import register_session_candidate_routes
        register_session_candidate_routes(app, database, actor, verify_csrf,
                                          require_same_origin, ApiError, revocation_ledger)

    if h01_delivery_enabled and os.environ.get("PTBE_H01_INVITE_HTTP_CANDIDATE") == "1":
        from .h01_invite_http_candidate import register_h01_invite_candidate
        register_h01_invite_candidate(app, database, h01_envelope, actor, verify_csrf,
                                      require_same_origin, ApiError)

    register_read_routes(app, database, actor, ApiError)
    register_ops_routes(app, database, actor, verify_csrf, require_same_origin, ApiError)
    if (smtp_settings_factory is not None and
            os.environ.get("PTBE_SMTP_SETTINGS_CANDIDATE") == "1" and
            os.environ.get("APP_ENV", "").lower() in ("test", "development")):
        from .smtp_settings_api_candidate import register_smtp_settings_routes
        register_smtp_settings_routes(app, smtp_settings_factory(database), actor,
                                      verify_csrf, require_same_origin, ApiError)
    if (alert_factory is not None and os.environ.get("PTBE_E4_ADMIN_ALERT") == "1" and
            os.environ.get("APP_ENV", "").lower() in ("test", "development")):
        from .e4_alert_api import register_alert_routes
        register_alert_routes(app, alert_factory(database), actor, verify_csrf,
                              require_same_origin, ApiError)
    if os.environ.get("PTBE_SOURCE_READ_CANDIDATE") == "1":
        register_source_use_read_routes(app, database, actor, ApiError)
    if (os.environ.get("PTBE_G01_WRITE_CANDIDATE") == "1" and
            os.environ.get("PTBE_SOURCE_READ_CANDIDATE") == "1" and
            os.environ.get("PTBE_G01_READWRITE_CANDIDATE") == "1" and
            os.environ.get("APP_ENV", "").lower() != "production"):
        from .g01_write_api import register_g01_write_routes
        register_g01_write_routes(app, database, actor, verify_csrf, require_same_origin, ApiError)
    register_export_routes(app, database, actor, verify_csrf, ApiError)
    register_personal_tree_routes(app, database, actor, verify_csrf, ApiError)
    register_share_routes(app, database, actor, verify_csrf, ApiError)

    @app.post("/api/v1/proposals", status_code=201, response_model=ProposalView)
    def create_proposal(payload: ProposalCreate, subject=Depends(actor), idem=Depends(key)):
        action = "proposal.create"
        digest = request_hash(payload.model_dump())
        with database.transaction() as conn:
            duplicate = check_idempotency(conn, subject["id"], action, idem, digest)
            if duplicate:
                return duplicate
            concept = conn.execute("SELECT * FROM concepts WHERE id=?", (payload.concept_id,)).fetchone()
            if not concept or not can_read(conn, subject, concept):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            if concept["published_revision_id"] != payload.expected_revision_id:
                raise ApiError(409, "BASE_CONFLICT", "公共修订已更新", concept["published_revision_id"])
            proposal_id, revision_id = new_id(), new_id()
            conn.execute("INSERT INTO proposals(id,concept_id,author_id,domain_code,base_revision_id,"
                         "title,body,evidence_refs_json,content_hash,state,revision_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (proposal_id, payload.concept_id, subject["id"], concept["domain_code"],
                          payload.expected_revision_id, payload.title, payload.body,
                          json.dumps(payload.evidence_refs),
                          content_hash(payload.title, payload.body), "draft", revision_id))
            response = proposal_response(load_proposal(conn, proposal_id))
            audit(conn, subject["id"], action, proposal_id, "created")
            save_idempotency(conn, subject["id"], action, idem, digest, response)
            return response

    @app.get("/api/v1/proposals/{proposal_id}", response_model=ProposalView)
    def get_proposal(proposal_id: str, subject=Depends(actor)):
        with database.connection() as conn:
            row = load_proposal(conn, proposal_id)
            if not (row["author_id"] == subject["id"] or
                    has_role(conn, subject["id"], "professional_reviewer", row["domain_code"]) or
                    has_role(conn, subject["id"], "knowledge_admin", "*")):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            return proposal_response(row)

    def transition(proposal_id, expected, subject, idem, action, allowed, target, guard=None):
        digest = request_hash({"proposal_id": proposal_id, "expected_revision_id": expected,
                               "target": target})
        with database.transaction() as conn:
            duplicate = check_idempotency(conn, subject["id"], action, idem, digest)
            if duplicate:
                return duplicate
            row = load_proposal(conn, proposal_id)
            if row["author_id"] != subject["id"]:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            current(row, expected)
            if row["state"] != allowed:
                raise ApiError(409, "PROPOSAL_STATE_INVALID", "提案状态不允许此操作")
            if guard:
                guard(conn, row)
            conn.execute("UPDATE proposals SET state=?, revision_id=? WHERE id=?",
                         (target, new_id(), proposal_id))
            response = proposal_response(load_proposal(conn, proposal_id))
            audit(conn, subject["id"], action, proposal_id, target)
            save_idempotency(conn, subject["id"], action, idem, digest, response)
            return response

    @app.post("/api/v1/proposals/{proposal_id}/submit", response_model=ProposalView)
    def submit(proposal_id: str, payload: Transition, subject=Depends(actor), idem=Depends(key)):
        def guard(conn, row):
            concept = conn.execute("SELECT published_revision_id FROM concepts WHERE id=?",
                                   (row["concept_id"],)).fetchone()
            if concept["published_revision_id"] != row["base_revision_id"]:
                raise ApiError(409, "BASE_CONFLICT", "公共修订已更新", concept["published_revision_id"])
        return transition(proposal_id, payload.expected_revision_id, subject, idem,
                          "proposal.submit", "draft", "pending_professional", guard)

    @app.post("/api/v1/proposals/{proposal_id}/reviews", response_model=ProposalView)
    def professional_review(proposal_id: str, payload: Decision, subject=Depends(actor), idem=Depends(key)):
        action, digest = "proposal.professional_review", request_hash({"proposal_id": proposal_id, **payload.model_dump()})
        with database.transaction() as conn:
            row = load_proposal(conn, proposal_id, for_decision=True)
            duplicate = check_idempotency(conn, subject["id"], action, idem, digest)
            if duplicate:
                return duplicate
            current(row, payload.expected_revision_id)
            if row["state"] != "pending_professional":
                raise ApiError(409, "PROPOSAL_STATE_INVALID", "提案状态不允许专业审查")
            qualification = conn.execute("SELECT level,expires_at FROM qualifications WHERE actor_id=? AND domain_code=?",
                                         (subject["id"], row["domain_code"])).fetchone()
            if (subject["id"] == row["author_id"] or
                not has_role(conn, subject["id"], "professional_reviewer", row["domain_code"]) or
                not qualification or qualification["level"] < 3 or
                not valid_until(qualification["expires_at"])):
                raise ApiError(403, "REVIEWER_INELIGIBLE", "无有效领域审查资格")
            state = "pending_admin" if payload.decision == "approve" else "rejected"
            conn.execute("UPDATE proposals SET state=?, revision_id=?,professional_reviewer_id=?,"
                         "professional_hash=? WHERE id=?",
                         (state, new_id(), subject["id"], row["content_hash"], proposal_id))
            conn.execute("INSERT INTO review_decisions VALUES (?,?,?,?,?,?,?,?,?)",
                         (new_id(), proposal_id, subject["id"], "professional", payload.decision,
                          payload.reason, json.dumps(payload.evidence_refs), row["content_hash"], now()))
            response = proposal_response(load_proposal(conn, proposal_id))
            audit(conn, subject["id"], action, proposal_id, payload.decision)
            save_idempotency(conn, subject["id"], action, idem, digest, response)
            return response

    @app.post("/api/v1/proposals/{proposal_id}/admin-decision", response_model=ProposalView)
    def admin_decision(proposal_id: str, payload: Decision, subject=Depends(actor), idem=Depends(key)):
        action, digest = "proposal.admin_decision", request_hash({"proposal_id": proposal_id, **payload.model_dump()})
        with database.transaction() as conn:
            row = load_proposal(conn, proposal_id, for_decision=True)
            duplicate = check_idempotency(conn, subject["id"], action, idem, digest)
            if duplicate:
                return duplicate
            current(row, payload.expected_revision_id)
            if row["state"] != "pending_admin" or not row["professional_hash"]:
                raise ApiError(409, "REVIEW_INCOMPLETE", "专业审查尚未完成")
            if (subject["id"] in (row["author_id"], row["professional_reviewer_id"]) or
                    not has_role(conn, subject["id"], "knowledge_admin", "*")):
                raise ApiError(403, "REVIEWER_INELIGIBLE", "无有效管理员复审资格")
            state = "ready_to_publish" if payload.decision == "approve" else "rejected"
            conn.execute("UPDATE proposals SET state=?,revision_id=?,admin_reviewer_id=?,admin_hash=? WHERE id=?",
                         (state, new_id(), subject["id"], row["content_hash"], proposal_id))
            conn.execute("INSERT INTO review_decisions VALUES (?,?,?,?,?,?,?,?,?)",
                         (new_id(), proposal_id, subject["id"], "admin", payload.decision,
                          payload.reason, json.dumps(payload.evidence_refs), row["content_hash"], now()))
            response = proposal_response(load_proposal(conn, proposal_id))
            audit(conn, subject["id"], action, proposal_id, payload.decision)
            save_idempotency(conn, subject["id"], action, idem, digest, response)
            return response

    @app.post("/api/v1/proposals/{proposal_id}/publish", response_model=ProposalView)
    def publish(proposal_id: str, payload: Transition, subject=Depends(actor), idem=Depends(key)):
        action, digest = "proposal.publish", request_hash({"proposal_id": proposal_id, **payload.model_dump()})
        with database.transaction() as conn:
            if database.postgres:
                # A simultaneous retry must see the first transaction's recorded response.
                conn.execute("SELECT pg_advisory_xact_lock(20261228, hashtext(?))",
                             (json.dumps([subject["id"], action, idem]),))
            duplicate = check_idempotency(conn, subject["id"], action, idem, digest)
            if duplicate:
                return duplicate
            row = load_proposal(conn, proposal_id)
            current(row, payload.expected_revision_id)
            if row["state"] != "ready_to_publish" or not row["professional_hash"] or not row["admin_hash"]:
                raise ApiError(409, "REVIEW_INCOMPLETE", "双审尚未完成")
            if (subject["id"] != row["admin_reviewer_id"] or
                not has_role(conn, subject["id"], "knowledge_admin", "*") or
                not has_role(conn, row["professional_reviewer_id"], "professional_reviewer", row["domain_code"])):
                raise ApiError(403, "REVIEWER_INELIGIBLE", "发布资格已失效")
            qualification = conn.execute("SELECT level,expires_at FROM qualifications WHERE actor_id=? AND domain_code=?",
                                         (row["professional_reviewer_id"], row["domain_code"])).fetchone()
            if not qualification or qualification["level"] < 3 or not valid_until(qualification["expires_at"]):
                raise ApiError(403, "REVIEWER_INELIGIBLE", "专业资质已失效")
            if row["content_hash"] != row["professional_hash"] or row["content_hash"] != row["admin_hash"]:
                raise ApiError(409, "REVIEW_INCOMPLETE", "批准内容已改变")
            # Serialize publishers at the public head before checking their reviewed base.
            head_query = "SELECT published_revision_id FROM concepts WHERE id=?"
            if database.postgres:
                head_query += " FOR NO KEY UPDATE"
            concept = conn.execute(head_query, (row["concept_id"],)).fetchone()
            if concept["published_revision_id"] != row["base_revision_id"]:
                raise ApiError(409, "BASE_CONFLICT", "公共修订已更新", concept["published_revision_id"])
            revision_id = new_id()
            conn.execute("INSERT INTO revisions(id,concept_id,base_revision_id,title,summary,body,content_hash,created_at) "
                         "VALUES (?,?,?,?,?,?,?,?)",
                         (revision_id, row["concept_id"], row["base_revision_id"],
                          row["title"], row["title"], row["body"], row["content_hash"], now()))
            conn.execute("UPDATE concepts SET published_revision_id=? WHERE id=?",
                         (revision_id, row["concept_id"]))
            conn.execute("UPDATE proposals SET state='published',revision_id=?,published_revision_id=? WHERE id=?",
                         (new_id(), revision_id, proposal_id))
            event_id = new_id()
            conn.execute("INSERT INTO outbox VALUES (?,?,?,?,?)",
                         (event_id, "concept.published", row["concept_id"],
                          json.dumps({"revision_id": revision_id}), now()))
            response = proposal_response(load_proposal(conn, proposal_id))
            audit(conn, subject["id"], action, proposal_id, "published")
            save_idempotency(conn, subject["id"], action, idem, digest, response)
            return response

    def openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
        schema.setdefault("components", {}).setdefault("schemas", {})["ApiError"] = {
            "type": "object", "required": ["error"], "properties": {"error": {
                "type": "object", "required": ["code", "message", "request_id", "details", "retryable"],
                "properties": {"code": {"type": "string"}, "message": {"type": "string"},
                               "request_id": {"type": "string"}, "details": {"type": "object"},
                               "retryable": {"type": "boolean"},
                               "current_revision_id": {"type": "string"}}}}}
        schema["components"]["securitySchemes"] = {
            "SessionCookie": {"type": "apiKey", "in": "cookie", "name": "pt_session"}}
        for path, methods in schema["paths"].items():
            if path.endswith("/health"):
                continue
            for method, operation in methods.items():
                if method not in ("get", "post", "put", "patch", "delete"):
                    continue
                if not path.endswith(("/auth/login", "/auth/request-recovery", "/auth/complete-recovery")):
                    operation["security"] = [{"SessionCookie": []}]
                responses = operation.setdefault("responses", {})
                for status in (401, 403, 404, 409, 422):
                    responses[str(status)] = {"description": "统一错误体", "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/ApiError"}}}}
        app.openapi_schema = schema
        return schema

    app.openapi = openapi

    return app


app = create_app()
