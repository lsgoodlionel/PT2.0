"""Engineering readiness for the active PostgreSQL store and fixed migrations."""

from hashlib import sha256
from pathlib import Path
import os

from fastapi.responses import JSONResponse
from ptbe.app import create_app


def _alert_factory(database):
    if os.environ.get("APP_ENV") not in ("test", "development"):
        raise RuntimeError("E4 alert candidate is test-only")
    from ptbe.domain import has_role
    from ptbe.e4_admin_alert import AlertService
    from api.e4_alert_worker import CaptureTransport

    ledger = os.environ["PTBE_E4_ALERT_LEDGER"]
    capture = os.environ["PTBE_E4_ALERT_CAPTURE"]

    def authority(actor_id):
        with database.connection() as conn:
            return has_role(conn, actor_id, "mail_admin", "*")

    return AlertService(ledger, authority=authority,
                        transport=CaptureTransport(capture),
                        smtp_snapshot=lambda: "synthetic-sender@example.invalid")


app = create_app(alert_factory=_alert_factory if os.environ.get("PTBE_E4_ADMIN_ALERT") == "1" else None)

MIGRATIONS = {
    "001_initial": "schema_v1.sql",
    "002_concept_type": "002_concept_type.sql",
    "003_kb_staging": "003_kb_staging.sql",
    "004_kb_package_reviews": "004_kb_package_reviews.sql",
    "005_email_activation": "005_email_activation.sql",
    "006_authorized_export": "006_authorized_export.sql",
    "007_personal_trees": "007_personal_trees.sql",
    "008_personal_tree_shares": "008_personal_tree_shares.sql",
    "009_share_receive_codes": "009_share_receive_codes.sql",
    "010_personal_tree_revision_metadata": "010_personal_tree_revision_metadata.sql",
    "011_share_term_and_copy_provenance": "011_share_term_and_copy_provenance.sql",
    "012_kb_release_evidence": "012_kb_release_evidence.sql",
    "013_kb_vocabulary_identity": "013_kb_vocabulary_identity.sql",
    "014_source_rights_entities": "014_source_rights_entities.sql",
    "015_account_recovery": "015_account_recovery.sql",
    "016_g01_review_audit": "016_g01_review_audit.sql",
    "017_session_public_id": "017_session_public_id.sql",
    "018_h01_delivery": "018_h01_delivery.sql",
}
MIGRATION_DIR = Path(__file__).resolve().parent / "postgres"


def postgres_business_store_ready():
    database = app.state.database
    if not getattr(database, "postgres", False):
        return False
    if os.environ.get("PTBE_R02_READINESS_CANDIDATE") == "1":
        from .r02_readiness import check_candidate
        return check_candidate(app, database)["ready"]
    try:
        with database.connection() as connection:
            rows = connection.execute("SELECT version, checksum FROM schema_migrations").fetchall()
            actual = {row["version"]: row["checksum"] for row in rows}
            expected = {
                version: sha256((MIGRATION_DIR / filename).read_bytes()).hexdigest()
                for version, filename in MIGRATIONS.items()
            }
            if actual != expected:
                return False
            for table in ("actors", "accounts", "sessions", "taxonomies", "categories",
                          "concepts", "revisions", "relations", "proposals", "review_decisions",
                          "outbox", "kb_staging_packages", "kb_staging_records",
                          "kb_package_review_sessions", "kb_package_review_decisions",
                          "account_email_challenges", "export_object_grants",
                          "export_field_grants", "export_jobs", "personal_trees",
                          "personal_tree_revisions", "personal_tree_shares",
                          "personal_tree_receive_codes", "personal_tree_share_receipts",
                          "personal_tree_revision_metadata", "personal_tree_copy_provenance"):
                connection.execute(f"SELECT 1 FROM {table} LIMIT 0")
            connection.execute("SELECT expires_at FROM personal_tree_shares LIMIT 0")
            for table in ("kb_source_use_decisions", "kb_relation_review_decisions",
                          "kb_relation_vocabulary_versions", "kb_relation_vocabulary_decisions"):
                connection.execute(f"SELECT 1 FROM {table} LIMIT 0")
            for table in ("kb_source_version_records", "kb_source_rights_credentials",
                          "kb_source_decision_credentials", "kb_source_reviewer_grant_events",
                          "kb_source_decision_attestations"):
                connection.execute(f"SELECT 1 FROM {table} LIMIT 0")
            for table in ("account_recovery_challenges", "account_recovery_rate_limits"):
                connection.execute(f"SELECT 1 FROM {table} LIMIT 0")
            for table in ("kb_source_review_events", "kb_source_write_audit_events"):
                connection.execute(f"SELECT 1 FROM {table} LIMIT 0")
            connection.execute("SELECT delivery_id,actor_id,generation,ciphertext,state "
                               "FROM h01_delivery LIMIT 0")
            connection.execute("SELECT created_by_actor_id FROM kb_relation_vocabulary_versions LIMIT 0")
            connection.execute("SELECT conflict_declaration FROM kb_relation_vocabulary_decisions LIMIT 0")
    except Exception:
        return False
    return True


@app.get("/api/v1/readiness", include_in_schema=False)
def readiness():
    ready = postgres_business_store_ready()
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "unavailable",
            "storage": "postgresql" if getattr(app.state.database, "postgres", False) else "sqlite",
            "migration_state": "001-018_verified" if ready else "unverified",
        },
        headers={"Cache-Control": "no-store"},
    )
