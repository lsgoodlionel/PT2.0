"""Disposable 015 to 016 storage upgrade probe, including both fault positions."""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

from ptbe.db import Database


NEW_TABLES = ("kb_source_review_events", "kb_source_write_audit_events")
VERSION = "016_g01_review_audit"


def snapshot(db):
    with db.connection() as conn:
        if db.postgres:
            names = [row["table_name"] for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE "
                "table_schema='public' AND table_type='BASE TABLE'")]
        else:
            names = [row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
        result = {}
        for name in sorted(set(names) - set(NEW_TABLES) - {"g01_sqlite_migrations", "sqlite_sequence"}):
            query = ("SELECT * FROM schema_migrations WHERE version <> '016_g01_review_audit'"
                     if db.postgres and name == "schema_migrations" else f"SELECT * FROM {name}")
            result[name] = sorted(json.dumps(dict(row), sort_keys=True, default=str)
                                  for row in conn.execute(query))
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest(), len(result)


def seed(db, mode):
    if mode == "upgrade":
        with db.transaction() as conn:
            conn.execute("INSERT INTO actors(id,active,read_level,auth_epoch) VALUES ('g01-synthetic',1,1,1)")
            conn.execute("INSERT INTO accounts(actor_id,email,password_hash,created_at,email_verified_at) "
                         "VALUES ('g01-synthetic','g01-storage@example.invalid','synthetic',"
                         "'2026-12-05T00:00:00Z','2026-12-05T00:00:00Z')")
            conn.execute("INSERT INTO kb_staging_packages(package_id,digest_sha256,manifest_json,state,created_at) "
                         "VALUES ('G01-STORAGE-SYN',?,'{}','candidate_unreviewed','2026-12-05T00:00:00Z')",
                         ("a" * 64,))
            conn.execute("INSERT INTO kb_source_use_decisions "
                         "(id,package_id,package_digest_sha256,source_code,source_record_sha256,"
                         "source_version_ref,use_code,decision,actor_id,authority_evidence_refs_json,"
                         "reason,valid_from,valid_until,decided_at,supersedes_decision_id) "
                         "VALUES ('g01-legacy','G01-STORAGE-SYN',?,'SYN-S01',?,'legacy-version',"
                         "'public_display','allow','g01-synthetic','[]','legacy synthetic text',"
                         "'2026-12-05T00:00:00Z',NULL,'2026-12-05T00:00:00Z',NULL)",
                         ("a" * 64, "b" * 64))
            conn.execute("INSERT INTO kb_source_version_records "
                         "(id,package_id,package_digest_sha256,source_code,source_record_sha256,"
                         "source_version_ref,version_locator,content_sha256,version_proof_sha256,"
                         "verified_by_actor_id,checked_at,revoked_at) "
                         "VALUES ('g01-version','G01-STORAGE-SYN',?,'SYN-S01',?,'synthetic-v1',"
                         "'synthetic-locator',?,?,'g01-synthetic','2026-12-05T00:00:00Z',NULL)",
                         ("a" * 64, "b" * 64, "c" * 64, "d" * 64))
            conn.execute("INSERT INTO account_recovery_rate_limits "
                         "(bucket_kind,bucket_key,attempts,window_started_at,blocked_until) "
                         "VALUES ('request_email',?,1,'2026-12-05T00:00:00Z',NULL)", ("e" * 64,))
    digest, tables = snapshot(db)
    print(json.dumps({"phase": "seed", "mode": mode, "old_sha256": digest,
                      "old_table_count": tables}, sort_keys=True))


def probe(db_url, engine, expected):
    from ptbe.db import _apply_postgres_g01_review_audit, _apply_sqlite_g01_review_audit
    db = Database.__new__(Database)
    db.path = db_url
    db.postgres = engine == "postgresql"
    before, old_tables = snapshot(db)
    assert before == expected
    source = (Path(__file__).resolve().parents[1] / "api" / engine.replace("postgresql", "postgres") /
              "016_g01_review_audit.sql").read_bytes()
    checksum = hashlib.sha256(source).hexdigest()

    for fault in ("after_ddl", "after_ledger"):
        def fail(stage):
            if stage == fault:
                raise RuntimeError("injected G01 storage fault")
        try:
            if db.postgres:
                with db.transaction() as conn:
                    _apply_postgres_g01_review_audit(conn, source, checksum, fail)
            else:
                with db.connection() as conn:
                    _apply_sqlite_g01_review_audit(conn, source, fail)
        except RuntimeError as exc:
            assert str(exc) == "injected G01 storage fault"
        else:
            raise AssertionError("fault injection did not interrupt migration")
        assert snapshot(db)[0] == before
        with db.connection() as conn:
            if db.postgres:
                assert conn.execute("SELECT count(*) AS n FROM schema_migrations").fetchone()["n"] == 15
                assert conn.execute("SELECT to_regclass('kb_source_review_events') AS r").fetchone()["r"] is None
            else:
                assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='g01_sqlite_migrations'").fetchone()
                assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='kb_source_review_events'").fetchone()

    upgraded = Database(db_url)
    assert snapshot(upgraded)[0] == before
    restarted = Database(db_url)
    assert snapshot(restarted)[0] == before
    with restarted.connection() as conn:
        ledger = "schema_migrations" if db.postgres else "g01_sqlite_migrations"
        count = conn.execute(f"SELECT count(*) AS n FROM {ledger}").fetchone()["n"]
        assert count == (16 if db.postgres else 1)
        row = conn.execute(f"SELECT checksum FROM {ledger} WHERE version=?", (VERSION,)).fetchone()
        assert row["checksum"] == checksum
        for table in NEW_TABLES:
            assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0
        if db.postgres:
            assert conn.execute("SELECT count(*) AS n FROM pg_trigger WHERE "
                                "tgname LIKE 'kb_source_%%_immutable'").fetchone()["n"] == 6
        else:
            assert conn.execute("SELECT count(*) AS n FROM sqlite_master WHERE type='trigger' AND "
                                "(name LIKE 'kb_source_%_no_update' OR name LIKE 'kb_source_%_no_delete')"
                                ).fetchone()["n"] == 12
    print(json.dumps({"phase": "verify", "engine": engine, "old_sha256": before,
                      "old_table_count": old_tables, "ledger_count": count,
                      "faults_rolled_back": ["after_ddl", "after_ledger"],
                      "restart_idempotent": True, "new_tables_empty": True}, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--mode", choices=("upgrade", "empty"), required=True)
    parser.add_argument("--phase", choices=("seed", "verify"), required=True)
    parser.add_argument("--expected")
    args = parser.parse_args()
    if args.phase == "seed":
        seed(Database(args.database), args.mode)
    else:
        assert args.expected
        probe(args.database, "postgresql" if args.database.startswith("postgresql://") else "sqlite",
              args.expected)
