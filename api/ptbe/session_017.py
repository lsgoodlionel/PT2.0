"""Numbered R01b expand migration and explicit, fail-closed session cutover."""

from datetime import datetime, timezone
from hashlib import sha256
import secrets


VERSION = "017_session_public_id"
INDEX = "sessions_public_id_unique"
SQLITE_GUARDS = {
    "r01b_sessions_public_id_insert":
        "CREATE TRIGGER r01b_sessions_public_id_insert BEFORE INSERT ON sessions "
        "WHEN NEW.public_id IS NULL BEGIN SELECT RAISE(ABORT,'session public ID required'); END",
    "r01b_sessions_public_id_update":
        "CREATE TRIGGER r01b_sessions_public_id_update BEFORE UPDATE OF public_id ON sessions "
        "WHEN NEW.public_id IS NULL BEGIN SELECT RAISE(ABORT,'session public ID required'); END",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _fill_null_ids(conn):
    rows = conn.execute("SELECT session_hash FROM sessions WHERE public_id IS NULL "
                        "ORDER BY session_hash").fetchall()
    for row in rows:
        conn.execute("UPDATE sessions SET public_id=? WHERE session_hash=? AND public_id IS NULL",
                     (secrets.token_urlsafe(16), row["session_hash"]))
    if conn.execute("SELECT 1 FROM sessions WHERE public_id IS NULL LIMIT 1").fetchone():
        raise RuntimeError("R01b session public ID backfill incomplete")
    return len(rows)


def _sqlite_columns(conn):
    return {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}


def _sqlite_index(conn):
    return any(row["name"] == INDEX and row["unique"] for row in conn.execute("PRAGMA index_list(sessions)"))


def apply_sqlite_017(conn, source, fault_hook=None):
    """Apply schema, random old-row IDs and ledger in one SQLite transaction."""
    checksum = sha256(source).hexdigest()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS r01b_sqlite_migrations ("
                     "version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)")
        row = conn.execute("SELECT checksum FROM r01b_sqlite_migrations WHERE version=?",
                           (VERSION,)).fetchone()
        columns = _sqlite_columns(conn)
        if row:
            if row["checksum"] != checksum or not {"public_id", "created_at"}.issubset(columns) or not _sqlite_index(conn):
                raise RuntimeError("R01b SQLite migration ledger or schema mismatch")
            conn.commit()
            return False
        if {"public_id", "created_at"} & columns or _sqlite_index(conn):
            raise RuntimeError("R01b SQLite migration partially applied")
        for statement in source.decode("utf-8").split(";"):
            statement = "\n".join(line for line in statement.splitlines()
                                  if not line.lstrip().startswith("--")).strip()
            if statement:
                conn.execute(statement)
        _fill_null_ids(conn)
        if fault_hook:
            fault_hook("after_ddl")
        conn.execute("INSERT INTO r01b_sqlite_migrations(version,checksum,applied_at) "
                     "VALUES (?,?,?)", (VERSION, checksum, _now()))
        if fault_hook:
            fault_hook("after_ledger")
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise


def apply_postgres_017(conn, source, checksum, fault_hook=None):
    """Caller owns the PostgreSQL transaction and advisory migration lock."""
    conn.raw.execute(source.decode("utf-8"))
    _fill_null_ids(conn)
    if fault_hook:
        fault_hook("after_ddl")
    conn.execute("INSERT INTO schema_migrations(version,checksum) VALUES (?,?)",
                 (VERSION, checksum))
    if fault_hook:
        fault_hook("after_ledger")


def verify_sqlite_cutover(conn):
    try:
        columns = _sqlite_columns(conn)
        if not {"public_id", "created_at"}.issubset(columns) or not _sqlite_index(conn):
            return False
        if not conn.execute("SELECT 1 FROM r01b_session_cutover WHERE id=1").fetchone():
            return False
        guards = {row["name"]: row["sql"] for row in conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name LIKE 'r01b_sessions_public_id_%'")}
        return guards == SQLITE_GUARDS and not conn.execute(
            "SELECT 1 FROM sessions WHERE public_id IS NULL LIMIT 1").fetchone()
    except Exception:
        return False


def finalize_sqlite_017(conn, source):
    """Fence all old writers, refill late rows and reject future NULL inserts."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT checksum FROM r01b_sqlite_migrations WHERE version=?",
                           (VERSION,)).fetchone()
        if not row or row["checksum"] != sha256(source).hexdigest():
            raise RuntimeError("R01b SQLite 017 not installed or checksum mismatch")
        if verify_sqlite_cutover(conn):
            conn.commit()
            return False
        if conn.execute("SELECT 1 FROM r01b_session_cutover WHERE id=1").fetchone():
            raise RuntimeError("R01b SQLite cutover marker without complete guard")
        _fill_null_ids(conn)
        for statement in SQLITE_GUARDS.values():
            conn.execute(statement)
        conn.execute("INSERT INTO r01b_session_cutover(id,completed_at) VALUES (1,?)", (_now(),))
        if not verify_sqlite_cutover(conn):
            raise RuntimeError("R01b SQLite cutover verification failed")
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise


def verify_postgres_cutover(conn):
    try:
        nullable = conn.execute("SELECT is_nullable FROM information_schema.columns "
                                "WHERE table_schema='public' AND table_name='sessions' "
                                "AND column_name='public_id'").fetchone()
        index = conn.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='public' "
                             "AND tablename='sessions' AND indexname=?", (INDEX,)).fetchone()
        marker = conn.execute("SELECT 1 FROM r01b_session_cutover WHERE id=1").fetchone()
        expected_index = ("CREATE UNIQUE INDEX sessions_public_id_unique "
                          "ON public.sessions USING btree (public_id)")
        return bool(nullable and nullable["is_nullable"] == "NO" and index and
                    index["indexdef"] == expected_index and marker and
                    not conn.execute("SELECT 1 FROM sessions WHERE public_id IS NULL LIMIT 1").fetchone())
    except Exception:
        return False


def finalize_postgres_017(database, source):
    """Use only after old writers stop; the table lock closes the remaining race."""
    with database.transaction() as conn:
        conn.execute("LOCK TABLE sessions IN ACCESS EXCLUSIVE MODE")
        row = conn.execute("SELECT checksum FROM schema_migrations WHERE version=?",
                           (VERSION,)).fetchone()
        if not row or row["checksum"] != sha256(source).hexdigest():
            raise RuntimeError("R01b PostgreSQL 017 not installed or checksum mismatch")
        if verify_postgres_cutover(conn):
            return False
        if conn.execute("SELECT 1 FROM r01b_session_cutover WHERE id=1").fetchone():
            raise RuntimeError("R01b PostgreSQL cutover marker without complete guard")
        _fill_null_ids(conn)
        conn.execute("ALTER TABLE sessions ALTER COLUMN public_id SET NOT NULL")
        conn.execute("INSERT INTO r01b_session_cutover(id,completed_at) VALUES (1,?)", (_now(),))
        if not verify_postgres_cutover(conn):
            raise RuntimeError("R01b PostgreSQL cutover verification failed")
        return True


def verify_session_cutover(database):
    with database.connection() as conn:
        return verify_postgres_cutover(conn) if database.postgres else verify_sqlite_cutover(conn)
