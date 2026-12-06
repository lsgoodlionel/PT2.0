"""Isolated HTTP recovery contract; no outbound mail or numbered migration."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from ptbe.app import create_app


class RecoveryHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db_path = self.root / "candidate.sqlite3"
        self.capture_path = self.root / "capture.jsonl"
        self.env = patch.dict(os.environ, {
            "PTBE_RECOVERY_CANDIDATE": "1",
            "PTBE_RECOVERY_RATE_KEY": secrets.token_urlsafe(48),
            "PTBE_RECOVERY_EMAIL_LIMIT": "5",
            "PTBE_RECOVERY_NETWORK_LIMIT": "30",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app = create_app(str(self.db_path), mail_capture_path=str(self.capture_path))
        self.db = self.app.state.database
        self.client = TestClient(self.app)
        self.db.add_password_account("verified", "verified@example.test", "InitialPassword123!")
        self.db.add_password_account("pending", "pending@example.test", "InitialPassword123!")
        self.db.add_password_account("disabled", "disabled@example.test", "InitialPassword123!")
        with self.db.transaction() as conn:
            conn.execute("UPDATE accounts SET email_verified_at='2026-01-01T00:00:00Z' "
                         "WHERE actor_id IN ('verified','disabled')")
            conn.execute("UPDATE actors SET active=0 WHERE id='disabled'")

    def _request(self, email):
        return self.client.post("/api/v1/auth/request-recovery", json={"email": email})

    def _challenge(self):
        return json.loads(self.capture_path.read_text().splitlines()[-1])["challenge"]

    def test_default_route_absent_and_openapi_anonymous(self):
        self.assertIn("/api/v1/auth/request-recovery", self.app.openapi()["paths"])
        self.assertNotIn("security", self.app.openapi()["paths"]["/api/v1/auth/request-recovery"]["post"])
        success = self.app.openapi()["paths"]["/api/v1/auth/request-recovery"]["post"]["responses"]["202"]
        self.assertIn("$ref", success["content"]["application/json"]["schema"])
        with patch.dict(os.environ, {"PTBE_RECOVERY_CANDIDATE": "0"}):
            other = create_app(str(self.root / "off.sqlite3"))
        self.assertNotIn("/api/v1/auth/request-recovery", other.openapi()["paths"])

    def test_account_states_same_response_only_verified_captured(self):
        for email in ("missing@example.test", "pending@example.test", "disabled@example.test", "verified@example.test"):
            response = self._request(email)
            self.assertEqual((response.status_code, response.json()), (202, {"accepted": True}))
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(len(self.capture_path.read_text().splitlines()), 1)
        self.assertEqual(self.capture_path.stat().st_mode & 0o077, 0)

    def test_same_origin_and_no_open_redirect_fields(self):
        for headers in ({"Origin": "https://elsewhere.test"}, {"Sec-Fetch-Site": "cross-site"}):
            response = self.client.post("/api/v1/auth/request-recovery", json={"email": "verified@example.test"}, headers=headers)
            self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/v1/auth/request-recovery", json={"email": "verified@example.test", "return_url": "https://elsewhere.test"})
        self.assertEqual(response.status_code, 422)
        self.assertFalse(self.capture_path.exists())

    def test_configured_email_and_network_limits(self):
        with patch.dict(os.environ, {"PTBE_RECOVERY_EMAIL_LIMIT": "1", "PTBE_RECOVERY_NETWORK_LIMIT": "2"}):
            app = create_app(str(self.root / "limited.sqlite3"), mail_capture_path=str(self.root / "limited.jsonl"))
        client = TestClient(app)
        self.assertEqual(client.post("/api/v1/auth/request-recovery", json={"email": "same@example.test"}).status_code, 202)
        self.assertEqual(client.post("/api/v1/auth/request-recovery", json={"email": "same@example.test"}).status_code, 429)
        self.assertEqual(client.post("/api/v1/auth/request-recovery", json={"email": "new@example.test"}).status_code, 429)

    def test_success_revokes_sessions_clears_cookies_requires_login(self):
        self.db.add_session("verified", "old-session", "csrf-old", "2099-01-01T00:00:00Z")
        self.assertEqual(self._request("verified@example.test").status_code, 202)
        challenge = self._challenge()
        self.client.cookies.set("pt_session", "old-session")
        self.client.cookies.set("pt_csrf", "csrf-old")
        response = self.client.post("/api/v1/auth/complete-recovery", json={"email": "verified@example.test", "challenge": challenge, "new_password": "ReplacementPassword123!"})
        self.assertEqual((response.status_code, response.json()), (200, {"recovered": True, "requires_login": True}))
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        cookie_headers = response.headers.get_list("set-cookie")
        self.assertTrue(any(header.startswith("pt_session=") and "Max-Age=0" in header for header in cookie_headers))
        self.assertTrue(any(header.startswith("pt_csrf=") and "Max-Age=0" in header for header in cookie_headers))
        with self.db.connection() as conn:
            old = conn.execute("SELECT revoked FROM sessions WHERE session_hash=?", (hashlib.sha256(b"old-session").hexdigest(),)).fetchone()
            epoch = conn.execute("SELECT auth_epoch FROM actors WHERE id='verified'").fetchone()
        self.assertEqual(old["revoked"], 1)
        self.assertEqual(epoch["auth_epoch"], 2)
        old_client = TestClient(self.app)
        old_client.cookies.set("pt_session", "old-session")
        self.assertEqual(old_client.get("/api/v1/me").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/complete-recovery", json={"email": "verified@example.test", "challenge": challenge, "new_password": "ReplacementPassword123!"}).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/login", json={"email": "verified@example.test", "password": "ReplacementPassword123!"}).status_code, 200)

    def test_invalid_challenge_and_no_mail_capture(self):
        result = self.client.post("/api/v1/auth/complete-recovery", json={
            "email": "missing@example.test", "challenge": "wrong", "new_password": "ReplacementPassword123!"})
        self.assertEqual((result.status_code, result.json()["error"]["code"]), (401, "RECOVERY_INVALID"))
        with patch.dict(os.environ, {"PTBE_RECOVERY_CANDIDATE": "1"}):
            app = create_app(str(self.root / "no-mail.sqlite3"))
        unavailable = TestClient(app).post("/api/v1/auth/request-recovery", json={"email": "missing@example.test"})
        self.assertEqual((unavailable.status_code, unavailable.json()["error"]["code"]),
                         (503, "RECOVERY_UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()
