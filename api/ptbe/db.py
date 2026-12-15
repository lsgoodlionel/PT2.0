import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class PostgresConnection:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, query, params=()):
        # Domain SQL is static and uses DB-API positional placeholders.
        return self.raw.execute(query.replace("?", "%s"), params)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS actors (
  id TEXT PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1, read_level INTEGER NOT NULL DEFAULT 1,
  auth_epoch INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tokens (
  token_hash TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES actors(id), revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS accounts (
  actor_id TEXT PRIMARY KEY REFERENCES actors(id), email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL, created_at TEXT NOT NULL, email_verified_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS accounts_email_canonical_unique ON accounts(lower(email));
CREATE TABLE IF NOT EXISTS account_email_challenges (
  actor_id TEXT PRIMARY KEY REFERENCES accounts(actor_id), challenge_hash TEXT NOT NULL,
  issued_at TEXT NOT NULL, expires_at TEXT NOT NULL, consumed_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS export_object_grants (
  resource_kind TEXT NOT NULL CHECK(resource_kind IN ('concept','relation','source')),
  resource_id TEXT NOT NULL, allow_export INTEGER NOT NULL CHECK(allow_export IN (0,1)),
  required_level INTEGER NOT NULL CHECK(required_level BETWEEN 1 AND 3),
  domain_code TEXT NOT NULL, expires_at TEXT,
  PRIMARY KEY(resource_kind,resource_id)
);
CREATE TABLE IF NOT EXISTS export_field_grants (
  resource_kind TEXT NOT NULL CHECK(resource_kind IN ('concept','relation','source')),
  resource_id TEXT NOT NULL, field_name TEXT NOT NULL,
  allow_export INTEGER NOT NULL CHECK(allow_export IN (0,1)),
  required_level INTEGER NOT NULL CHECK(required_level BETWEEN 1 AND 3),
  domain_code TEXT NOT NULL, expires_at TEXT,
  PRIMARY KEY(resource_kind,resource_id,field_name)
);
CREATE TABLE IF NOT EXISTS export_jobs (
  id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES actors(id),
  root_category_id TEXT NOT NULL REFERENCES categories(id),
  format TEXT NOT NULL CHECK(format IN ('json','csv')),
  idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL,
  content_digest TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  UNIQUE(actor_id,idempotency_key)
);
CREATE TABLE IF NOT EXISTS login_failures (
  email TEXT PRIMARY KEY, attempts INTEGER NOT NULL, window_started_at TEXT NOT NULL,
  blocked_until TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  session_hash TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES actors(id),
  csrf_hash TEXT NOT NULL, expires_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0,
  auth_epoch INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS qualifications (
  actor_id TEXT NOT NULL REFERENCES actors(id), domain_code TEXT NOT NULL,
  level INTEGER NOT NULL, expires_at TEXT, PRIMARY KEY(actor_id, domain_code)
);
CREATE TABLE IF NOT EXISTS role_grants (
  actor_id TEXT NOT NULL REFERENCES actors(id), role TEXT NOT NULL, domain_code TEXT NOT NULL,
  expires_at TEXT, PRIMARY KEY(actor_id, role, domain_code)
);
CREATE TABLE IF NOT EXISTS concepts (
  id TEXT PRIMARY KEY, domain_code TEXT NOT NULL, required_level INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('published','archived')),
  published_revision_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
  id TEXT PRIMARY KEY, concept_id TEXT NOT NULL REFERENCES concepts(id),
  base_revision_id TEXT, title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', body TEXT NOT NULL,
  content_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY, concept_id TEXT NOT NULL REFERENCES concepts(id),
  author_id TEXT NOT NULL REFERENCES actors(id), domain_code TEXT NOT NULL,
  base_revision_id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
  evidence_refs_json TEXT NOT NULL,
  content_hash TEXT NOT NULL, state TEXT NOT NULL, revision_id TEXT NOT NULL,
  professional_reviewer_id TEXT, professional_hash TEXT,
  admin_reviewer_id TEXT, admin_hash TEXT, published_revision_id TEXT
);
CREATE TABLE IF NOT EXISTS idempotency (
  actor_id TEXT NOT NULL, action TEXT NOT NULL, key TEXT NOT NULL,
  request_hash TEXT NOT NULL, response_json TEXT NOT NULL,
  PRIMARY KEY(actor_id, action, key)
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL, action TEXT NOT NULL,
  target_id TEXT NOT NULL, result TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_decisions (
  id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES proposals(id),
  actor_id TEXT NOT NULL REFERENCES actors(id), stage TEXT NOT NULL,
  decision TEXT NOT NULL, reason TEXT NOT NULL, evidence_refs_json TEXT NOT NULL,
  content_hash TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, event_type TEXT NOT NULL, aggregate_id TEXT NOT NULL,
  payload_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS taxonomies (
  kind TEXT PRIMARY KEY CHECK(kind IN ('life','discipline')),
  title TEXT NOT NULL, root_category_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories (
  id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE,
  taxonomy_kind TEXT NOT NULL REFERENCES taxonomies(kind),
  parent_id TEXT REFERENCES categories(id), title TEXT NOT NULL, sort_key INTEGER NOT NULL,
  domain_code TEXT NOT NULL, required_level INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('published','archived'))
);
CREATE INDEX IF NOT EXISTS category_parent_order ON categories(parent_id, sort_key, id);
CREATE TABLE IF NOT EXISTS concept_placements (
  concept_id TEXT NOT NULL REFERENCES concepts(id), category_id TEXT NOT NULL REFERENCES categories(id),
  PRIMARY KEY(concept_id, category_id)
);
CREATE TABLE IF NOT EXISTS sources (
  id TEXT PRIMARY KEY, label TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published'
);
CREATE TABLE IF NOT EXISTS concept_sources (
  concept_id TEXT NOT NULL REFERENCES concepts(id), source_id TEXT NOT NULL REFERENCES sources(id),
  PRIMARY KEY(concept_id,source_id)
);
CREATE TABLE IF NOT EXISTS relations (
  id TEXT PRIMARY KEY, from_concept_id TEXT NOT NULL REFERENCES concepts(id),
  to_concept_id TEXT NOT NULL REFERENCES concepts(id), type_code TEXT NOT NULL,
  scope TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES sources(id),
  status TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('published','archived'))
);
CREATE INDEX IF NOT EXISTS relation_from ON relations(from_concept_id);
CREATE INDEX IF NOT EXISTS relation_to ON relations(to_concept_id);
CREATE TABLE IF NOT EXISTS kb_staging_packages (
  package_id TEXT PRIMARY KEY, digest_sha256 TEXT NOT NULL,
  manifest_json TEXT NOT NULL, state TEXT NOT NULL CHECK(state = 'candidate_unreviewed'),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_staging_records (
  package_id TEXT NOT NULL REFERENCES kb_staging_packages(package_id),
  kind TEXT NOT NULL, ordinal INTEGER NOT NULL, code TEXT, payload_json TEXT NOT NULL,
  PRIMARY KEY(package_id, kind, ordinal)
);
CREATE INDEX IF NOT EXISTS kb_staging_record_code ON kb_staging_records(package_id, kind, code);
CREATE TABLE IF NOT EXISTS kb_package_review_sessions (
  package_id TEXT PRIMARY KEY REFERENCES kb_staging_packages(package_id),
  digest_sha256 TEXT NOT NULL, author_id TEXT NOT NULL REFERENCES actors(id),
  domains_json TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('pending_professional','pending_admin','rejected','approved_internal')),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_package_review_decisions (
  id TEXT PRIMARY KEY, package_id TEXT NOT NULL REFERENCES kb_package_review_sessions(package_id),
  digest_sha256 TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('professional','admin')),
  domain_code TEXT NOT NULL, actor_id TEXT NOT NULL REFERENCES actors(id),
  decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
  reason TEXT NOT NULL, evidence_refs_json TEXT NOT NULL, request_hash TEXT NOT NULL, at TEXT NOT NULL,
  UNIQUE(package_id,stage,domain_code)
);
"""


def _apply_sqlite_vocabulary_identity(conn, source):
    """Serialize the two 013 ALTERs and commit them together, including reentry checks."""
    script = "\n".join(line for line in source.splitlines()
                       if not line.lstrip().startswith("--"))
    statements = [statement.strip() for statement in script.split(";") if statement.strip()]
    if len(statements) != 2:
        raise RuntimeError("vocabulary identity migration requires exactly two statements")
    conn.execute("BEGIN IMMEDIATE")
    try:
        author_columns = {row["name"] for row in conn.execute(
            "PRAGMA table_info(kb_relation_vocabulary_versions)")}
        decision_columns = {row["name"] for row in conn.execute(
            "PRAGMA table_info(kb_relation_vocabulary_decisions)")}
        has_author = "created_by_actor_id" in author_columns
        has_declaration = "conflict_declaration" in decision_columns
        if has_author != has_declaration:
            raise RuntimeError("vocabulary identity migration partially applied")
        if not has_author:
            for table in ("kb_relation_vocabulary_versions", "kb_relation_vocabulary_decisions"):
                if conn.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"]:
                    raise RuntimeError("vocabulary identity migration requires empty decision tables")
            for statement in statements:
                conn.execute(statement)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _apply_sqlite_source_rights(conn, source):
    """Install the additive source tables atomically on an isolated SQLite store."""
    tables = ("kb_source_version_records", "kb_source_rights_credentials",
              "kb_source_decision_credentials", "kb_source_reviewer_grant_events",
              "kb_source_decision_attestations")
    existing = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'kb_source_%'")}
    present = set(tables) & existing
    if present == set(tables):
        return
    if present:
        raise RuntimeError("source rights migration partially applied")
    statements = [statement.strip() for statement in source.split(";") if statement.strip()]
    conn.execute("BEGIN IMMEDIATE")
    try:
        for statement in statements:
            lines = "\n".join(line for line in statement.splitlines()
                              if not line.lstrip().startswith("--")).strip()
            if lines:
                conn.execute(lines)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _apply_sqlite_account_recovery(conn, source):
    """Install the isolated challenge and rate tables atomically."""
    tables = {"account_recovery_challenges", "account_recovery_rate_limits"}
    existing = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?)",
        tuple(sorted(tables)))}
    if existing == tables:
        return
    if existing:
        raise RuntimeError("account recovery migration partially applied")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for statement in source.split(";"):
            lines = "\n".join(line for line in statement.splitlines()
                              if not line.lstrip().startswith("--")).strip()
            if lines:
                conn.execute(lines)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _sqlite_complete_statements(source):
    pending = ""
    for line in source.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            if pending.strip():
                yield pending
            pending = ""
    if pending.strip():
        raise RuntimeError("incomplete SQLite G01 migration")


def _apply_sqlite_g01_review_audit(conn, source, fault_hook=None):
    """Install 016 DDL and its explicit SQLite status in one transaction."""
    version = "016_g01_review_audit"
    checksum = hashlib.sha256(source).hexdigest()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS g01_sqlite_migrations ("
                     "version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)")
        row = conn.execute("SELECT checksum FROM g01_sqlite_migrations WHERE version=?",
                           (version,)).fetchone()
        if row:
            if row["checksum"] != checksum:
                raise RuntimeError("SQLite G01 migration checksum differs from applied version")
            for table in ("kb_source_review_events", "kb_source_write_audit_events"):
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                    (table,)).fetchone():
                    raise RuntimeError("SQLite G01 migration ledger without tables")
            trigger_count = conn.execute(
                "SELECT count(*) AS n FROM sqlite_master WHERE type='trigger' AND "
                "(name LIKE 'kb_source_%_no_update' OR name LIKE 'kb_source_%_no_delete')"
            ).fetchone()["n"]
            if trigger_count != 12:
                raise RuntimeError("SQLite G01 migration ledger without triggers")
            conn.commit()
            return False
        if conn.execute("SELECT 1 FROM sqlite_master WHERE (type='table' AND name IN "
                        "('kb_source_review_events','kb_source_write_audit_events')) OR "
                        "(type='trigger' AND name LIKE 'kb_source_%_no_%') LIMIT 1").fetchone():
            raise RuntimeError("SQLite G01 migration partially applied")
        for statement in _sqlite_complete_statements(source.decode("utf-8")):
            conn.execute(statement)
        if fault_hook:
            fault_hook("after_ddl")
        conn.execute("INSERT INTO g01_sqlite_migrations(version,checksum,applied_at) "
                     "VALUES (?,?,?)", (version, checksum,
                                        datetime.now(timezone.utc).isoformat()))
        if fault_hook:
            fault_hook("after_ledger")
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise


def _apply_postgres_g01_review_audit(conn, source, checksum, fault_hook=None):
    """Execute the full PL/pgSQL statement stream and its ledger atomically."""
    conn.raw.execute(source.decode("utf-8"))
    if fault_hook:
        fault_hook("after_ddl")
    conn.execute("INSERT INTO schema_migrations(version,checksum) VALUES (?,?)",
                 ("016_g01_review_audit", checksum))
    if fault_hook:
        fault_hook("after_ledger")


class Database:
    def __init__(self, path: str, *, mode: str = "migrate"):
        if mode not in ("migrate", "runtime"):
            raise ValueError("invalid database mode")
        self.path = path
        self.postgres = path.startswith(("postgresql://", "postgres://"))
        if self.postgres:
            if mode == "runtime":
                self._verify_postgres_runtime()
            else:
                self._initialize_postgres()
            return
        if mode == "runtime":
            self._verify_sqlite_runtime()
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript(SCHEMA)
            conn.executescript((Path(__file__).resolve().parents[1] / "postgres/007_personal_trees.sql").read_text().replace(
                "CREATE TABLE personal_trees", "CREATE TABLE IF NOT EXISTS personal_trees").replace(
                "CREATE INDEX personal_trees_owner", "CREATE INDEX IF NOT EXISTS personal_trees_owner").replace(
                "CREATE TABLE personal_tree_revisions", "CREATE TABLE IF NOT EXISTS personal_tree_revisions"))
            conn.executescript((Path(__file__).resolve().parents[1] / "postgres/008_personal_tree_shares.sql").read_text().replace(
                "CREATE TABLE personal_tree_shares", "CREATE TABLE IF NOT EXISTS personal_tree_shares").replace(
                "CREATE INDEX personal_tree_shares_recipient", "CREATE INDEX IF NOT EXISTS personal_tree_shares_recipient").replace(
                "CREATE INDEX personal_tree_shares_owner", "CREATE INDEX IF NOT EXISTS personal_tree_shares_owner"))
            conn.executescript((Path(__file__).resolve().parents[1] / "postgres/009_share_receive_codes.sql").read_text().replace(
                "CREATE TABLE personal_tree_receive_codes", "CREATE TABLE IF NOT EXISTS personal_tree_receive_codes").replace(
                "CREATE TABLE personal_tree_share_receipts", "CREATE TABLE IF NOT EXISTS personal_tree_share_receipts"))
            conn.executescript((Path(__file__).resolve().parents[1] / "postgres/010_personal_tree_revision_metadata.sql").read_text().replace(
                "CREATE TABLE personal_tree_revision_metadata", "CREATE TABLE IF NOT EXISTS personal_tree_revision_metadata"))
            share_columns = {row["name"] for row in conn.execute("PRAGMA table_info(personal_tree_shares)")}
            if "expires_at" not in share_columns:
                conn.execute("ALTER TABLE personal_tree_shares ADD COLUMN expires_at TEXT")
            conn.execute("CREATE TABLE IF NOT EXISTS personal_tree_copy_provenance ("
                         "copied_tree_id TEXT PRIMARY KEY REFERENCES personal_trees(id), "
                         "source_share_id TEXT NOT NULL REFERENCES personal_tree_shares(id), "
                         "copied_at TEXT NOT NULL)")
            actor_columns = {row["name"] for row in conn.execute("PRAGMA table_info(actors)")}
            if "auth_epoch" not in actor_columns:
                conn.execute("ALTER TABLE actors ADD COLUMN auth_epoch INTEGER NOT NULL DEFAULT 1")
            revision_columns = {row["name"] for row in conn.execute("PRAGMA table_info(revisions)")}
            if "summary" not in revision_columns:
                conn.execute("ALTER TABLE revisions ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
            concept_columns = {row["name"] for row in conn.execute("PRAGMA table_info(concepts)")}
            if "type_code" not in concept_columns:
                conn.execute("ALTER TABLE concepts ADD COLUMN type_code TEXT NOT NULL DEFAULT 'general'")
            conn.execute("CREATE INDEX IF NOT EXISTS concept_type_code ON concepts(type_code, id)")
            account_columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
            if "email_verified_at" not in account_columns:
                conn.execute("ALTER TABLE accounts ADD COLUMN email_verified_at TEXT")
            conn.executescript((Path(__file__).resolve().parents[1] /
                                "postgres/012_kb_release_evidence.sql").read_text())
            _apply_sqlite_vocabulary_identity(conn, (Path(__file__).resolve().parents[1] /
                                               "postgres/013_kb_vocabulary_identity.sql").read_text())
            _apply_sqlite_source_rights(conn, (Path(__file__).resolve().parents[1] /
                                        "postgres/014_source_rights_entities.sql").read_text())
            _apply_sqlite_account_recovery(conn, (Path(__file__).resolve().parents[1] /
                                           "postgres/015_account_recovery.sql").read_text())
            _apply_sqlite_g01_review_audit(conn, (Path(__file__).resolve().parents[1] /
                                                 "sqlite/016_g01_review_audit.sql").read_bytes())
            from .session_017 import apply_sqlite_017
            apply_sqlite_017(conn, (Path(__file__).resolve().parents[1] /
                                   "sqlite/017_session_public_id.sql").read_bytes())
            from .h01_018 import apply_sqlite_018
            apply_sqlite_018(conn, (Path(__file__).resolve().parents[1] /
                                   "sqlite/018_h01_delivery.sql").read_bytes())

    @staticmethod
    def _postgres_migrations():
        migration_dir = Path(__file__).resolve().parents[1] / "postgres"
        return [("001_initial", migration_dir / "schema_v1.sql"),
                      ("002_concept_type", migration_dir / "002_concept_type.sql"),
                      ("003_kb_staging", migration_dir / "003_kb_staging.sql"),
                      ("004_kb_package_reviews", migration_dir / "004_kb_package_reviews.sql"),
                      ("005_email_activation", migration_dir / "005_email_activation.sql"),
                      ("006_authorized_export", migration_dir / "006_authorized_export.sql"),
                      ("007_personal_trees", migration_dir / "007_personal_trees.sql"),
                      ("008_personal_tree_shares", migration_dir / "008_personal_tree_shares.sql"),
                      ("009_share_receive_codes", migration_dir / "009_share_receive_codes.sql"),
                      ("010_personal_tree_revision_metadata", migration_dir / "010_personal_tree_revision_metadata.sql"),
                      ("011_share_term_and_copy_provenance", migration_dir / "011_share_term_and_copy_provenance.sql"),
                      ("012_kb_release_evidence", migration_dir / "012_kb_release_evidence.sql"),
                      ("013_kb_vocabulary_identity", migration_dir / "013_kb_vocabulary_identity.sql"),
                      ("014_source_rights_entities", migration_dir / "014_source_rights_entities.sql"),
                      ("015_account_recovery", migration_dir / "015_account_recovery.sql"),
                      ("016_g01_review_audit", migration_dir / "016_g01_review_audit.sql"),
                      ("017_session_public_id", migration_dir / "017_session_public_id.sql"),
                      ("018_h01_delivery", migration_dir / "018_h01_delivery.sql")]

    def _verify_postgres_runtime(self):
        expected = {version: hashlib.sha256(path.read_bytes()).hexdigest()
                    for version, path in self._postgres_migrations()}
        with self.connection() as conn:
            rows = conn.execute("SELECT version,checksum,applied_at FROM schema_migrations").fetchall()
            actual = {row["version"]: row["checksum"] for row in rows}
            if len(rows) != len(expected) or actual != expected or any(not row["applied_at"] for row in rows):
                raise RuntimeError("runtime migration ledger mismatch")
            for name in ("actors", "accounts", "sessions", "kb_staging_packages",
                         "kb_staging_records", "kb_source_use_decisions",
                         "kb_source_version_records", "kb_source_rights_credentials",
                         "kb_source_review_events", "kb_source_write_audit_events",
                         "account_recovery_challenges"):
                row = conn.execute("SELECT to_regclass(?) AS object_name", (name,)).fetchone()
                if not row or row["object_name"] is None:
                    raise RuntimeError("runtime required object missing")
            from .h01_018 import verify_postgres_018
            if not verify_postgres_018(conn):
                raise RuntimeError("runtime H01 018 storage invalid")
            # A name count accepts a disabled trigger or a namesake on another
            # relation. Verify the effective 016 trigger installed on each
            # intended public table for an ordinary application session.
            expected_triggers = {
                "kb_source_review_events_immutable": "kb_source_review_events",
                "kb_source_write_audit_immutable": "kb_source_write_audit_events",
                "kb_source_reviewer_grant_immutable": "kb_source_reviewer_grant_events",
                "kb_source_use_decisions_immutable": "kb_source_use_decisions",
                "kb_source_decision_credentials_immutable": "kb_source_decision_credentials",
                "kb_source_decision_attestations_immutable": "kb_source_decision_attestations",
            }
            if conn.execute("SELECT current_setting('session_replication_role') AS role").fetchone()["role"] != "origin":
                raise RuntimeError("runtime trigger session mode invalid")
            triggers = conn.execute(
                "SELECT t.tgname,c.relname,t.tgenabled,t.tgtype,t.tgnargs,"
                "t.tgqual IS NULL AS unconditional,t.tgattr::text AS updated_columns,"
                "p.proname,p.prosrc,p.prosecdef,p.pronargs,fn.nspname AS function_schema,"
                "lang.lanname "
                "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace ns ON ns.oid=c.relnamespace "
                "JOIN pg_proc p ON p.oid=t.tgfoid "
                "JOIN pg_namespace fn ON fn.oid=p.pronamespace "
                "JOIN pg_language lang ON lang.oid=p.prolang "
                "WHERE ns.nspname='public' AND t.tgname = ANY(?) AND NOT t.tgisinternal",
                (list(expected_triggers),)).fetchall()
            expected_body = "BEGIN\n  RAISE EXCEPTION 'immutable source review record';\nEND;"
            if (len(triggers) != len(expected_triggers) or
                    any(row["tgname"] not in expected_triggers or
                        row["relname"] != expected_triggers[row["tgname"]] or
                        row["tgenabled"] not in ("O", "A") or
                        row["tgtype"] != 27 or  # BEFORE ROW UPDATE OR DELETE
                        row["tgnargs"] != 0 or not row["unconditional"] or
                        row["updated_columns"] != "" or
                        row["function_schema"] != "public" or
                        row["proname"] != "kb_g01_immutable" or
                        row["lanname"] != "plpgsql" or
                        row["prosrc"].strip() != expected_body or
                        row["prosecdef"] or row["pronargs"] != 0
                        for row in triggers) or
                    {row["tgname"] for row in triggers} != set(expected_triggers)):
                raise RuntimeError("runtime required trigger invalid")

    def _verify_sqlite_runtime(self):
        if not Path(self.path).is_file():
            raise RuntimeError("runtime sqlite database missing")
        expected = hashlib.sha256((Path(__file__).resolve().parents[1] /
                                   "sqlite/016_g01_review_audit.sql").read_bytes()).hexdigest()
        with self.connection() as conn:
            rows = conn.execute("SELECT version,checksum,applied_at FROM g01_sqlite_migrations").fetchall()
            if (len(rows) != 1 or rows[0]["version"] != "016_g01_review_audit" or
                    rows[0]["checksum"] != expected or not rows[0]["applied_at"]):
                raise RuntimeError("runtime sqlite migration ledger mismatch")
            session_source = (Path(__file__).resolve().parents[1] /
                              "sqlite/017_session_public_id.sql").read_bytes()
            sessions = conn.execute("SELECT version,checksum,applied_at "
                                    "FROM r01b_sqlite_migrations").fetchall()
            if (len(sessions) != 1 or sessions[0]["version"] != "017_session_public_id" or
                    sessions[0]["checksum"] != hashlib.sha256(session_source).hexdigest() or
                    not sessions[0]["applied_at"]):
                raise RuntimeError("runtime sqlite 017 migration ledger mismatch")
            for name in ("kb_staging_packages", "kb_source_use_decisions",
                         "kb_source_review_events", "kb_source_write_audit_events"):
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                    (name,)).fetchone():
                    raise RuntimeError("runtime sqlite required object missing")
            from .h01_018 import verify_sqlite_018
            source = (Path(__file__).resolve().parents[1] /
                      "sqlite/018_h01_delivery.sql").read_bytes()
            if not verify_sqlite_018(conn, source):
                raise RuntimeError("runtime sqlite H01 018 storage invalid")

    def _initialize_postgres(self):
        migrations = self._postgres_migrations()
        with self.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(20261204)")
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                         "version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            for version, migration in migrations:
                source = migration.read_bytes()
                checksum = hashlib.sha256(source).hexdigest()
                row = conn.execute("SELECT checksum FROM schema_migrations WHERE version=?", (version,)).fetchone()
                if row:
                    if row["checksum"] != checksum:
                        raise RuntimeError("PostgreSQL migration checksum differs from applied version: " + version)
                    continue
                if version == "005_email_activation":
                    canonical_emails = set()
                    noncanonical_count = 0
                    canonical_collision_count = 0
                    for account in conn.execute("SELECT email FROM accounts"):
                        email = account["email"]
                        canonical = email.strip().casefold()
                        if (email != canonical or canonical.count("@") != 1 or
                                any(character.isspace() for character in canonical)):
                            noncanonical_count += 1
                        if canonical in canonical_emails:
                            canonical_collision_count += 1
                        canonical_emails.add(canonical)
                    if noncanonical_count or canonical_collision_count:
                        raise RuntimeError(
                            "H01 migration preflight blocked: "
                            f"noncanonical_count={noncanonical_count}, "
                            f"canonical_collision_count={canonical_collision_count}")
                if version == "013_kb_vocabulary_identity":
                    for table in ("kb_relation_vocabulary_versions", "kb_relation_vocabulary_decisions"):
                        if conn.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"]:
                            raise RuntimeError("vocabulary identity migration requires empty decision tables")
                if version == "016_g01_review_audit":
                    _apply_postgres_g01_review_audit(conn, source, checksum)
                elif version == "017_session_public_id":
                    from .session_017 import apply_postgres_017
                    apply_postgres_017(conn, source, checksum)
                elif version == "018_h01_delivery":
                    from .h01_018 import apply_postgres_018
                    apply_postgres_018(conn, source, checksum)
                else:
                    script = "\n".join(line for line in source.decode().splitlines()
                                       if not line.lstrip().startswith("--"))
                    for statement in script.split(";"):
                        statement = statement.strip()
                        if statement and statement.upper() not in ("BEGIN", "COMMIT"):
                            conn.execute(statement)
                    conn.execute("INSERT INTO schema_migrations(version,checksum) VALUES (?,?)",
                                 (version, checksum))

    @contextmanager
    def connection(self):
        if self.postgres:
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError as exc:
                raise RuntimeError("PostgreSQL selected but psycopg is not installed") from exc
            conn = PostgresConnection(psycopg.connect(self.path, autocommit=True, row_factory=dict_row))
            try:
                yield conn
            finally:
                conn.close()
            return
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.connection() as conn:
            conn.execute("BEGIN" if self.postgres else "BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def add_actor(self, actor_id: str, token: str, read_level: int = 1):
        """Provision a test/development identity; no HTTP endpoint exposes this."""
        with self.transaction() as conn:
            conn.execute("INSERT INTO actors(id, read_level) VALUES (?, ?)", (actor_id, read_level))
            conn.execute("INSERT INTO tokens(token_hash, actor_id) VALUES (?, ?)",
                         (hashlib.sha256(token.encode()).hexdigest(), actor_id))

    def add_session(self, actor_id: str, session_id: str, csrf_token: str, expires_at: str):
        """Internal test provisioner; BE-01B will own login/session issuance."""
        with self.transaction() as conn:
            actor = conn.execute("SELECT auth_epoch FROM actors WHERE id=?", (actor_id,)).fetchone()
            conn.execute("INSERT INTO sessions(session_hash,actor_id,csrf_hash,expires_at,revoked,auth_epoch) "
                         "VALUES (?,?,?,?,0,?)",
                         (hashlib.sha256(session_id.encode()).hexdigest(), actor_id,
                          hashlib.sha256(csrf_token.encode()).hexdigest(), expires_at,
                          actor["auth_epoch"]))

    def add_password_account(self, actor_id: str, email: str, password: str, read_level=1):
        """Internal fixture provisioner. New accounts remain unverified until activation."""
        from .domain import now
        from .passwords import hash_password
        normalized_email = email.strip().casefold()
        if not normalized_email or "@" not in normalized_email:
            raise ValueError("invalid email")
        encoded = hash_password(password)
        with self.transaction() as conn:
            conn.execute("INSERT INTO actors(id,read_level) VALUES (?,?)", (actor_id, read_level))
            conn.execute("INSERT INTO accounts(actor_id,email,password_hash,created_at) VALUES (?,?,?,?)",
                         (actor_id, normalized_email, encoded, now()))

    def add_taxonomy(self, kind: str, title: str, root_category_id: str):
        with self.transaction() as conn:
            conn.execute("INSERT INTO taxonomies VALUES (?,?,?)", (kind, title, root_category_id))

    def add_category(self, category_id: str, code: str, kind: str, parent_id: str,
                     title: str, sort_key: int, domain_code="general", required_level=1):
        with self.transaction() as conn:
            conn.execute("INSERT INTO categories(id,code,taxonomy_kind,parent_id,title,sort_key,domain_code,required_level) "
                         "VALUES (?,?,?,?,?,?,?,?)",
                         (category_id, code, kind, parent_id, title, sort_key, domain_code, required_level))

    def place_concept(self, concept_id: str, category_id: str):
        with self.transaction() as conn:
            conn.execute("INSERT INTO concept_placements VALUES (?,?)", (concept_id, category_id))

    def add_source(self, source_id: str, label: str):
        with self.transaction() as conn:
            conn.execute("INSERT INTO sources(id,label) VALUES (?,?)", (source_id, label))

    def attach_source(self, concept_id: str, source_id: str):
        with self.transaction() as conn:
            conn.execute("INSERT INTO concept_sources VALUES (?,?)", (concept_id, source_id))

    def add_relation(self, relation_id: str, from_id: str, to_id: str, type_code: str,
                     scope: str, source_id: str):
        with self.transaction() as conn:
            conn.execute("INSERT INTO relations(id,from_concept_id,to_concept_id,type_code,scope,source_id) "
                         "VALUES (?,?,?,?,?,?)", (relation_id, from_id, to_id, type_code, scope, source_id))

    def grant_role(self, actor_id: str, role: str, domain_code: str, expires_at=None):
        with self.transaction() as conn:
            conn.execute("INSERT INTO role_grants VALUES (?, ?, ?, ?)",
                         (actor_id, role, domain_code, expires_at))

    def grant_qualification(self, actor_id: str, domain_code: str, level: int, expires_at=None):
        with self.transaction() as conn:
            conn.execute("INSERT INTO qualifications VALUES (?, ?, ?, ?)",
                         (actor_id, domain_code, level, expires_at))

    def add_published_concept(self, concept_id: str, domain_code: str, title: str,
                              body: str, required_level: int = 1, summary: str = "", type_code: str = "general"):
        """Synthetic fixture only. Formal content must enter via reviewed package flow."""
        from .domain import content_hash, now, new_id
        revision_id = new_id()
        with self.transaction() as conn:
            conn.execute("INSERT INTO concepts(id,domain_code,required_level,status,published_revision_id,type_code) "
                         "VALUES (?, ?, ?, 'published', ?, ?)",
                         (concept_id, domain_code, required_level, revision_id, type_code))
            conn.execute("INSERT INTO revisions(id,concept_id,base_revision_id,title,summary,body,content_hash,created_at) "
                         "VALUES (?, ?, NULL, ?, ?, ?, ?, ?)",
                         (revision_id, concept_id, title, summary, body, content_hash(title, body), now()))
        return revision_id
