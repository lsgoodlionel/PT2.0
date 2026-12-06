"""PostgreSQL read-only snapshot wrapper for the isolated synthetic schema.

The caller supplies a psycopg connection already scoped to its own database.
No product route or numbered migration imports this module.
"""
from __future__ import annotations

from source_use_evaluator import Result
from snapshot_adapter import _read


class _PgReader:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, args=()):
        if not sql.lstrip().upper().startswith("SELECT"):
            raise ValueError("snapshot reader accepts SELECT only")
        return self.conn.execute(sql.replace("?", "%s"), args)


def evaluate_from_postgres(conn, package_id: str, use_code: str,
                           at_utc: str) -> Result:
    """One REPEATABLE READ, READ ONLY transaction per evaluation request."""
    conn.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    try:
        if conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] != "on":
            raise AssertionError("PostgreSQL transaction is writable")
        try:
            return _read(_PgReader(conn), package_id, use_code, at_utc)
        except (TypeError, ValueError, OverflowError):
            return Result(False, "invalid_server_fact")
    finally:
        conn.execute("ROLLBACK")
