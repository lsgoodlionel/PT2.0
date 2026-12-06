"""Operational-only source-use eligibility read endpoint."""
from typing import Optional
import os

from fastapi import Depends, Request
from pydantic import BaseModel

from .source_use_read import SourceUseReadHidden, evaluate_source_use


class SourceUseEligibilityView(BaseModel):
    package_id: str
    source_code: str
    use_code: str
    allowed: bool
    reason_code: str
    source_version_id: Optional[str]
    decision_tip_id: Optional[str]
    publishable: bool


def register_source_use_read_routes(app, database, actor, ApiError):
    strict_review = os.environ.get("PTBE_G01_READWRITE_CANDIDATE") == "1"
    @app.get("/api/v1/ops/kb/packages/{package_id}/sources/{source_code}/uses/{use_code}/eligibility",
             response_model=SourceUseEligibilityView)
    def eligibility(package_id: str, source_code: str, use_code: str,
                    request: Request, subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        try:
            result = evaluate_source_use(database, package_id, source_code,
                                         use_code, subject["id"],
                                         request.cookies.get("pt_session", ""), strict_review)
        except SourceUseReadHidden as exc:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在") from exc
        return {"package_id": package_id, "source_code": source_code,
                "use_code": use_code, "allowed": result.allowed,
                "reason_code": result.reason,
                "source_version_id": result.version_id,
                "decision_tip_id": result.decision_tip_id,
                "publishable": False}
