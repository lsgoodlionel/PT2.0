"""Isolated non-owner PostgreSQL adapter for R29 candidate tests only."""

from contextlib import contextmanager

from .db import PostgresConnection


REQUIRED_TABLES = (
    "actors", "audit", "r29_org_grants", "r29_org_events",
    "r29_review_cases", "r29_review_decisions", "r29_org_idempotency",
    "r29b2_cases", "r29b2_source_permissions", "r29b2_model_runs",
    "r29b2_assignments", "r29b2_opinions", "r29b2_finals",
    "r29b2_idempotency", "r29_test_sessions",
)


class CandidatePgDatabase:
    def __init__(self, dsn, *, verify=True):
        self.dsn = dsn
        self.postgres = True
        if verify:
            self.verify_runtime()

    @contextmanager
    def connection(self):
        import psycopg
        from psycopg.rows import dict_row

        raw = psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row)
        conn = PostgresConnection(raw)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.connection() as conn:
            conn.execute("BEGIN")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def verify_runtime(self):
        # No DDL or owner fallback. Every enabled read/write table must exist and be readable.
        with self.connection() as conn:
            for table in REQUIRED_TABLES:
                conn.execute("SELECT 1 FROM " + table + " LIMIT 0")
