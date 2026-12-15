"""Detached R29-B2 test API; deliberately absent from product app registration."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional

from .review_org_r29 import OrgRejected


class CreateCase(BaseModel):
    case_id: str
    domains: list[str] = Field(min_length=1, max_length=1)
    digest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    submitter_id: str
    uploader_id: str
    stakeholders: list[str]
    source_ids: list[str] = Field(min_length=1)
    source_classes: dict[str, str]
    idempotency_key: str = Field(min_length=1, max_length=200)


class Expected(BaseModel):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_revision: int = Field(ge=1)


class Idempotent(Expected):
    idempotency_key: str = Field(min_length=1, max_length=200)


class Assignment(BaseModel):
    actor_id: str
    domain_code: str


class AssignmentView(BaseModel):
    expert_id: str
    domain_code: str


class Assign(Idempotent):
    assignments: list[Assignment] = Field(min_length=3, max_length=5)


class Opinion(Idempotent):
    verdict: str
    reason: str
    conflict_declaration: str


class Final(Opinion):
    pass


class Version(Idempotent):
    new_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class CaseState(BaseModel):
    case_id: str
    state: str
    round: int
    revision: int


class Preprocessed(CaseState):
    model_count: int


class Assigned(CaseState):
    assigned_count: int


class OpinionState(CaseState):
    opinions_submitted: int
    opinions_required: int


class FinalState(CaseState):
    publications: int


class CaseDetail(FinalState):
    digest_sha256: str
    domains: list[str]
    primary_domain: str
    model_count: int
    assignments: list[AssignmentView]
    opinions: list[dict]


class Queue(BaseModel):
    items: list[CaseState]
    next_cursor: Optional[str]


def create_pipeline_app(service, resolve_subject=None, verify_write=None):
    app = FastAPI(title="R29-B2 isolated review pipeline")
    prefix = "/api/v1/ops/review-pipeline"

    @app.middleware("http")
    async def no_store(request, call_next):
        if not service.enabled and request.url.path.startswith(prefix):
            response = JSONResponse({"detail": "RESOURCE_NOT_FOUND"}, status_code=404)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    def subject(request, write=False):
        if not service.enabled:
            raise HTTPException(404, "RESOURCE_NOT_FOUND")
        if resolve_subject is None or (write and verify_write is None):
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        actor = resolve_subject(request)
        if not actor:
            raise HTTPException(401, "AUTH_REQUIRED")
        if write and not verify_write(request, actor):
            raise HTTPException(403, "ACCESS_DENIED")
        return actor

    def handle(operation):
        try:
            return operation()
        except OrgRejected as exc:
            code = str(exc)
            if code in ("hidden", "feature_disabled"):
                raise HTTPException(404, "RESOURCE_NOT_FOUND") from exc
            if code == "model_unavailable":
                raise HTTPException(503, "MODEL_UNAVAILABLE") from exc
            if code.endswith("_ineligible") or code in ("expert_reviews_invalid", "actor_inactive"):
                raise HTTPException(403, "ACCESS_DENIED") from exc
            if code.endswith("_conflict") or code.endswith("_changed"):
                raise HTTPException(409, "STATE_CONFLICT") from exc
            raise HTTPException(422, "VALIDATION_FAILED") from exc

    @app.get(prefix + "/queue", response_model=Queue)
    def queue(request: Request):
        return handle(lambda: service.queue(subject(request)))

    @app.get(prefix + "/cases/{case_id}", response_model=CaseDetail)
    def detail(case_id: str, request: Request):
        return handle(lambda: service.detail(subject(request), case_id))

    @app.post(prefix + "/cases", response_model=CaseState)
    def create(payload: CreateCase, request: Request):
        return handle(lambda: service.create(subject(request, True), payload.case_id,
                                             payload.domains, payload.digest_sha256,
                                             submitter_id=payload.submitter_id,
                                             uploader_id=payload.uploader_id,
                                             stakeholders=payload.stakeholders,
                                             source_ids=payload.source_ids,
                                             source_classes=payload.source_classes,
                                             idempotency_key=payload.idempotency_key))

    @app.post(prefix + "/cases/{case_id}/preprocess", response_model=Preprocessed)
    def preprocess(case_id: str, payload: Idempotent, request: Request):
        return handle(lambda: service.preprocess(subject(request, True), case_id,
                                                 payload.expected_digest, payload.expected_revision,
                                                 idempotency_key=payload.idempotency_key))

    @app.post(prefix + "/cases/{case_id}/assignments", response_model=Assigned)
    def assign(case_id: str, payload: Assign, request: Request):
        return handle(lambda: service.assign(subject(request, True), case_id,
                                             [x.model_dump() for x in payload.assignments],
                                             payload.expected_digest, payload.expected_revision,
                                             idempotency_key=payload.idempotency_key))

    @app.post(prefix + "/cases/{case_id}/opinions", response_model=OpinionState)
    def opinion(case_id: str, payload: Opinion, request: Request):
        return handle(lambda: service.opinion(subject(request, True), case_id,
                                              payload.verdict, payload.reason,
                                              payload.expected_digest, payload.expected_revision,
                                              conflict_declaration=payload.conflict_declaration,
                                              idempotency_key=payload.idempotency_key))

    @app.post(prefix + "/cases/{case_id}/final", response_model=FinalState)
    def final(case_id: str, payload: Final, request: Request):
        return handle(lambda: service.finalize(subject(request, True), case_id,
                                               payload.verdict, payload.reason,
                                               payload.expected_digest, payload.expected_revision,
                                               conflict_declaration=payload.conflict_declaration,
                                               idempotency_key=payload.idempotency_key))

    @app.post(prefix + "/cases/{case_id}/version", response_model=CaseState)
    def version(case_id: str, payload: Version, request: Request):
        return handle(lambda: service.change_version(subject(request, True), case_id,
                                                     payload.new_digest, payload.expected_digest,
                                                     payload.expected_revision,
                                                     idempotency_key=payload.idempotency_key))

    @app.post(prefix + "/cases/{case_id}/withdraw", response_model=CaseState)
    def withdraw(case_id: str, payload: Idempotent, request: Request):
        return handle(lambda: service.withdraw(subject(request, True), case_id,
                                               payload.expected_digest, payload.expected_revision,
                                               idempotency_key=payload.idempotency_key))

    return app
