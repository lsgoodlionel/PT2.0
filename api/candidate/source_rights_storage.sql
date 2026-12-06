-- Unnumbered isolated candidate. ENG owns the eventual linear migration ID.
-- No seed, publication head, release transaction, or public-table mutation.
CREATE TABLE kb_source_version_records (
  id TEXT PRIMARY KEY,
  package_id TEXT NOT NULL,
  package_digest_sha256 TEXT NOT NULL CHECK(length(package_digest_sha256)=64),
  source_code TEXT NOT NULL,
  source_record_sha256 TEXT NOT NULL CHECK(length(source_record_sha256)=64),
  source_version_ref TEXT NOT NULL,
  version_locator TEXT NOT NULL,
  content_sha256 TEXT NOT NULL CHECK(length(content_sha256)=64),
  version_proof_sha256 TEXT NOT NULL CHECK(length(version_proof_sha256)=64),
  verified_by_actor_id TEXT NOT NULL REFERENCES actors(id),
  checked_at TEXT NOT NULL,
  revoked_at TEXT,
  UNIQUE(package_id,package_digest_sha256,source_code,source_record_sha256,source_version_ref),
  FOREIGN KEY(package_id,package_digest_sha256)
    REFERENCES kb_staging_packages(package_id,digest_sha256)
);
CREATE INDEX kb_source_versions_by_source
  ON kb_source_version_records(package_id,package_digest_sha256,source_code);

CREATE TABLE kb_source_rights_credentials (
  id TEXT PRIMARY KEY,
  version_id TEXT NOT NULL REFERENCES kb_source_version_records(id),
  source_record_sha256 TEXT NOT NULL CHECK(length(source_record_sha256)=64),
  use_code TEXT NOT NULL CHECK(use_code IN ('link','excerpt','adaptation','public_display','export')),
  material_scope TEXT NOT NULL,
  channel TEXT NOT NULL,
  territory TEXT NOT NULL,
  evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256)=64),
  rights_holder TEXT NOT NULL,
  document_locator TEXT NOT NULL,
  document_sha256 TEXT NOT NULL CHECK(length(document_sha256)=64),
  checked_by_actor_id TEXT NOT NULL REFERENCES actors(id),
  checked_at TEXT NOT NULL,
  valid_from TEXT NOT NULL,
  valid_until TEXT,
  revoked_at TEXT
);
CREATE INDEX kb_source_credentials_by_version_use
  ON kb_source_rights_credentials(version_id,use_code);

CREATE TABLE kb_source_decision_credentials (
  decision_id TEXT NOT NULL REFERENCES kb_source_use_decisions(id),
  credential_id TEXT NOT NULL REFERENCES kb_source_rights_credentials(id),
  evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256)=64),
  PRIMARY KEY(decision_id,credential_id)
);

CREATE TABLE kb_source_reviewer_grant_events (
  event_seq INTEGER PRIMARY KEY CHECK(event_seq>0),
  actor_id TEXT NOT NULL REFERENCES actors(id),
  domain_code TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role='source_rights_reviewer'),
  action TEXT NOT NULL CHECK(action IN ('grant','revoke')),
  authority_ref TEXT NOT NULL,
  event_actor_id TEXT NOT NULL REFERENCES actors(id),
  valid_from TEXT NOT NULL,
  valid_until TEXT
);
CREATE INDEX kb_source_reviewer_events_by_actor_domain
  ON kb_source_reviewer_grant_events(actor_id,domain_code,event_seq);

CREATE TABLE kb_source_decision_attestations (
  decision_id TEXT PRIMARY KEY REFERENCES kb_source_use_decisions(id),
  actor_id TEXT NOT NULL REFERENCES actors(id),
  conflict_declaration TEXT NOT NULL CHECK(conflict_declaration IN ('no_conflict','conflict')),
  declared_at TEXT NOT NULL
);
