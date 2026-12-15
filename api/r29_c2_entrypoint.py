"""Isolated synthetic review entrypoint; never mounted by the product app."""

import hashlib
import os
from datetime import datetime, timedelta, timezone

from ptbe.r29_pg_candidate import CandidatePgDatabase
from ptbe.r29_test_session import TestSessionAdapter
from ptbe.review_pipeline_api_r29b2 import create_pipeline_app
from ptbe.review_pipeline_r29b2 import ModelSpec, ReviewPipeline


class SyntheticAuthority:
    def may_manage(self, actor, action, domain):
        return actor == "manager" and action in ("assign", "qualification", "professional", "admin")


class SyntheticRegistry:
    digest = hashlib.sha256(b"synthetic-current-version").hexdigest()

    def snapshot(self, case_id, digest):
        if case_id != "case-one" or digest != self.digest:
            return None
        return {"author_id": "author", "submitter_id": "submitter", "uploader_id": "uploader",
                "stakeholders": ["stakeholder"], "source_ids": ["source-one"],
                "source_classes": {"source-one": "original"}, "domains": ["engineering"]}


class SyntheticPermissions:
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    def decision(self, case_id, digest, source_id, model_id, use_code):
        if case_id != "case-one" or digest != SyntheticRegistry.digest or source_id != "source-one":
            return None
        return {"allowed": True, "case_digest": digest, "source_id": source_id,
                "model_id": model_id, "use_code": use_code,
                "expires_at": self.expires_at,
                "authority_ref": "synthetic-only-" + model_id + "-" + use_code}


class SyntheticModel:
    def __init__(self, name):
        self.name = name

    def preprocess(self, case_id, digest):
        return {"model": self.name, "digest_sha256": digest, "result": "synthetic-only"}


enabled = os.environ.get("R29_C2_ENABLE") == "1" and os.environ.get("APP_ENV") != "production"
if enabled:
    db = CandidatePgDatabase(
        "host=review_db dbname=r29_candidate user=r29_runtime password=" + os.environ["R29_RUNTIME_PASSWORD"])
    sessions = TestSessionAdapter(db)
    pipeline = ReviewPipeline(
        db, enabled=True, authority=SyntheticAuthority(), permissions=SyntheticPermissions(),
        case_registry=SyntheticRegistry(), models=[
            ModelSpec("model-a", "online", SyntheticModel("model-a")),
            ModelSpec("model-b", "local", SyntheticModel("model-b")),
            ModelSpec("model-c", "local", SyntheticModel("model-c"))])
    app = create_pipeline_app(pipeline, sessions.resolve_subject, sessions.verify_write)
else:
    class DisabledService:
        enabled = False

    app = create_pipeline_app(DisabledService())
