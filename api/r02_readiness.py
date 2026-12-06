"""Opt-in, fail-closed R02 runtime readiness candidate.

This proves a narrow auth/G01 slice and records every unmapped live route. It
must never turn catalog visibility alone into product readiness.
"""

from ptbe.db import Database

OBJECTS = (
    "actors", "accounts", "sessions", "taxonomies", "categories", "concepts",
    "revisions", "relations", "proposals", "review_decisions", "outbox",
    "kb_staging_packages", "kb_staging_records", "kb_package_review_sessions",
    "kb_package_review_decisions", "account_email_challenges", "export_object_grants",
    "export_field_grants", "export_jobs", "personal_trees", "personal_tree_revisions",
    "personal_tree_shares", "personal_tree_receive_codes", "personal_tree_share_receipts",
    "personal_tree_revision_metadata", "personal_tree_copy_provenance",
    "kb_source_use_decisions", "kb_relation_review_decisions",
    "kb_relation_vocabulary_versions", "kb_relation_vocabulary_decisions",
    "kb_source_version_records", "kb_source_rights_credentials",
    "kb_source_decision_credentials", "kb_source_reviewer_grant_events",
    "kb_source_decision_attestations", "account_recovery_challenges",
    "account_recovery_rate_limits", "kb_source_review_events",
    "kb_source_write_audit_events",
)

# Exact authentication columns used by actor(), /me, login and logout. This is
# an executable query/privilege slice, not an assertion about other routes.
AUTH_READ = {
    "actors": ("id", "active", "auth_epoch", "read_level"),
    "accounts": ("actor_id", "email", "password_hash", "email_verified_at"),
    "sessions": ("session_hash", "actor_id", "csrf_hash", "expires_at", "revoked", "auth_epoch"),
    "qualifications": ("actor_id", "domain_code", "level", "expires_at"),
    "role_grants": ("actor_id", "role", "domain_code", "expires_at"),
    "login_failures": ("email", "attempts", "window_started_at", "blocked_until"),
}

# Read checks are executed as zero-row SELECTs; write checks use PostgreSQL's
# privilege functions and are backed by separate HTTP/DML tests in ENG §45.
AUTH_WRITE = (
    ("login_failures", "INSERT", None),
    ("login_failures", "UPDATE", "attempts"),
    ("login_failures", "UPDATE", "window_started_at"),
    ("login_failures", "UPDATE", "blocked_until"),
    ("login_failures", "DELETE", None), ("sessions", "INSERT", None),
    ("sessions", "UPDATE", "revoked"), ("audit", "INSERT", None),
)

G01_READ_TABLES = (
    "accounts", "actors", "audit", "categories", "concepts", "idempotency",
    "kb_package_review_sessions", "kb_source_decision_attestations",
    "kb_source_decision_credentials", "kb_source_review_events",
    "kb_source_reviewer_grant_events", "kb_source_rights_credentials",
    "kb_source_use_decisions", "kb_source_version_records",
    "kb_source_write_audit_events", "kb_staging_packages", "kb_staging_records",
    "login_failures", "outbox", "proposals", "qualifications", "relations",
    "review_decisions", "revisions", "role_grants", "sessions", "sources", "tokens",
)
G01_WRITE = (
    *((table, "INSERT", None) for table in (
        "kb_source_reviewer_grant_events", "kb_source_review_events",
        "kb_source_write_audit_events", "kb_source_version_records",
        "kb_source_rights_credentials", "kb_source_use_decisions",
        "kb_source_decision_credentials", "kb_source_decision_attestations",
        "idempotency", "audit", "role_grants")),
    ("role_grants", "UPDATE", "expires_at"),
    ("role_grants", "DELETE", None),
    ("kb_source_version_records", "UPDATE", "revoked_at"),
    ("kb_source_rights_credentials", "UPDATE", "revoked_at"),
)

# Each registered product route must be represented before global readiness
# can pass. G01 checks below remain a slice until exact per-route columns and
# all enabled paths are verified by QA on the same build.
COVERED_SLICE = {
    ("GET", "/api/v1/me"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/ops/kb/packages/{package_id}/sources/{source_code}/uses/{use_code}/eligibility"),
    ("POST", "/api/v1/ops/kb/source-reviewer-grants"),
    ("POST", "/api/v1/ops/kb/packages/{package_id}/sources/{source_code}/reviews"),
    ("POST", "/api/v1/ops/kb/packages/{package_id}/sources/{source_code}/uses/{use_code}/bound-decisions"),
    ("POST", "/api/v1/ops/kb/source-credentials/{credential_id}/revoke"),
}
FULL_APP_MATRIX_SIGNED = False  # Never promote this partial candidate by route removal.


def registered_product_routes(app):
    return {(method, route.path) for route in app.routes
            if route.path.startswith("/api/v1/")
            and route.path not in ("/api/v1/health", "/api/v1/readiness")
            for method in getattr(route, "methods", ()) if method in ("GET", "POST", "PUT", "DELETE")}


def _catalog(conn):
    for table in OBJECTS:
        row = conn.execute(
            "SELECT c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relname=?", (table,)).fetchone()
        if not row or row["relkind"] not in ("r", "p"):
            raise RuntimeError("required catalog object invalid")
    for table, columns in {**AUTH_READ,
                           "personal_tree_shares": ("expires_at",),
                           "kb_relation_vocabulary_versions": ("created_by_actor_id",),
                           "kb_relation_vocabulary_decisions": ("conflict_declaration",)}.items():
        actual = {row["attname"] for row in conn.execute(
            "SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relname=? AND a.attnum>0 AND NOT a.attisdropped",
            (table,)).fetchall()}
        if not set(columns) <= actual:
            raise RuntimeError("required catalog column invalid")


def _read_and_write_permissions(conn, *, include_g01):
    for table, columns in AUTH_READ.items():
        # Real SQL compilation/permission check, without matching data.
        conn.execute(f"SELECT {','.join(columns)} FROM public.{table} LIMIT 0").fetchall()
    if include_g01:
        for table in G01_READ_TABLES:
            if not conn.execute(
                "SELECT has_table_privilege(current_user, ?, 'SELECT') AS allowed",
                (f"public.{table}",)).fetchone()["allowed"]:
                raise RuntimeError("required G01 read privilege missing")
            conn.execute(f"SELECT 1 FROM public.{table} LIMIT 0").fetchall()
        conn.execute(
            "SELECT v.package_id,c.id FROM kb_source_rights_credentials c "
            "JOIN kb_source_version_records v ON v.id=c.version_id "
            "WHERE v.package_id=? LIMIT 0", ("r02-impossible",)).fetchall()
    conn.execute(
        "SELECT a.id,a.active,a.auth_epoch,s.csrf_hash,s.expires_at,"
        "s.auth_epoch AS session_epoch,ac.email_verified_at "
        "FROM sessions s JOIN actors a ON a.id=s.actor_id "
        "JOIN accounts ac ON ac.actor_id=a.id "
        "WHERE s.session_hash=? AND s.revoked=0 AND a.active=1 "
        "AND ac.email_verified_at IS NOT NULL LIMIT 1", ("0" * 64,)).fetchall()
    for table, action, column in AUTH_WRITE + (G01_WRITE if include_g01 else ()):
        if column:
            allowed = conn.execute(
                "SELECT has_column_privilege(current_user, ?, ?, ?) AS allowed",
                (f"public.{table}", column, action)).fetchone()["allowed"]
        else:
            allowed = conn.execute(
                "SELECT has_table_privilege(current_user, ?, ?) AS allowed",
                (f"public.{table}", action)).fetchone()["allowed"]
        if not allowed:
            raise RuntimeError("required business DML privilege missing")
    if not conn.execute("SELECT has_sequence_privilege(current_user, 'public.audit_id_seq', 'USAGE') AS allowed").fetchone()["allowed"]:
        raise RuntimeError("required audit sequence privilege missing")


def check_candidate(app, database):
    """Return safe status and diagnostic counts, never a production-ready claim."""
    routes = registered_product_routes(app)
    uncovered = routes - COVERED_SLICE
    include_g01 = any(path.startswith("/api/v1/ops/kb/") for _, path in routes)
    if not database.postgres:
        return {"slice_ok": False, "uncovered_routes": len(uncovered), "ready": False}
    try:
        # Re-run the signed runtime ledger and trigger verifier at the time of
        # readiness, not only when the API process first started.
        verified = Database(database.path, mode="runtime")
        with verified.connection() as conn:
            _catalog(conn)
            _read_and_write_permissions(conn, include_g01=include_g01)
    except Exception:
        return {"slice_ok": False, "uncovered_routes": len(uncovered), "ready": False}
    return {"slice_ok": True, "uncovered_routes": len(uncovered),
            "ready": FULL_APP_MATRIX_SIGNED and not uncovered}
