"""Independent disposable R02 privilege/column negative probe.

This checks the candidate slice, which intentionally cannot make the full
application ready while registered routes remain uncovered.
"""

import hashlib
import json
import os

import psycopg

from api.entrypoint import app
from api.r02_readiness import check_candidate


assert os.environ.get("PTBE_R02_ENG_DISPOSABLE") == "1"
assert os.environ.get("PTBE_DATABASE_MODE") == "runtime"
assert os.environ.get("PTBE_R02_READINESS_CANDIDATE") == "1"
database = app.state.database
owner_url = os.environ["PTBE_MIGRATOR_TEST_URL"]


def slice_status():
    return check_candidate(app, database)


def ledger_fingerprint(owner):
    rows = owner.execute("SELECT version,checksum,applied_at FROM schema_migrations ORDER BY version").fetchall()
    assert len(rows) == 16
    return hashlib.sha256(repr(rows).encode()).hexdigest()


initial = slice_status()
assert initial == {"slice_ok": True, "uncovered_routes": 44, "ready": False}
rejected = []
with psycopg.connect(owner_url, autocommit=True) as owner:
    before = ledger_fingerprint(owner)
    for label, negative, restore in (
        ("auth_select_revoked", "REVOKE SELECT ON sessions FROM pt2_runtime",
         "GRANT SELECT ON sessions TO pt2_runtime"),
        ("g01_select_revoked", "REVOKE SELECT ON kb_source_review_events FROM pt2_runtime",
         "GRANT SELECT ON kb_source_review_events TO pt2_runtime"),
        ("auth_dml_column_revoked", "REVOKE UPDATE(attempts) ON login_failures FROM pt2_runtime",
         "GRANT UPDATE(attempts) ON login_failures TO pt2_runtime"),
        ("auth_column_missing", "ALTER TABLE accounts RENAME COLUMN email_verified_at TO email_verified_at_hidden",
         "ALTER TABLE accounts RENAME COLUMN email_verified_at_hidden TO email_verified_at"),
    ):
        owner.execute(negative)
        try:
            result = slice_status()
            assert result["slice_ok"] is False and result["ready"] is False, label
            rejected.append(label)
        finally:
            owner.execute(restore)
        assert slice_status() == initial, label + " did not restore"
    assert ledger_fingerprint(owner) == before
print(json.dumps({"status": "ok", "baseline": initial, "rejected": rejected,
                  "restored": True, "ledger_unchanged": True,
                  "production_ready_claim": False}, sort_keys=True))
