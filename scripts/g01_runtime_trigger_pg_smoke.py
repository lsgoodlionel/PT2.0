"""Disposable PG16 trigger identity and ledger startup probe; restores every mutation."""
import hashlib
import json
import os

import psycopg

from ptbe.db import Database


assert os.environ.get("PTBE_TRIGGER_TEST_DISPOSABLE") == "1"
url = os.environ["PTBE_DATABASE_URL"]
runtime_url = os.environ["PTBE_RUNTIME_DATABASE_URL"]
Database(runtime_url, mode="runtime")


def reject(label):
    try:
        Database(runtime_url, mode="runtime")
    except RuntimeError:
        return label
    raise AssertionError(label + " unexpectedly accepted")


with psycopg.connect(url, autocommit=True) as owner:
    ledger = owner.execute("SELECT version,checksum,applied_at FROM schema_migrations ORDER BY version").fetchall()
    assert len(ledger) == 16
    ledger_before = hashlib.sha256(repr(ledger).encode()).hexdigest()
    checks = []
    try:
        owner.execute("ALTER TABLE kb_source_review_events DISABLE TRIGGER kb_source_review_events_immutable")
        checks.append(reject("disabled_expected_trigger"))
    finally:
        owner.execute("ALTER TABLE kb_source_review_events ENABLE TRIGGER kb_source_review_events_immutable")
    try:
        owner.execute("ALTER TABLE kb_source_review_events ENABLE REPLICA TRIGGER kb_source_review_events_immutable")
        checks.append(reject("replica_only_trigger"))
    finally:
        owner.execute("ALTER TABLE kb_source_review_events ENABLE TRIGGER kb_source_review_events_immutable")
    try:
        owner.execute("DROP TRIGGER kb_source_review_events_immutable ON kb_source_review_events")
        owner.execute("CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OR DELETE "
                      "ON actors FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable()")
        checks.append(reject("same_name_wrong_relation"))
    finally:
        owner.execute("DROP TRIGGER IF EXISTS kb_source_review_events_immutable ON actors")
        owner.execute("CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OR DELETE "
                      "ON kb_source_review_events FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable()")
    try:
        owner.execute("DROP TRIGGER kb_source_review_events_immutable ON kb_source_review_events")
        owner.execute("CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OR DELETE "
                      "ON kb_source_review_events FOR EACH ROW WHEN (OLD.id = 'never') "
                      "EXECUTE FUNCTION kb_g01_immutable()")
        checks.append(reject("conditional_trigger"))
    finally:
        owner.execute("DROP TRIGGER kb_source_review_events_immutable ON kb_source_review_events")
        owner.execute("CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OR DELETE "
                      "ON kb_source_review_events FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable()")
    try:
        owner.execute("DROP TRIGGER kb_source_review_events_immutable ON kb_source_review_events")
        owner.execute("CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OF reason OR DELETE "
                      "ON kb_source_review_events FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable()")
        checks.append(reject("column_limited_update_trigger"))
    finally:
        owner.execute("DROP TRIGGER kb_source_review_events_immutable ON kb_source_review_events")
        owner.execute("CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OR DELETE "
                      "ON kb_source_review_events FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable()")
    try:
        owner.execute("CREATE OR REPLACE FUNCTION kb_g01_immutable() RETURNS trigger LANGUAGE plpgsql "
                      "AS $body$ BEGIN RETURN NEW; END; $body$")
        checks.append(reject("same_function_name_changed_body"))
    finally:
        owner.execute("CREATE OR REPLACE FUNCTION kb_g01_immutable() RETURNS trigger LANGUAGE plpgsql "
                      "AS $body$\nBEGIN\n  RAISE EXCEPTION 'immutable source review record';\nEND;\n$body$")
    original = owner.execute("SELECT checksum,applied_at FROM schema_migrations "
                             "WHERE version='016_g01_review_audit'").fetchone()
    try:
        owner.execute("DELETE FROM schema_migrations WHERE version='016_g01_review_audit'")
        checks.append(reject("missing_016"))
    finally:
        owner.execute("INSERT INTO schema_migrations(version,checksum,applied_at) VALUES (%s,%s,%s)",
                      ("016_g01_review_audit", *original))
    try:
        owner.execute("UPDATE schema_migrations SET checksum=%s WHERE version='016_g01_review_audit'",
                      ("0" * 64,))
        checks.append(reject("bad_016_checksum"))
    finally:
        owner.execute("UPDATE schema_migrations SET checksum=%s WHERE version='016_g01_review_audit'",
                      (original[0],))
    try:
        owner.execute("INSERT INTO schema_migrations(version,checksum) VALUES ('999_unknown','x')")
        checks.append(reject("extra_version"))
    finally:
        owner.execute("DELETE FROM schema_migrations WHERE version='999_unknown'")
    ledger_after = owner.execute("SELECT version,checksum,applied_at FROM schema_migrations ORDER BY version").fetchall()
    assert hashlib.sha256(repr(ledger_after).encode()).hexdigest() == ledger_before
Database(runtime_url, mode="runtime")
print(json.dumps({"status": "ok", "baseline_and_restore": True, "checks": checks,
                  "ledger_rows": 16, "ledger_unchanged": True}, sort_keys=True))
