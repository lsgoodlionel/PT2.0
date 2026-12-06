"""Isolated G01 operational write candidate; never mounted in production."""
from typing import Any, Literal, Optional
from uuid import uuid4

from fastapi import Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field


class StrictWrite(BaseModel):
    model_config = ConfigDict(extra='forbid')

from .g01_dualstore_experiment import (WriteRejected, append_grant_event, bound_allow,
                                       record_review, revoke_credential)


class GrantWrite(StrictWrite):
    target_actor_id: str
    domain_code: str
    action: Literal['grant', 'revoke']
    authority_ref: str
    reason: str


class ReviewWrite(StrictWrite):
    kind: Literal['version', 'credential']
    outcome: Literal['approve', 'reject', 'needs_material']
    fact: dict[str, Any]
    expected_digest: str
    expected_source_sha: str
    conflict_declaration: Literal['no_conflict', 'conflict']
    reason: str


class DecisionWrite(StrictWrite):
    expected_digest: str
    expected_base_id: str
    expected_base_digest: str
    expected_base_version: str
    expected_source_sha: str
    version_id: str
    credential_id: str
    expected_tip_id: Optional[str] = None
    conflict_declaration: Literal['no_conflict', 'conflict']
    reason: str


class RevokeWrite(StrictWrite):
    reason: str = Field(min_length=1)


def register_g01_write_routes(app, database, actor, verify_csrf, require_same_origin, ApiError):
    def write_actor(request: Request, key: str = Header(default='', alias='Idempotency-Key'),
                    subject=Depends(actor)):
        if subject['_auth_method'] != 'cookie':
            raise ApiError(403, 'ACCESS_DENIED', '需要会话登录')
        require_same_origin(request)
        verify_csrf(request, subject)
        if not key or len(key) > 200:
            raise ApiError(422, 'VALIDATION_FAILED', '无效的幂等键')
        return subject, key, request.cookies.get('pt_session', '')

    def fail(exc):
        code = str(exc)
        if code == 'session_invalid':
            raise ApiError(401, 'AUTH_REQUIRED', '需要登录') from exc
        if code in ('hidden', 'domain_ambiguous', 'reviewer_ineligible',
                    'target_ineligible', 'missing_or_revoked'):
            raise ApiError(404, 'RESOURCE_NOT_FOUND', '资源不存在') from exc
        if code in ('invalid', 'conflict_declared', 'version_fact_invalid',
                    'credential_fact_invalid', 'request_identity_missing'):
            raise ApiError(422, 'VALIDATION_FAILED', '请求格式无效') from exc
        if code == 'idempotency_conflict':
            raise ApiError(409, 'IDEMPOTENCY_KEY_REUSED', '幂等键已用于其他请求') from exc
        raise ApiError(409, 'REVIEW_CONFLICT', '候选或审核状态已变化') from exc

    @app.post('/api/v1/ops/kb/source-reviewer-grants')
    def grant(payload: GrantWrite, context=Depends(write_actor)):
        subject, key, session = context
        try:
            seq = append_grant_event(database, subject['id'], session, payload.target_actor_id,
                                     payload.domain_code, payload.action, payload.authority_ref,
                                     payload.reason, request_id=str(uuid4()), idempotency_key=key)
            return {'event_seq': seq, 'publishable': False}
        except WriteRejected as exc:
            fail(exc)

    @app.post('/api/v1/ops/kb/packages/{package_id}/sources/{source_code}/reviews')
    def review(package_id: str, source_code: str, payload: ReviewWrite,
               context=Depends(write_actor)):
        subject, key, session = context
        try:
            return record_review(database, package_id, source_code, payload.kind, payload.outcome,
                                 payload.fact, subject['id'], session,
                                 expected_digest=payload.expected_digest,
                                 expected_source_sha=payload.expected_source_sha,
                                 conflict_declaration=payload.conflict_declaration,
                                 reason=payload.reason, request_id=str(uuid4()), idempotency_key=key)
        except WriteRejected as exc:
            fail(exc)

    @app.post('/api/v1/ops/kb/packages/{package_id}/sources/{source_code}/uses/{use_code}/bound-decisions')
    def decision(package_id: str, source_code: str, use_code: str, payload: DecisionWrite,
                 context=Depends(write_actor)):
        subject, key, session = context
        try:
            return bound_allow(database, package_id, source_code, use_code, subject['id'], session,
                               **payload.model_dump(), request_id=str(uuid4()), idempotency_key=key)
        except WriteRejected as exc:
            fail(exc)

    @app.post('/api/v1/ops/kb/source-credentials/{credential_id}/revoke')
    def revoke(credential_id: str, payload: RevokeWrite, context=Depends(write_actor)):
        subject, key, session = context
        try:
            stamp = revoke_credential(database, subject['id'], session, credential_id,
                                      payload.reason, request_id=str(uuid4()), idempotency_key=key)
            return {'revoked_at': stamp, 'publishable': False}
        except WriteRejected as exc:
            fail(exc)
