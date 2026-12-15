"""Isolated operator-only bridge to the signed-off internal H01 invite service."""

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .email_activation import ActivationRejected
from .h01_delivery_candidate import request_invite_authorized


class InviteAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    read_level: int = Field(ge=1, le=3)


def register_h01_invite_candidate(app, database, envelope, actor, verify_csrf,
                                  require_same_origin, ApiError):
    @app.post("/api/v1/ops/invite-account", status_code=202)
    def invite(payload: InviteAccountRequest, request: Request, subject=Depends(actor)):
        if subject["_auth_method"] != "cookie" or not request.headers.get("Origin"):
            raise ApiError(403, "CSRF_REQUIRED", "请求校验失败")
        require_same_origin(request)
        verify_csrf(request, subject)
        try:
            request_invite_authorized(database, payload.email, envelope,
                                      session_cookie=request.cookies.get("pt_session"),
                                      read_level=payload.read_level)
        except ActivationRejected as exc:
            if str(exc) == "invite_not_authorized":
                raise ApiError(403, "ACCESS_DENIED", "无权邀请账号") from exc
            if str(exc) == "email_already_exists":
                raise ApiError(409, "ACCOUNT_EXISTS", "账号已存在") from exc
            raise ApiError(422, "VALIDATION_FAILED", "请求格式无效") from exc
        return {"accepted": True}
