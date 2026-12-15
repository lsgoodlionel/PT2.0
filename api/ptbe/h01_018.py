"""Atomic 018 storage migration; H01 remains off until separate service gates pass."""

import hashlib
import sqlite3
from datetime import datetime, timezone


VERSION = "018_h01_delivery"
REQUIRED = {"delivery_id", "actor_id", "purpose", "generation", "recipient_email",
            "code_hash", "ciphertext", "key_id", "state", "receipt_digest"}


def apply_postgres_018(conn, source, checksum, fault_hook=None):
    """Caller owns the PostgreSQL migration advisory lock and transaction."""
    conn.raw.execute(source.decode("utf-8"))
    if fault_hook:
        fault_hook("after_ddl")
    conn.execute("INSERT INTO schema_migrations(version,checksum) VALUES (?,?)",
                 (VERSION, checksum))
    if fault_hook:
        fault_hook("after_ledger")


def verify_postgres_018(conn):
    table = conn.execute("SELECT to_regclass('public.h01_delivery') AS object_name").fetchone()
    index = conn.execute("SELECT to_regclass('public.h01_delivery_active_actor') AS object_name").fetchone()
    if not table or table["object_name"] is None or not index or index["object_name"] is None:
        return False
    rows = conn.execute("SELECT column_name,data_type FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name='h01_delivery'").fetchall()
    columns = {row["column_name"]: row["data_type"] for row in rows}
    detail = conn.execute("SELECT i.indisunique,i.indpred IS NOT NULL AS partial "
                          "FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid "
                          "WHERE c.oid=to_regclass('public.h01_delivery_active_actor')").fetchone()
    return (REQUIRED.issubset(columns) and columns.get("ciphertext") == "bytea" and
            bool(detail and detail["indisunique"] and detail["partial"]))


def verify_sqlite_018(conn, source):
    row = conn.execute("SELECT checksum,applied_at FROM h01_sqlite_migrations WHERE version=?",
                       (VERSION,)).fetchone()
    if not row or row["checksum"] != hashlib.sha256(source).hexdigest() or not row["applied_at"]:
        return False
    columns = {item["name"]: item["type"] for item in conn.execute("PRAGMA table_info(h01_delivery)")}
    index = [row for row in conn.execute("PRAGMA index_list(h01_delivery)")
             if row["name"] == "h01_delivery_active_actor"]
    return (REQUIRED.issubset(columns) and columns.get("ciphertext") == "BLOB" and
            len(index) == 1 and index[0]["unique"] == 1 and index[0]["partial"] == 1)


def apply_sqlite_018(conn, source, fault_hook=None):
    checksum = hashlib.sha256(source).hexdigest()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS h01_sqlite_migrations ("
                     "version TEXT PRIMARY KEY,checksum TEXT NOT NULL,applied_at TEXT NOT NULL)")
        old = conn.execute("SELECT checksum FROM h01_sqlite_migrations WHERE version=?",
                           (VERSION,)).fetchone()
        if old:
            if old["checksum"] != checksum or not verify_sqlite_018(conn, source):
                raise RuntimeError("H01 SQLite 018 ledger or schema mismatch")
            conn.commit()
            return False
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name IN "
                        "('h01_delivery','h01_delivery_active_actor') LIMIT 1").fetchone():
            raise RuntimeError("H01 SQLite 018 partially installed")
        pending = ""
        for line in source.decode("utf-8").splitlines(keepends=True):
            pending += line
            if sqlite3.complete_statement(pending):
                conn.execute(pending)
                pending = ""
        if pending.strip():
            raise RuntimeError("H01 SQLite 018 incomplete statement")
        if fault_hook:
            fault_hook("after_ddl")
        stamp = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO h01_sqlite_migrations(version,checksum,applied_at) "
                     "VALUES (?,?,?)", (VERSION, checksum, stamp))
        if fault_hook:
            fault_hook("after_ledger")
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise
