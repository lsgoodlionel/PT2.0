"""Synthetic operational source-use read, isolated from public publication."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database
from ptbe.source_use_decisions import canonical, digest


PACKAGE = "P1"
SOURCE = "S1"
NOW = "2026-12-05T12:00:00Z"
START = "2026-12-01T00:00:00Z"


class SourceUseReadTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt2_source_read_")
        self.db_path = str(Path(self.temp.name) / "candidate.sqlite3")
        self.db = Database(self.db_path)
        self.source = {"code": SOURCE, "identifier": "work-id",
                       "locator": "archive://source", "source_version_ref": "work-v1",
                       "version_locator": "archive://source-v1",
                       "material_scope": "pages-1-2", "territory": "CN",
                       "license": "declared", "use_conditions": "public-site"}
        self.source_sha = digest(self.source)
        with self.db.transaction() as conn:
            for actor_id in ("author", "reviewer", "viewer", "grant-admin"):
                conn.execute("INSERT INTO actors(id) VALUES (?)", (actor_id,))
                conn.execute("INSERT INTO accounts VALUES (?,?,?,?,?)",
                             (actor_id, actor_id + "@example.invalid", "unused", NOW, NOW))
            conn.execute("INSERT INTO role_grants VALUES (?,?,?,?)",
                         ("reviewer", "source_rights_reviewer", "domain-a", None))
            conn.execute("INSERT INTO role_grants VALUES (?,?,?,?)",
                         ("grant-admin", "knowledge_admin", "*", None))
            conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                         ("P0", "b" * 64,
                          canonical({"package_id": "P0", "package_version": "v0.3",
                                     "digest_sha256": "b" * 64}),
                          "candidate_unreviewed", NOW))
            conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                         (PACKAGE, "a" * 64,
                          canonical({"package_id": PACKAGE, "package_version": "v0.4",
                                     "digest_sha256": "a" * 64, "base_package_id": "P0",
                                     "base_digest_sha256": "b" * 64,
                                     "base_package_version": "v0.3"}),
                          "candidate_unreviewed", NOW))
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (PACKAGE, "sources", 0, SOURCE, canonical(self.source)))
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (PACKAGE, "concepts", 0, "C1",
                          canonical({"code": "C1", "domain_codes": ["domain-a"],
                                     "source_codes": [SOURCE]})))
            conn.execute("INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)",
                         (PACKAGE, "a" * 64, "author", '["domain-a"]',
                          "pending_professional", NOW))
            conn.execute("INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("D1", PACKAGE, "a" * 64, SOURCE, self.source_sha,
                          "work-v1", "public_display", "allow", "reviewer",
                          '[{"authority_ref":"legacy-text"}]', "synthetic", START,
                          None, START, None))
        self.db.add_session("reviewer", "reviewer-session", "reviewer-csrf",
                            "2099-01-01T00:00:00Z")
        self.db.add_session("viewer", "viewer-session", "viewer-csrf",
                            "2099-01-01T00:00:00Z")
        with patch.dict(os.environ, {"PTBE_SOURCE_READ_CANDIDATE": "1"}):
            self.client = TestClient(create_app(self.db_path))
        self.path = f"/api/v1/ops/kb/packages/{PACKAGE}/sources/{SOURCE}/uses/public_display/eligibility"

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def get(self, path=None, session="reviewer-session"):
        self.client.cookies.set("pt_session", session)
        return self.client.get(path or self.path)

    def public_counts(self):
        with self.db.connection() as conn:
            return tuple(conn.execute("SELECT COUNT(*) AS n FROM " + table).fetchone()["n"]
                         for table in ("concepts", "relations", "sources", "audit"))

    def seed_controlled_facts(self):
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO kb_source_version_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("V1", PACKAGE, "a" * 64, SOURCE, self.source_sha,
                          "work-v1", "archive://source-v1", "c" * 64,
                          "d" * 64, "reviewer", START, None))
            conn.execute("INSERT INTO kb_source_rights_credentials VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("E1", "V1", self.source_sha, "public_display", "pages-1-2",
                          "public-site", "CN", "e" * 64, "rights-holder",
                          "archive://rights", "f" * 64, "reviewer", START,
                          START, None, None))
            conn.execute("INSERT INTO kb_source_decision_credentials VALUES (?,?,?)",
                         ("D1", "E1", "e" * 64))
            conn.execute("INSERT INTO kb_source_reviewer_grant_events VALUES (?,?,?,?,?,?,?,?,?)",
                         (1, "reviewer", "domain-a", "source_rights_reviewer",
                          "grant", "grant-proof", "grant-admin", START, None))
            conn.execute("INSERT INTO kb_source_decision_attestations VALUES (?,?,?,?)",
                         ("D1", "reviewer", "no_conflict", START))

    def test_legacy_free_text_has_no_rights(self):
        before = self.public_counts()
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()["allowed"], response.json()["reason_code"]),
                         (False, "source_version_unverified"))
        self.assertFalse(response.json()["publishable"])
        self.assertEqual(self.public_counts(), before)

    def test_synthetic_controlled_display_but_no_export(self):
        self.seed_controlled_facts()
        before = self.public_counts()
        display = self.get()
        export = self.get(self.path.replace("public_display", "export"))
        self.assertEqual((display.status_code, display.json()["allowed"]), (200, True), display.json())
        self.assertEqual((export.status_code, export.json()["reason_code"]),
                         (200, "source_use_decision_missing"))
        self.assertFalse(export.json()["allowed"])
        self.assertEqual(self.public_counts(), before)

    def test_revoked_credential_or_reviewer_event_fails_next_read(self):
        self.seed_controlled_facts()
        first = self.get().json()
        self.assertTrue(first["allowed"], first)
        with self.db.transaction() as conn:
            conn.execute("UPDATE kb_source_rights_credentials SET revoked_at=? WHERE id='E1'",
                         (START,))
        self.assertEqual(self.get().json()["reason_code"], "authority_evidence_unverified")
        with self.db.transaction() as conn:
            conn.execute("UPDATE kb_source_rights_credentials SET revoked_at=NULL WHERE id='E1'")
            conn.execute("INSERT INTO kb_source_reviewer_grant_events VALUES (?,?,?,?,?,?,?,?,?)",
                         (2, "reviewer", "domain-a", "source_rights_reviewer",
                          "revoke", "revocation", "grant-admin", START, None))
        revoked = self.get().json()
        self.assertFalse(revoked["allowed"])
        self.assertIn(revoked["reason_code"],
                      ("source_version_unverified", "reviewer_authority_unverified"))

    def test_granting_admin_revoked_fails_current_snapshot(self):
        self.seed_controlled_facts()
        self.assertTrue(self.get().json()["allowed"])
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM role_grants WHERE actor_id='grant-admin' "
                         "AND role='knowledge_admin'")
        self.assertEqual(self.get().json()["reason_code"], "source_version_unverified")

    def test_no_role_and_missing_package_are_same_shape_404(self):
        denied = self.get(session="viewer-session")
        missing = self.get(self.path.replace("/P1/", "/missing/"))
        self.assertEqual((denied.status_code, missing.status_code), (404, 404))
        self.assertEqual(denied.json()["error"]["code"], missing.json()["error"]["code"])
        self.assertNotIn("work-id", denied.text)

    def test_revoked_session_cannot_read(self):
        with self.db.transaction() as conn:
            conn.execute("UPDATE actors SET auth_epoch=auth_epoch+1 WHERE id='reviewer'")
        self.assertEqual(self.get().status_code, 401)

    def test_default_app_does_not_expose_candidate_route(self):
        with patch.dict(os.environ, {"PTBE_SOURCE_READ_CANDIDATE": "0"}):
            with TestClient(create_app(self.db_path)) as default_client:
                default_client.cookies.set("pt_session", "reviewer-session")
                self.assertEqual(default_client.get(self.path).status_code, 404)


if __name__ == "__main__":
    unittest.main()
