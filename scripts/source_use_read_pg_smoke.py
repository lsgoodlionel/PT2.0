"""One-time PG 001-014 source-rights read check."""
import hashlib
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database
from ptbe.source_use_decisions import canonical, digest


def assert_true(value, label, checks):
    if not value:
        raise AssertionError(label)
    checks.append(label)


def fingerprint(conn):
    names = ("concepts", "relations", "sources", "audit", "kb_source_use_decisions",
             "kb_source_version_records", "kb_source_rights_credentials",
             "kb_source_decision_credentials", "kb_source_reviewer_grant_events",
             "kb_source_decision_attestations", "schema_migrations")
    return hashlib.sha256(canonical([(name, [
        {key: str(value) if not isinstance(value, (str, int, float, bool, type(None)))
         else value for key, value in dict(row).items()}
        for row in conn.execute("SELECT * FROM " + name + " ORDER BY 1")])
        for name in names]).encode()).hexdigest()


def main():
    dsn = os.environ["PT2_SOURCE_READ_PG"]
    db = Database(dsn)
    checks = []
    with db.connection() as conn:
        assert_true(conn.execute("SELECT COUNT(*) AS n FROM kb_source_version_records")
                    .fetchone()["n"] == 0, "new_tables_empty", checks)
        assert_true(conn.execute("SELECT COUNT(*) AS n FROM schema_migrations")
                    .fetchone()["n"] == 14, "migrations_001_014_verified", checks)
    source = {"code": "S1", "identifier": "work-id", "locator": "archive://source",
              "source_version_ref": "work-v1", "version_locator": "archive://source-v1",
              "material_scope": "pages-1-2", "territory": "CN",
              "license": "declared", "use_conditions": "public-site"}
    source_sha = digest(source)
    start = "2026-12-01T00:00:00Z"
    with db.transaction() as conn:
        for actor_id in ("author", "reviewer", "viewer", "grant-admin"):
            conn.execute("INSERT INTO actors(id) VALUES (?)", (actor_id,))
            conn.execute("INSERT INTO accounts VALUES (?,?,?,?,?)",
                         (actor_id, actor_id + "@example.invalid", "unused", start, start))
        conn.execute("INSERT INTO role_grants VALUES (?,?,?,?)",
                     ("reviewer", "source_rights_reviewer", "domain-a", None))
        conn.execute("INSERT INTO role_grants VALUES (?,?,?,?)",
                     ("grant-admin", "knowledge_admin", "*", None))
        conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                     ("P0", "b" * 64, canonical({"package_version": "v0.3",
                                                 "digest_sha256": "b" * 64}),
                      "candidate_unreviewed", start))
        conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                     ("P1", "a" * 64, canonical({"package_version": "v0.4",
                                                 "digest_sha256": "a" * 64,
                                                 "base_package_id": "P0",
                                                 "base_digest_sha256": "b" * 64,
                                                 "base_package_version": "v0.3"}),
                      "candidate_unreviewed", start))
        conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                     ("P1", "sources", 0, "S1", canonical(source)))
        conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                     ("P1", "concepts", 0, "C1",
                      canonical({"code": "C1", "domain_codes": ["domain-a"],
                                 "source_codes": ["S1"]})))
        conn.execute("INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)",
                     ("P1", "a" * 64, "author", '["domain-a"]', "pending_professional", start))
        conn.execute("INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     ("D1", "P1", "a" * 64, "S1", source_sha, "work-v1",
                      "public_display", "allow", "reviewer",
                      '[{"authority_ref":"legacy-text"}]', "synthetic", start,
                      None, start, None))
    db.add_session("reviewer", "reviewer-session", "csrf", "2099-01-01T00:00:00Z")
    db.add_session("viewer", "viewer-session", "csrf", "2099-01-01T00:00:00Z")
    os.environ["PTBE_SOURCE_READ_CANDIDATE"] = "1"
    app = create_app(dsn)
    path = "/api/v1/ops/kb/packages/P1/sources/S1/uses/public_display/eligibility"
    with TestClient(app) as client:
        with db.connection() as conn:
            before = fingerprint(conn)
        client.cookies.set("pt_session", "reviewer-session")
        old = client.get(path)
        assert_true(old.status_code == 200 and old.json()["reason_code"] ==
                    "source_version_unverified", "old_012_denied", checks)
        client.cookies.set("pt_session", "viewer-session")
        hidden = client.get(path)
        assert_true(hidden.status_code == 404 and hidden.json()["error"]["code"] ==
                    "RESOURCE_NOT_FOUND", "wrong_role_hidden", checks)
        with db.connection() as conn:
            assert_true(fingerprint(conn) == before, "reads_zero_write", checks)
        with db.transaction() as conn:
            conn.execute("INSERT INTO kb_source_version_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("V1", "P1", "a" * 64, "S1", source_sha, "work-v1",
                          "archive://source-v1", "c" * 64, "d" * 64,
                          "reviewer", start, None))
            conn.execute("INSERT INTO kb_source_rights_credentials VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("E1", "V1", source_sha, "public_display", "pages-1-2",
                          "public-site", "CN", "e" * 64, "rights-holder",
                          "archive://rights", "f" * 64, "reviewer", start,
                          start, None, None))
            conn.execute("INSERT INTO kb_source_decision_credentials VALUES (?,?,?)",
                         ("D1", "E1", "e" * 64))
            conn.execute("INSERT INTO kb_source_reviewer_grant_events VALUES (?,?,?,?,?,?,?,?,?)",
                         (1, "reviewer", "domain-a", "source_rights_reviewer",
                          "grant", "grant-proof", "grant-admin", start, None))
            conn.execute("INSERT INTO kb_source_decision_attestations VALUES (?,?,?,?)",
                         ("D1", "reviewer", "no_conflict", start))
        client.cookies.set("pt_session", "reviewer-session")
        display = client.get(path)
        export = client.get(path.replace("public_display", "export"))
        assert_true(display.status_code == 200 and display.json()["allowed"] and
                    not display.json()["publishable"], "synthetic_display_only", checks)
        assert_true(export.status_code == 200 and not export.json()["allowed"] and
                    export.json()["reason_code"] == "source_use_decision_missing",
                    "display_not_export", checks)
        with db.connection() as conn:
            before = fingerprint(conn)
        with db.transaction() as conn:
            conn.execute("UPDATE kb_source_rights_credentials SET revoked_at=? WHERE id='E1'",
                         (start,))
        revoked = client.get(path)
        assert_true(revoked.status_code == 200 and not revoked.json()["allowed"],
                    "revoke_next_read_denied", checks)
        with db.connection() as conn:
            after = fingerprint(conn)
        assert_true(before != after, "revoke_only_is_write", checks)
        assert_true(client.get("/api/v1/openapi.json").status_code == 200,
                    "openapi_available", checks)
    with db.connection() as conn:
        assert_true(all(conn.execute("SELECT COUNT(*) AS n FROM " + table).fetchone()["n"] == 0
                        for table in ("concepts", "relations", "sources")),
                    "public_knowledge_zero", checks)
    print(json.dumps({"status": "ok", "checks": len(checks), "labels": checks,
                      "publication_enabled": False}, sort_keys=True))


if __name__ == "__main__":
    main()
