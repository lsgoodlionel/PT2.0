"""Shared transaction-scoped lock for the exact persisted staged package ID."""


def locked_package(conn, database, package_id):
    persisted = conn.execute("SELECT package_id FROM kb_staging_packages WHERE package_id=?",
                             (package_id,)).fetchone()
    if not persisted:
        return None
    exact_id = persisted["package_id"]
    if database.postgres:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,0))",
                     ("pt2:g01-package:" + exact_id,))
    # Always reload after waiting; the first SELECT is only an exact-key lookup.
    return conn.execute("SELECT * FROM kb_staging_packages WHERE package_id=?",
                        (exact_id,)).fetchone()
