"""Opt-in E3 admin routes; no product registration without explicit injection."""

from fastapi import Header, Request
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional

from .smtp_settings_candidate import SettingsRejected


class SaveSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    enabled: bool
    profile: Literal["163", "gmail", "hotmail"]
    sender: str = Field(min_length=3, max_length=254)
    credential_ref_id: Optional[str] = None
    allowlist_ref_id: Optional[str] = None
    authorization_ref_id: Optional[str] = None


class ExpectedRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)


class TestSend(ExpectedRevision):
    recipient: str = Field(min_length=3, max_length=254)


def register_smtp_settings_routes(app, service, actor, verify_csrf,
                                  require_same_origin, ApiError):
    prefix = "/api/v1/ops/smtp-settings"

    def current(request):
        subject = actor(request)
        if subject.get("_auth_method") != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要受控管理员会话")
        return subject["id"]

    def write_guard(request, subject):
        if not request.headers.get("Origin"):
            raise ApiError(403, "CSRF_REQUIRED", "请求校验失败")
        require_same_origin(request)
        verify_csrf(request, subject)

    def translate(operation):
        try:
            return operation()
        except SettingsRejected as exc:
            code = str(exc)
            if code == "feature_disabled":
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在") from exc
            if code == "admin_forbidden":
                raise ApiError(403, "ACCESS_DENIED", "无权管理邮件设置") from exc
            if code in ("revision_conflict", "idempotency_conflict"):
                raise ApiError(409, "STATE_CONFLICT", "设置版本冲突") from exc
            if code == "action_limit_exceeded":
                raise ApiError(429, "RATE_LIMITED", "本次设置的测试次数已达上限") from exc
            if code in ("settings_unavailable", "transport_closed", "reference_unavailable"):
                raise ApiError(503, "SMTP_UNAVAILABLE", "邮件通道不可用") from exc
            if code in ("profile_unavailable", "verification_required"):
                raise ApiError(409, "SMTP_NOT_READY", "邮件通道尚未验证") from exc
            if code == "recipient_forbidden":
                raise ApiError(403, "ACCESS_DENIED", "测试收件地址未获授权") from exc
            raise ApiError(422, "VALIDATION_FAILED", "邮件设置无效") from exc

    @app.get(prefix)
    def get_settings(request: Request):
        actor_id = current(request)
        return translate(lambda: service.get(actor_id))

    @app.put(prefix)
    def save_settings(payload: SaveSettings, request: Request,
                      key: str = Header(alias="Idempotency-Key")):
        subject = actor(request)
        if subject.get("_auth_method") != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要受控管理员会话")
        write_guard(request, subject)
        return translate(lambda: service.put(subject["id"], key=key, **payload.model_dump()))

    @app.post(prefix + "/verify")
    def verify_settings(payload: ExpectedRevision, request: Request,
                        key: str = Header(alias="Idempotency-Key")):
        subject = actor(request)
        if subject.get("_auth_method") != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要受控管理员会话")
        write_guard(request, subject)
        return translate(lambda: service.verify(subject["id"], key=key,
                                                expected_revision=payload.expected_revision))

    @app.post(prefix + "/test")
    def test_settings(payload: TestSend, request: Request,
                      key: str = Header(alias="Idempotency-Key")):
        subject = actor(request)
        if subject.get("_auth_method") != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要受控管理员会话")
        write_guard(request, subject)
        return translate(lambda: service.test_send(subject["id"], key=key,
                                                   expected_revision=payload.expected_revision,
                                                   recipient=payload.recipient))
