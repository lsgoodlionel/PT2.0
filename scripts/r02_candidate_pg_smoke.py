"""Disposable PG privilege negatives with guaranteed restoration."""
import json
import os

import psycopg

assert os.environ.get("PTBE_R02_DISPOSABLE") == "1"
owner_url = os.environ["PTBE_DATABASE_URL"]
runtime_url = "postgresql://pt2_runtime:" + os.environ["RUNTIME_PASSWORD"] + "@db:5432/pt2"
os.environ["PTBE_DATABASE_URL"] = runtime_url
os.environ["PTBE_DATABASE_MODE"] = "runtime"
os.environ["PTBE_SOURCE_READ_CANDIDATE"] = "1"
os.environ["PTBE_G01_READWRITE_CANDIDATE"] = "1"
os.environ["PTBE_G01_WRITE_CANDIDATE"] = "1"
os.environ["PTBE_R02_READINESS_CANDIDATE"] = "1"

from api.entrypoint import app  # noqa: E402
from api.r02_readiness import check_candidate  # noqa: E402

db = app.state.database


def status():
    return check_candidate(app, db)


initial = status()
assert initial["slice_ok"] and not initial["ready"] and initial["uncovered_routes"] > 0
cases = {}
with psycopg.connect(owner_url, autocommit=True) as owner:
    try:
        owner.execute("REVOKE SELECT ON sessions FROM pt2_runtime")
        cases["missing_auth_read"] = not status()["slice_ok"]
    finally:
        owner.execute("GRANT SELECT ON sessions TO pt2_runtime")
    assert status()["slice_ok"]
    try:
        owner.execute("REVOKE UPDATE(revoked) ON sessions FROM pt2_runtime")
        cases["missing_auth_dml_column"] = not status()["slice_ok"]
    finally:
        owner.execute("GRANT UPDATE(revoked) ON sessions TO pt2_runtime")
    assert status()["slice_ok"]
    try:
        owner.execute("ALTER TABLE accounts RENAME COLUMN email_verified_at TO r02_hidden_column")
        cases["missing_auth_column"] = not status()["slice_ok"]
    finally:
        owner.execute("ALTER TABLE accounts RENAME COLUMN r02_hidden_column TO email_verified_at")
    assert status()["slice_ok"]
    assert owner.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 16
    assert sum(owner.execute("SELECT count(*) FROM " + t).fetchone()[0]
               for t in ("concepts", "relations", "sources")) == 0
    cases["no_public_insert"] = not owner.execute(
        "SELECT has_table_privilege('pt2_runtime','public.concepts','INSERT')").fetchone()[0]
    cases["no_schema_create"] = not owner.execute(
        "SELECT has_schema_privilege('pt2_runtime','public','CREATE')").fetchone()[0]
assert all(cases.values()), cases
print(json.dumps({"status": "ok", "initial_slice": True,
                  "global_ready": False, "uncovered_routes": initial["uncovered_routes"],
                  "negative_cases": cases, "restored": True, "public_rows": 0,
                  "ledger": 16}, sort_keys=True))
