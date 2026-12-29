"""Operational candidate review endpoints; no publication route."""
import json
import os
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, Header, Request
from pydantic import BaseModel, Field

from .domain import has_role
from .kb_review import (ReviewRejected, _qualified, admin_decision, begin_review,
                        professional_decision, review_status)
from .kb_preview import preview_staged
from .source_use_decisions import SourceUseRejected, decide as decide_source_use


class BeginReviewRequest(BaseModel):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class PackageDecisionRequest(BeginReviewRequest):
    decision: Literal["approve", "reject"]
    reason: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(min_length=1)


class PackageProfessionalRequest(PackageDecisionRequest):
    domain_code: str = Field(min_length=1)


class PackageDecisionView(BaseModel):
    stage: str
    domain_code: str
    actor_id: str
    decision: str


class PackageOpsView(BaseModel):
    package_id: str
    digest_sha256: str
    state: str
    domains: list[str]
    decisions: list[PackageDecisionView]
    publications: int


class PackageOpsPage(BaseModel):
    items: list[PackageOpsView]
    next_cursor: Optional[str] = None


class PreviewChangeSet(BaseModel):
    added: list[str]
    updated: list[str]
    archived: list[str]
    unchanged: list[str]


class SourceLicenseAssessment(BaseModel):
    source_code: str
    status: Literal["unresolved", "declared_unverified"]
    reason_codes: list[str]
    use_scope_declared: bool


class PackagePreviewView(BaseModel):
    package_id: str
    digest_sha256: str
    base_package_version: Optional[str]
    base_package_id: Optional[str]
    base_digest_sha256: Optional[str]
    baseline_package_id: Optional[str]
    can_compare: bool
    lineage_verified: bool
    changes: dict[str, PreviewChangeSet]
    version_conflicts: list[str]
    data_gaps: list[str]
    source_license_assessments: list[SourceLicenseAssessment]
    publishable: bool


class AuthorityEvidenceRef(BaseModel):
    authority_ref: str = Field(min_length=1, max_length=500)
    locator: str = Field(min_length=1, max_length=500)
    source_locator: str = Field(min_length=1, max_length=500)
    use_code: Literal["link", "excerpt", "adaptation", "public_display", "export"]
    source_version_ref: str = Field(min_length=1, max_length=500)


class SourceUseDecisionRequest(BaseModel):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_base_package_id: str = Field(min_length=1)
    expected_base_digest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_base_package_version: str = Field(min_length=1)
    source_code: str = Field(min_length=1)
    expected_source_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_version_ref: str = Field(min_length=1)
    use_code: Literal["link", "excerpt", "adaptation", "public_display", "export"]
    decision: Literal["allow", "deny", "revoke"]
    authority_evidence_refs: list[AuthorityEvidenceRef] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=2000)
    expected_current_decision_id: Optional[str] = None
    valid_until: Optional[str] = None


class SourceUseDecisionView(BaseModel):
    decision_id: str
    package_id: str
    package_digest_sha256: str
    source_code: str
    source_record_sha256: str
    use_code: str
    decision: str
    supersedes_decision_id: Optional[str]
    publishable: bool


def register_ops_routes(app, database, actor, verify_csrf, require_same_origin, ApiError):
    def session_actor(subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        return subject

    def write_actor(request: Request, token: str = Header(default="", alias="X-CSRF-Token"),
                    subject=Depends(session_actor)):
        require_same_origin(request)
        verify_csrf(request, subject)
        return subject

    def candidate_view(conn, row):
        review = conn.execute("SELECT author_id,domains_json,digest_sha256 FROM kb_package_review_sessions WHERE package_id=?",
                              (row["package_id"],)).fetchone()
        domains = json.loads(review["domains_json"]) if review else sorted({
            domain for item in conn.execute("SELECT payload_json FROM kb_staging_records "
                                            "WHERE package_id=? AND kind='concepts'", (row["package_id"],))
            for domain in json.loads(item["payload_json"])["domain_codes"]})
        return domains, review

    def visible(conn, subject, domains, review):
        return (has_role(conn, subject["id"], "knowledge_admin", "*") or
                has_role(conn, subject["id"], "knowledge_editor", "*") or
                (review and review["author_id"] == subject["id"]) or
                any(_qualified(conn, subject["id"], domain) or
                    has_role(conn, subject["id"], "source_rights_reviewer", domain)
                    for domain in domains))

    def load_visible(package_id, subject):
        with database.connection() as conn:
            row = conn.execute("SELECT package_id,digest_sha256 FROM kb_staging_packages WHERE package_id=?",
                               (package_id,)).fetchone()
            if not row:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            domains, review = candidate_view(conn, row)
            if not visible(conn, subject, domains, review):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            return row, domains, review

    catalog_file = os.environ.get("PTBE_PLACEMENT_TRIAL_CATALOG")
    if os.environ.get("APP_ENV") == "test" and catalog_file:
        from .kb_placement_trial import register
        register(app, database, json.loads(Path(catalog_file).read_text()), session_actor,
                 write_actor, load_visible, ApiError)

    def project(row, domains, review):
        if review:
            if review["digest_sha256"] != row["digest_sha256"]:
                return {"package_id": row["package_id"], "digest_sha256": row["digest_sha256"],
                        "state": "review_invalid", "domains": domains, "decisions": [], "publications": 0}
            return review_status(database, row["package_id"])
        return {"package_id": row["package_id"], "digest_sha256": row["digest_sha256"],
                "state": "candidate_unreviewed", "domains": domains, "decisions": [], "publications": 0}

    def fail(exc):
        code = str(exc)
        if code in ("staged_package_missing", "review_session_missing"):
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在") from exc
        if code.endswith("ineligible"):
            raise ApiError(403, "REVIEWER_INELIGIBLE", "无有效审核资格") from exc
        if code == "decision_payload_invalid":
            raise ApiError(422, "VALIDATION_FAILED", "审核决定无效") from exc
        raise ApiError(409, "REVIEW_CONFLICT", "候选包或审核状态已变化") from exc

    @app.get("/api/v1/ops/kb/packages", response_model=PackageOpsPage)
    def list_packages(subject=Depends(session_actor)):
        with database.connection() as conn:
            rows = conn.execute("SELECT package_id,digest_sha256 FROM kb_staging_packages ORDER BY package_id").fetchall()
            items = []
            for row in rows:
                domains, review = candidate_view(conn, row)
                if visible(conn, subject, domains, review):
                    items.append(project(row, domains, review))
            return {"items": items, "next_cursor": None}

    @app.get("/api/v1/ops/kb/packages/{package_id}", response_model=PackageOpsView)
    def get_package(package_id: str, subject=Depends(session_actor)):
        row, domains, review = load_visible(package_id, subject)
        try:
            return project(row, domains, review)
        except ReviewRejected as exc:
            fail(exc)

    @app.get("/api/v1/ops/kb/packages/{package_id}/preview", response_model=PackagePreviewView)
    def preview(package_id: str, baseline_id: Optional[str] = None, subject=Depends(session_actor)):
        load_visible(package_id, subject)
        with database.connection() as conn:
            if not (has_role(conn, subject["id"], "knowledge_editor", "*") or
                    has_role(conn, subject["id"], "knowledge_admin", "*")):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return preview_staged(database, package_id, baseline_id)

    @app.post("/api/v1/ops/kb/packages/{package_id}/begin-review", response_model=PackageOpsView)
    def begin(package_id: str, payload: BeginReviewRequest, subject=Depends(write_actor)):
        load_visible(package_id, subject)
        try:
            return begin_review(database, package_id, subject["id"], payload.expected_digest)
        except ReviewRejected as exc:
            fail(exc)

    @app.post("/api/v1/ops/kb/packages/{package_id}/professional-decisions", response_model=PackageOpsView)
    def professional(package_id: str, payload: PackageProfessionalRequest, subject=Depends(write_actor)):
        load_visible(package_id, subject)
        try:
            return professional_decision(database, package_id, payload.domain_code, subject["id"],
                                         payload.decision, payload.reason, payload.evidence_refs,
                                         payload.expected_digest)
        except ReviewRejected as exc:
            fail(exc)

    @app.post("/api/v1/ops/kb/packages/{package_id}/admin-decision", response_model=PackageOpsView)
    def admin(package_id: str, payload: PackageDecisionRequest, subject=Depends(write_actor)):
        load_visible(package_id, subject)
        try:
            return admin_decision(database, package_id, subject["id"], payload.decision,
                                  payload.reason, payload.evidence_refs, payload.expected_digest)
        except ReviewRejected as exc:
            fail(exc)

    @app.post("/api/v1/ops/kb/packages/{package_id}/source-use-decisions",
              response_model=SourceUseDecisionView, status_code=201)
    def source_use_decision(package_id: str, payload: SourceUseDecisionRequest,
                            request: Request, idempotency_key: str = Header(alias="Idempotency-Key"),
                            subject=Depends(write_actor)):
        load_visible(package_id, subject)
        if not idempotency_key or len(idempotency_key) > 200:
            raise ApiError(422, "VALIDATION_FAILED", "无效的幂等键")
        import hashlib
        session_hash = hashlib.sha256(request.cookies["pt_session"].encode()).hexdigest()
        try:
            return decide_source_use(database, package_id, subject["id"], session_hash,
                                     payload.model_dump(), idempotency_key)
        except SourceUseRejected as exc:
            code = str(exc)
            if code in ("hidden", "review_session_missing", "source_missing"):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在") from exc
            if code == "session_invalid":
                raise ApiError(401, "AUTH_REQUIRED", "需要登录") from exc
            if code == "reviewer_ineligible":
                raise ApiError(403, "REVIEWER_INELIGIBLE", "无有效审核资格") from exc
            if code in ("evidence_invalid", "valid_until_invalid"):
                raise ApiError(422, "VALIDATION_FAILED", "审核决定无效") from exc
            raise ApiError(409, "REVIEW_CONFLICT", "候选包或审核状态已变化") from exc
