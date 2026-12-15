"""Unnumbered R01b storage installer for isolated tests only."""

import secrets


INDEX = "sessions_public_id_unique"


def _columns(conn, postgres):
    if postgres:
        rows = conn.execute("SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema='public' AND table_name='sessions'").fetchall()
        return {row["column_name"] for row in rows}
    return {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}


def _has_index(conn, postgres):
    if postgres:
        return bool(conn.execute("SELECT 1 FROM pg_indexes WHERE schemaname='public' "
                                 "AND tablename='sessions' AND indexname=?", (INDEX,)).fetchone())
    return any(row["name"] == INDEX for row in conn.execute("PRAGMA index_list(sessions)"))


def install_isolated_session_columns(database):
    """Explicit one-off fixture setup; product startup never calls this."""
    with database.transaction() as conn:
        columns = _columns(conn, database.postgres)
        has_public, has_created = "public_id" in columns, "created_at" in columns
        if has_public != has_created:
            raise RuntimeError("partial R01b candidate session columns")
        if has_public and not _has_index(conn, database.postgres):
            raise RuntimeError("R01b candidate columns without unique index")
        if not has_public:
            conn.execute("ALTER TABLE sessions ADD COLUMN public_id TEXT")
            conn.execute("ALTER TABLE sessions ADD COLUMN created_at TEXT")
        old_rows = conn.execute("SELECT session_hash FROM sessions WHERE public_id IS NULL "
                                "ORDER BY session_hash").fetchall()
        for row in old_rows:
            conn.execute("UPDATE sessions SET public_id=? WHERE session_hash=?",
                         (secrets.token_urlsafe(16), row["session_hash"]))
        if not has_public:
            conn.execute(f"CREATE UNIQUE INDEX {INDEX} ON sessions(public_id)")
    verify_isolated_session_columns(database)


def verify_isolated_session_columns(database):
    with database.connection() as conn:
        columns = _columns(conn, database.postgres)
        if not {"public_id", "created_at"}.issubset(columns) or not _has_index(conn, database.postgres):
            raise RuntimeError("R01b candidate storage not installed")
        if conn.execute("SELECT 1 FROM sessions WHERE public_id IS NULL LIMIT 1").fetchone():
            raise RuntimeError("R01b legacy session has no random public ID")


def lock_actor_sessions(conn, database, actor_id):
    query = "SELECT id FROM actors WHERE id=?"
    if database.postgres:
        query += " FOR UPDATE"
    if not conn.execute(query, (actor_id,)).fetchone():
        raise RuntimeError("R01b actor disappeared while locking")
