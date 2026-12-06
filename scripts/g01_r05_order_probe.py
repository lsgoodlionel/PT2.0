"""Disposable PG old-015 to 016 migrator/runtime order probe."""

import hashlib
import json
import os

from ptbe.db import Database


assert os.environ.get("PTBE_ROLE_TEST_DISPOSABLE") == "1"
owner_url = os.environ["PTBE_MIGRATOR_TEST_URL"]
runtime_url = os.environ["PTBE_DATABASE_URL"]
owner = Database.__new__(Database)
owner.path = owner_url
owner.postgres = True


def ledger():
    with owner.connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT version,checksum,applied_at FROM schema_migrations ORDER BY version")]


def fingerprint(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


before = ledger()
assert len(before) == 15 and before[-1]["version"] == "015_account_recovery"
try:
    Database(runtime_url, mode="runtime")
except RuntimeError:
    runtime_blocked_before_migration = True
else:
    raise AssertionError("runtime accepted incomplete 015 ledger")

with owner.transaction() as conn:
    conn.execute("UPDATE schema_migrations SET checksum=? WHERE version='015_account_recovery'",
                 ("0" * 64,))
try:
    Database(owner_url, mode="migrate")
except RuntimeError:
    migrator_rejected_bad_ledger = True
else:
    raise AssertionError("migrator accepted incorrect 015 checksum")
finally:
    with owner.transaction() as conn:
        conn.execute("UPDATE schema_migrations SET checksum=? WHERE version='015_account_recovery'",
                     (before[-1]["checksum"],))
assert ledger() == before

Database(owner_url, mode="migrate")
after = ledger()
assert len(after) == 16 and after[:15] == before
Database(runtime_url, mode="runtime")
Database(owner_url, mode="migrate")
assert ledger() == after
print(json.dumps({"status": "ok", "old_rows": 15, "new_rows": 16,
                  "old_ledger_sha256": fingerprint(before),
                  "old_rows_preserved": True, "restart_idempotent": True,
                  "runtime_blocked_before_migration": runtime_blocked_before_migration,
                  "migrator_rejected_bad_ledger": migrator_rejected_bad_ledger}, sort_keys=True))
