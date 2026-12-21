"""Disposable E4 cold restore: one post-backup logout survives DB rollback."""

import hashlib
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database
from ptbe.e4_revocation import RevocationLedger, RevocationUnavailable
from api.e4_revocation_admin import enroll_source


class E4RestoreTest(unittest.TestCase):
    def test_backup_external_logout_authority_and_stale_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, snapshot, restored = (root / name for name in ("source.db", "backup.db", "restore.db"))
            authority_path, stale_path = root / "independent.db", root / "stale.db"
            db = Database(str(source))
            ledger = RevocationLedger.initialize(authority_path, "test-realm")
            expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            cookies = {}
            for label in ("A", "B"):
                actor = "e4-synthetic-" + label
                session, csrf = "synthetic-session-" + label, "synthetic-csrf-" + label
                db.add_actor(actor, "synthetic-token-" + label)
                with db.transaction() as conn:
                    conn.execute("INSERT INTO accounts(actor_id,email,password_hash,created_at,email_verified_at) "
                                 "VALUES (?,?,?,?,?)", (actor, label.lower() + "@example.invalid", "unused", expiry, expiry))
                db.add_session(actor, session, csrf, expiry)
                ledger.register(hashlib.sha256(session.encode()).hexdigest(), actor)
                cookies[label] = {"pt_session": session, "pt_csrf": csrf}
            with db.connection() as conn:
                backup = __import__("sqlite3").connect(snapshot)
                conn.backup(backup)
                backup.close()
            shutil.copy2(authority_path, stale_path)
            with patch.dict(os.environ, {"PTBE_E4_REVOCATION_LEDGER": str(authority_path),
                                      "PTBE_E4_REVOCATION_REALM": "test-realm",
                                      "PTBE_E4_REVOCATION_MIN_REVISION": "2", "APP_ENV": "test"}):
                source_app = create_app(str(source))
                with TestClient(source_app, base_url="https://testserver") as client:
                    for label in ("A", "B"):
                        self.assertEqual(client.get("/api/v1/me", cookies=cookies[label]).status_code, 200)
                    authority_path.rename(root / "brief-outage.db")
                    unavailable = client.post("/api/v1/auth/logout", cookies=cookies["B"],
                                              headers={"Origin": "https://testserver",
                                                       "X-CSRF-Token": cookies["B"]["pt_csrf"],
                                                       "Sec-Fetch-Site": "same-origin"})
                    self.assertEqual(unavailable.status_code, 503)
                    (root / "brief-outage.db").rename(authority_path)
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["B"]).status_code, 200)
                    response = client.post("/api/v1/auth/logout", cookies=cookies["B"],
                                           headers={"Origin": "https://testserver",
                                                    "X-CSRF-Token": cookies["B"]["pt_csrf"],
                                                    "Sec-Fetch-Site": "same-origin"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["B"]).status_code, 401)
            self.assertEqual(ledger.revision(), 3)
            # Legacy source enrollment after the post-backup logout must not
            # re-authorize the B cookie found in the older database snapshot.
            legacy_ledger = RevocationLedger.initialize(root / "legacy-independent.db", "legacy-realm")
            self.assertEqual(enroll_source(db, legacy_ledger), 1)
            self.assertEqual(legacy_ledger.revision(), 1)
            shutil.copy2(snapshot, restored)
            with self.assertRaises(RevocationUnavailable):
                RevocationLedger(stale_path, "test-realm", 3)
            with patch.dict(os.environ, {"PTBE_E4_REVOCATION_LEDGER": str(authority_path),
                                      "PTBE_E4_REVOCATION_REALM": "test-realm",
                                      "PTBE_E4_REVOCATION_MIN_REVISION": "3", "APP_ENV": "test"}):
                restored_app = create_app(str(restored))
                with TestClient(restored_app, base_url="https://testserver") as client:
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["A"]).status_code, 200)
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["B"]).status_code, 401)
                    authority_path.rename(root / "temporarily-unavailable.db")
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["A"]).status_code, 503)
                    (root / "temporarily-unavailable.db").rename(authority_path)
                fresh = {"pt_session": "synthetic-session-new", "pt_csrf": "synthetic-csrf-new"}
                Database(str(restored)).add_session("e4-synthetic-A", fresh["pt_session"],
                                                    fresh["pt_csrf"], expiry)
                ledger.register(hashlib.sha256(fresh["pt_session"].encode()).hexdigest(),
                                "e4-synthetic-A")
                with TestClient(create_app(str(restored)), base_url="https://testserver") as client:
                    self.assertEqual(client.get("/api/v1/me", cookies=fresh).status_code, 200)
            with patch.dict(os.environ, {"PTBE_E4_REVOCATION_LEDGER": str(root / "legacy-independent.db"),
                                      "PTBE_E4_REVOCATION_REALM": "legacy-realm",
                                      "PTBE_E4_REVOCATION_MIN_REVISION": "1", "APP_ENV": "test"}):
                with TestClient(create_app(str(restored)), base_url="https://testserver") as client:
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["A"]).status_code, 200)
                    self.assertEqual(client.get("/api/v1/me", cookies=cookies["B"]).status_code, 401)


if __name__ == "__main__":
    unittest.main()
