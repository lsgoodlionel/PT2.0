"""Disposable PostgreSQL smoke for numbered migration 015 recovery HTTP."""
import json
import os
from pathlib import Path
import secrets
import tempfile

from fastapi.testclient import TestClient

from ptbe.app import create_app


def main():
    dsn = os.environ["PTBE_DATABASE_URL"]
    os.environ["PTBE_RECOVERY_CANDIDATE"] = "1"
    os.environ["PTBE_RECOVERY_RATE_KEY"] = secrets.token_urlsafe(48)
    with tempfile.TemporaryDirectory() as directory:
        capture = Path(directory) / "captured.jsonl"
        app = create_app(dsn, mail_capture_path=str(capture))
        db = app.state.database
        db.add_password_account("account", "account@example.test", "InitialPassword123!")
        with db.transaction() as conn:
            conn.execute("UPDATE accounts SET email_verified_at='2026-01-01T00:00:00Z' WHERE actor_id='account'")
        db.add_session("account", "before", "csrf", "2099-01-01T00:00:00Z")
        client = TestClient(app)
        missing = client.post("/api/v1/auth/request-recovery", json={"email": "missing@example.test"})
        request = client.post("/api/v1/auth/request-recovery", json={"email": "account@example.test"})
        assert missing.status_code == request.status_code == 202
        assert missing.json() == request.json() == {"accepted": True}
        token = json.loads(capture.read_text().splitlines()[-1])["challenge"]
        completed = client.post("/api/v1/auth/complete-recovery", json={
            "email": "account@example.test", "challenge": token,
            "new_password": "ReplacementPassword123!"})
        assert completed.status_code == 200 and completed.json()["requires_login"]
        with db.connection() as conn:
            assert conn.execute("SELECT revoked FROM sessions WHERE actor_id='account'").fetchone()["revoked"] == 1
            assert conn.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()["n"] == 15
            assert all(conn.execute("SELECT COUNT(*) AS n FROM " + table).fetchone()["n"] == 0
                       for table in ("concepts", "relations", "sources"))
        print(json.dumps({"status": "ok", "checks": 4,
                          "labels": ["same_202", "challenge_completed", "sessions_revoked",
                                     "candidate_001_015_public_zero"]}))


if __name__ == "__main__":
    main()
