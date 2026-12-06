"""Disposable PostgreSQL proof for read-only source-rights snapshots.

Requires PT2_SNAPSHOT_DSN pointing at a throwaway PostgreSQL instance.
Creates only be_source_snapshot test tables; never touches product tables.
"""
import hashlib
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from postgres_snapshot_adapter import _PgReader, evaluate_from_postgres
from snapshot_adapter import _read


NOW = "2026-12-05T12:00:00Z"
START = "2026-12-01T00:00:00Z"


def connect():
    conn = psycopg.connect(os.environ["PT2_SNAPSHOT_DSN"], autocommit=True,
                           row_factory=dict_row)
    conn.execute("SET search_path TO be_source_snapshot,pg_catalog")
    return conn


def insert(conn, table, values):
    placeholders = ",".join("%s" for _ in values)
    conn.execute("INSERT INTO " + table + " VALUES (" + placeholders + ")", values)


def fingerprint(conn, schema):
    tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s ORDER BY tablename",
                          (schema,)).fetchall()
    payload = []
    for table in tables:
        name = table["tablename"]
        rows = conn.execute('SELECT * FROM "' + schema + '"."' + name + '"').fetchall()
        payload.append([name, sorted(json.dumps(row, sort_keys=True, default=str)
                                     for row in rows)])
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def check(condition, label, findings):
    if not condition:
        raise AssertionError(label)
    findings.append(label)


def main():
    findings = []
    with connect() as conn:
        check(conn.execute("SELECT COUNT(*) AS n FROM pg_tables WHERE schemaname='be_source_snapshot'")
              .fetchone()["n"] == 0, "new_isolated_schema", findings)
        conn.execute("CREATE SCHEMA be_source_snapshot")
        schema = Path(__file__).with_name("synthetic_schema.sql").read_text()
        for statement in schema.split(";"):
            if statement.strip():
                conn.execute(statement)
        public_before = fingerprint(conn, "public")
        insert(conn, "sim_baselines", ("P0", "b" * 64, "v0.3"))
        insert(conn, "sim_packages", ("P1", "a" * 64, "P0", "b" * 64,
                                      "v0.3", "S1", "c" * 64, "work-v1",
                                      "archive://source-v1", "domain-a", "author",
                                      "pages-1-2", "CN"))
        insert(conn, "kb_source_use_decisions", ("D1", "P1", "a" * 64, "S1",
                                                  "c" * 64, "work-v1", "public_display",
                                                  "allow", "reviewer", START, None, None,
                                                  '[{"authority_ref":"legacy-free-text"}]'))
        insert(conn, "sim_accounts", ("reviewer", 1, START))

        def evaluate(use="public_display"):
            before = fingerprint(conn, "be_source_snapshot")
            result = evaluate_from_postgres(conn, "P1", use, NOW)
            check(fingerprint(conn, "be_source_snapshot") == before,
                  "read_tables_unchanged_" + str(len(findings)), findings)
            return result

        check(evaluate().reason == "source_version_unverified",
              "legacy_012_not_rights_proof", findings)
        insert(conn, "sim_source_versions", ("V1", "P1", "a" * 64, "S1", "c" * 64,
                                             "work-v1", "archive://source-v1", "e" * 64,
                                             "f" * 64, "version-checker", START, None))
        check(evaluate().reason == "reviewer_authority_unverified",
              "version_alone_not_grant", findings)
        insert(conn, "sim_rights_evidence", ("E1", "V1", "c" * 64,
                                             "public_display", "pages-1-2", "public-site",
                                             "CN", "d" * 64, "rights-holder",
                                             "archive://rights-v1", "1" * 64,
                                             "rights-checker", START, "verified",
                                             START, None, None))
        insert(conn, "sim_decision_evidence", ("D1", "E1", "d" * 64))
        insert(conn, "sim_role_events", (1, "reviewer", "domain-a",
                                         "source_rights_reviewer", "grant",
                                         "grant-proof", "grant-admin", START, None))
        insert(conn, "sim_decision_attestations", ("D1", "no_conflict"))
        check(evaluate().allowed, "synthetic_display_allow", findings)
        check(evaluate("export").reason == "source_use_decision_missing",
              "display_does_not_grant_export", findings)

        conn.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        try:
            try:
                conn.execute("UPDATE sim_accounts SET active=0 WHERE actor_id='reviewer'")
            except psycopg.errors.ReadOnlySqlTransaction:
                findings.append("postgres_read_only_enforced")
            else:
                raise AssertionError("read-only transaction accepted UPDATE")
        finally:
            conn.execute("ROLLBACK")

        reader = connect()
        writer = connect()
        try:
            reader.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            check(_read(_PgReader(reader), "P1", "public_display", NOW).allowed,
                  "snapshot_initial_allow", findings)
            writer.execute("UPDATE sim_rights_evidence SET revoked_at=%s WHERE evidence_id='E1'",
                           (NOW,))
            check(_read(_PgReader(reader), "P1", "public_display", NOW).allowed,
                  "same_snapshot_stable_after_revoke", findings)
            reader.execute("ROLLBACK")
            check(evaluate().reason == "authority_evidence_unverified",
                  "new_snapshot_sees_revoke", findings)
        finally:
            if not reader.closed:
                reader.execute("ROLLBACK")
            reader.close()
            writer.close()
        check(fingerprint(conn, "public") == public_before,
              "public_schema_zero_write", findings)
        print(json.dumps({"status": "ok", "checks": len(findings),
                          "labels": findings, "public_unchanged": True}, sort_keys=True))


if __name__ == "__main__":
    main()
