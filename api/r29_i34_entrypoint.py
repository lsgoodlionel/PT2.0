"""Detached I3/I4 test API, composed only with the isolated G23 sidecar."""

import os

from ptbe.i34_candidate import CASE, DRAFT, H3_SOURCE, NIST, V2, mount_i34


enabled = (os.environ.get("I34_ENABLE") == "1" and os.environ.get("G23_ENABLE") == "1" and
           os.environ.get("APP_ENV") in ("test", "development"))
if enabled:
    from api.r29_g23_entrypoint import app, db, pipeline, sessions
    from api.r29_g23_entrypoint import ProcessingRights as G23ProcessingRights
    from api.r29_g23_entrypoint import Registry as G23Registry

    class Registry(G23Registry):
        def snapshot(self, case_id, digest):
            if case_id == CASE and digest == V2:
                return {"author_id": "author", "submitter_id": "submitter", "uploader_id": "uploader",
                        "stakeholders": ["stakeholder"], "source_ids": sorted((DRAFT, H3_SOURCE, NIST)),
                        "source_classes": {DRAFT: "original", H3_SOURCE: "original", NIST: "open"},
                        "domains": ["engineering"]}
            return super().snapshot(case_id, digest)

    class ProcessingRights(G23ProcessingRights):
        def decision(self, case_id, digest, source_id, model_id, use_code):
            if case_id != CASE:
                return super().decision(case_id, digest, source_id, model_id, use_code)
            if digest != V2:
                return None
            with self.db.connection() as c:
                row = c.execute("SELECT version_digest,decision,expires_at,authority_ref FROM g23_processing_rights "
                                "WHERE case_id=? AND source_id=? AND model_id=? AND use_code=?",
                                (case_id, source_id, model_id, use_code)).fetchone()
            if not row or row["version_digest"] != V2 or row["decision"] != "allow":
                return None
            return {"allowed": True, "case_digest": digest, "source_id": source_id,
                    "model_id": model_id, "use_code": use_code,
                    "expires_at": row["expires_at"], "authority_ref": row["authority_ref"]}

    pipeline.case_registry = Registry()
    pipeline.permissions = ProcessingRights(db)
    mount_i34(app, db, sessions, paths={
        "old_draft": os.environ["G23_DRAFT_PATH"],
        "old_receipt": os.environ["G23_RECEIPT_PATH"],
        "old_mapping": os.environ["G23_MAPPING_PATH"],
        "h3_draft": os.environ["I34_H3_DRAFT_PATH"],
        "h3_fixture": os.environ["I34_H3_FIXTURE_PATH"],
        "h3_segments": os.environ["I34_H3_SEGMENTS_PATH"],
        "four_body": os.environ["I34_FOUR_BODY_PATH"],
        "four_manifest": os.environ["I34_FOUR_MANIFEST_PATH"],
    })
else:
    from api.r29_g23_entrypoint import app
