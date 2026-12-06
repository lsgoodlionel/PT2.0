-- Isolated SQLite fixture only. Not a numbered migration or production DDL.
CREATE TABLE sim_packages (
  package_id TEXT PRIMARY KEY, digest_sha256 TEXT NOT NULL,
  base_package_id TEXT NOT NULL, base_digest_sha256 TEXT NOT NULL,
  base_package_version TEXT NOT NULL, source_code TEXT NOT NULL,
  source_record_sha256 TEXT NOT NULL, source_version_ref TEXT NOT NULL,
  source_locator TEXT NOT NULL, domain_code TEXT NOT NULL,
  author_id TEXT NOT NULL, material_scope TEXT NOT NULL,
  territory TEXT NOT NULL
);
CREATE TABLE sim_baselines (
  package_id TEXT PRIMARY KEY, digest_sha256 TEXT NOT NULL,
  package_version TEXT NOT NULL
);
CREATE TABLE sim_source_versions (
  version_id TEXT PRIMARY KEY, package_id TEXT NOT NULL,
  package_digest_sha256 TEXT NOT NULL, source_code TEXT NOT NULL,
  source_record_sha256 TEXT NOT NULL, source_version_ref TEXT NOT NULL,
  version_locator TEXT NOT NULL, content_sha256 TEXT NOT NULL,
  version_proof_sha256 TEXT NOT NULL, verified_by_actor_id TEXT,
  checked_at TEXT, revoked_at TEXT
);
CREATE TABLE kb_source_use_decisions (
  id TEXT PRIMARY KEY, package_id TEXT NOT NULL,
  package_digest_sha256 TEXT NOT NULL, source_code TEXT NOT NULL,
  source_record_sha256 TEXT NOT NULL, source_version_ref TEXT NOT NULL,
  use_code TEXT NOT NULL, decision TEXT NOT NULL, actor_id TEXT NOT NULL,
  valid_from TEXT NOT NULL, valid_until TEXT,
  supersedes_decision_id TEXT, authority_evidence_refs_json TEXT NOT NULL
);
CREATE TABLE sim_rights_evidence (
  evidence_id TEXT PRIMARY KEY, version_id TEXT NOT NULL,
  source_record_sha256 TEXT NOT NULL, use_code TEXT NOT NULL,
  material_scope TEXT NOT NULL, channel TEXT NOT NULL,
  territory TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
  rights_holder TEXT NOT NULL, document_locator TEXT NOT NULL,
  document_sha256 TEXT NOT NULL, checked_by_actor_id TEXT,
  checked_at TEXT, check_result TEXT NOT NULL,
  valid_from TEXT NOT NULL, valid_until TEXT, revoked_at TEXT
);
CREATE TABLE sim_decision_evidence (
  decision_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
  evidence_sha256 TEXT NOT NULL,
  PRIMARY KEY(decision_id,evidence_id)
);
CREATE TABLE sim_accounts (
  actor_id TEXT PRIMARY KEY, active INTEGER NOT NULL,
  email_verified_at TEXT
);
CREATE TABLE sim_role_events (
  seq INTEGER PRIMARY KEY, actor_id TEXT NOT NULL,
  domain_code TEXT NOT NULL, role TEXT NOT NULL,
  action TEXT NOT NULL, authority_ref TEXT,
  event_actor_id TEXT NOT NULL,
  valid_from TEXT NOT NULL, valid_until TEXT
);
CREATE TABLE sim_decision_attestations (
  decision_id TEXT PRIMARY KEY,
  conflict_declaration TEXT NOT NULL
);
