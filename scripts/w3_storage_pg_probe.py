"""Synthetic-only migration seed and fingerprint for a disposable Compose database."""

import argparse
from hashlib import sha256
import json
import os
import secrets


parser = argparse.ArgumentParser()
parser.add_argument("mode", choices=("seed", "fingerprint", "assert-refusal"))
args = parser.parse_args()
assert os.environ.get("PT2_PROJECT_NAME", "").startswith("pt2_ci_")
url = os.environ["PTBE_DATABASE_URL"]

if args.mode == "seed":
    from ptbe.db import Database

    db = Database(url)
    db.add_actor("w3-synthetic-actor", secrets.token_hex(20), read_level=1)
    db.add_taxonomy("life", "合成生活", "w3-root")
    db.add_category("w3-root", "W3.ROOT", "life", None, "合成根", 0)
    db.add_published_concept("w3-concept", "general", "合成概念", "合成正文")
    db.place_concept("w3-concept", "w3-root")
    db.add_source("w3-source", "合成来源")
    db.attach_source("w3-concept", "w3-source")
    db.grant_role("w3-synthetic-actor", "knowledge_editor", "*")
    with db.transaction() as conn:
        conn.execute("INSERT INTO kb_staging_packages"
                     "(package_id,digest_sha256,manifest_json,state,created_at)"
                     " VALUES (?,?,?,?,?)",
                     ("w3-synthetic-package", "a" * 64, "{}", "candidate_unreviewed", "2026-01-01T00:00:00Z"))
    print("synthetic 011/012 seed inserted; no credentials emitted")
elif args.mode == "assert-refusal":
    from ptbe.db import Database
    from ptbe.kb_staging import PackageRejected, assert_publishable

    db = Database(url)
    try:
        assert_publishable(db, "w3-synthetic-package")
    except PackageRejected as exc:
        assert str(exc) == "server_package_reviews_missing_publication_blocked"
    else:
        raise AssertionError("publication unexpectedly allowed")
    with db.connection() as conn:
        for table in ("kb_source_use_decisions", "kb_relation_review_decisions",
                      "kb_relation_vocabulary_versions", "kb_relation_vocabulary_decisions"):
            assert conn.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"] == 0
    print("staging preserved; publication and approval remain blocked")
else:
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(url, row_factory=dict_row) as conn:
        names = [row["table_name"] for row in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name")]
        result = {"tables": {}, "migration_versions": []}
        for name in names:
            assert name.replace("_", "").isalnum()
            rows = [dict(row) for row in conn.execute('SELECT * FROM "' + name + '"')]
            rows.sort(key=lambda row: json.dumps(row, ensure_ascii=False, default=str,
                                                 sort_keys=True))
            data = json.dumps(rows, ensure_ascii=False, default=str, sort_keys=True,
                              separators=(",", ":")).encode()
            result["tables"][name] = {"count": len(rows), "sha256": sha256(data).hexdigest()}
        result["migration_versions"] = [row["version"] for row in conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version")]
        result["ledger_sha256"] = result["tables"]["schema_migrations"]["sha256"]
        for head in ("011", "012"):
            rows = [dict(row) for row in conn.execute(
                "SELECT version,checksum,applied_at FROM schema_migrations "
                "WHERE version <= %s ORDER BY version", (head + "_zzzz",))]
            data = json.dumps(rows, default=str, sort_keys=True,
                              separators=(",", ":")).encode()
            result["old_" + head + "_ledger_sha256"] = sha256(data).hexdigest()
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
