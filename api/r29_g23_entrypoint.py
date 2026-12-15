"""Detached synthetic G23 app; absent from the default product entrypoint."""

import os
from ptbe.g23_candidate import CASE, DRAFT, NIST, VERSION, mount_g23
from ptbe.r29_pg_candidate import CandidatePgDatabase
from ptbe.r29_test_session import TestSessionAdapter
from ptbe.review_pipeline_api_r29b2 import create_pipeline_app
from ptbe.review_pipeline_r29b2 import ModelSpec, ReviewPipeline


class Authority:
    def may_manage(self, actor, action, domain):
        return actor == "manager" and action in ("assign", "qualification", "professional", "admin")


class Registry:
    def snapshot(self, case_id, digest):
        if case_id != CASE or digest != VERSION:
            return None
        return {"author_id": "author", "submitter_id": "submitter", "uploader_id": "uploader",
                "stakeholders": ["stakeholder"], "source_ids": sorted((DRAFT, NIST)),
                "source_classes": {DRAFT: "original", NIST: "open"}, "domains": ["engineering"]}


class ProcessingRights:
    def __init__(self, db):
        self.db = db

    def decision(self, case_id, digest, source_id, model_id, use_code):
        if case_id != CASE or digest != VERSION:
            return None
        with self.db.connection() as c:
            row = c.execute("SELECT version_digest,decision,expires_at,authority_ref FROM g23_processing_rights "
                            "WHERE case_id=? AND source_id=? AND model_id=? AND use_code=?",
                            (case_id, source_id, model_id, use_code)).fetchone()
        if not row or row["version_digest"] != VERSION or row["decision"] != "allow":
            return None
        return {"allowed": True, "case_digest": digest, "source_id": source_id,
                "model_id": model_id, "use_code": use_code,
                "expires_at": row["expires_at"], "authority_ref": row["authority_ref"]}


class FakeModel:
    def __init__(self, model_id):
        self.model_id = model_id

    def preprocess(self, case_id, digest):
        return {"model": self.model_id, "digest_sha256": digest, "result": "synthetic-only"}


enabled = os.environ.get("G23_ENABLE") == "1" and os.environ.get("APP_ENV") in ("test", "development")
if enabled:
    db = CandidatePgDatabase(os.environ["G23_DATABASE_URL"])
    sessions = TestSessionAdapter(db)
    pipeline = ReviewPipeline(db, enabled=True, authority=Authority(), permissions=ProcessingRights(db),
                              case_registry=Registry(), models=[
                                  ModelSpec("model-a", "online", FakeModel("model-a")),
                                  ModelSpec("model-b", "local", FakeModel("model-b")),
                                  ModelSpec("model-c", "local", FakeModel("model-c"))])
    app = create_pipeline_app(pipeline, sessions.resolve_subject, sessions.verify_write)
    mount_g23(app, db, sessions, draft_path=os.environ["G23_DRAFT_PATH"],
              receipt_path=os.environ["G23_RECEIPT_PATH"], mapping_path=os.environ["G23_MAPPING_PATH"])
else:
    class DisabledService:
        enabled = False

    app = create_pipeline_app(DisabledService())
