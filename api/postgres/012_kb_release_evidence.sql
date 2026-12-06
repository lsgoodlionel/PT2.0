-- Candidate storage only. No approval seed, publication head, or publication path.
CREATE UNIQUE INDEX IF NOT EXISTS kb_staging_package_digest_pair
  ON kb_staging_packages(package_id,digest_sha256);

CREATE TABLE IF NOT EXISTS kb_source_use_decisions (
  id TEXT PRIMARY KEY,
  package_id TEXT NOT NULL,
  package_digest_sha256 TEXT NOT NULL CHECK(length(package_digest_sha256)=64),
  source_code TEXT NOT NULL,
  source_record_sha256 TEXT NOT NULL CHECK(length(source_record_sha256)=64),
  source_version_ref TEXT NOT NULL CHECK(length(source_version_ref)>0),
  use_code TEXT NOT NULL CHECK(use_code IN ('link','excerpt','adaptation','public_display','export')),
  decision TEXT NOT NULL CHECK(decision IN ('allow','deny','revoke')),
  actor_id TEXT NOT NULL REFERENCES actors(id),
  authority_evidence_refs_json TEXT NOT NULL,
  reason TEXT NOT NULL CHECK(length(reason)>0),
  valid_from TEXT NOT NULL,
  valid_until TEXT,
  decided_at TEXT NOT NULL,
  supersedes_decision_id TEXT UNIQUE REFERENCES kb_source_use_decisions(id),
  FOREIGN KEY(package_id,package_digest_sha256)
    REFERENCES kb_staging_packages(package_id,digest_sha256)
);
CREATE UNIQUE INDEX IF NOT EXISTS kb_source_use_decision_root
  ON kb_source_use_decisions(package_id,package_digest_sha256,source_code,
                             source_record_sha256,use_code)
  WHERE supersedes_decision_id IS NULL;
CREATE INDEX IF NOT EXISTS kb_source_use_decision_lookup
  ON kb_source_use_decisions(package_id,package_digest_sha256,source_code,use_code);

CREATE TABLE IF NOT EXISTS kb_relation_vocabulary_versions (
  version INTEGER PRIMARY KEY CHECK(version>0),
  digest_sha256 TEXT NOT NULL UNIQUE CHECK(length(digest_sha256)=64),
  definitions_json TEXT NOT NULL,
  review_domains_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(version,digest_sha256)
);
CREATE TABLE IF NOT EXISTS kb_relation_vocabulary_decisions (
  id TEXT PRIMARY KEY,
  version INTEGER NOT NULL,
  digest_sha256 TEXT NOT NULL CHECK(length(digest_sha256)=64),
  stage TEXT NOT NULL CHECK(stage IN ('professional','admin')),
  domain_code TEXT NOT NULL,
  actor_id TEXT NOT NULL REFERENCES actors(id),
  decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
  reason TEXT NOT NULL CHECK(length(reason)>0),
  evidence_refs_json TEXT NOT NULL,
  decided_at TEXT NOT NULL,
  UNIQUE(version,digest_sha256,stage,domain_code),
  CHECK((stage='admin' AND domain_code='*') OR
        (stage='professional' AND domain_code<>'*' AND length(domain_code)>0)),
  FOREIGN KEY(version,digest_sha256)
    REFERENCES kb_relation_vocabulary_versions(version,digest_sha256)
);

CREATE TABLE IF NOT EXISTS kb_relation_review_decisions (
  id TEXT PRIMARY KEY,
  package_id TEXT NOT NULL,
  package_digest_sha256 TEXT NOT NULL CHECK(length(package_digest_sha256)=64),
  base_package_id TEXT,
  base_digest_sha256 TEXT,
  relation_code TEXT NOT NULL,
  review_subject_sha256 TEXT NOT NULL CHECK(length(review_subject_sha256)=64),
  relation_vocabulary_version INTEGER NOT NULL,
  relation_vocabulary_digest_sha256 TEXT NOT NULL
    CHECK(length(relation_vocabulary_digest_sha256)=64),
  stage TEXT NOT NULL CHECK(stage IN ('professional','admin')),
  domain_code TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
  actor_id TEXT NOT NULL REFERENCES actors(id),
  author_id TEXT NOT NULL REFERENCES actors(id),
  conflict_declaration TEXT NOT NULL CHECK(conflict_declaration IN ('no_conflict','conflict')),
  evidence_refs_json TEXT NOT NULL,
  reason TEXT NOT NULL CHECK(length(reason)>0),
  decided_at TEXT NOT NULL,
  UNIQUE(package_id,package_digest_sha256,relation_code,stage,domain_code),
  CHECK((base_package_id IS NULL AND base_digest_sha256 IS NULL) OR
        (base_package_id IS NOT NULL AND base_digest_sha256 IS NOT NULL
         AND length(base_digest_sha256)=64)),
  CHECK((stage='admin' AND domain_code='*') OR
        (stage='professional' AND domain_code<>'*' AND length(domain_code)>0)),
  CHECK(actor_id<>author_id),
  CHECK(decision<>'approve' OR conflict_declaration='no_conflict'),
  FOREIGN KEY(package_id,package_digest_sha256)
    REFERENCES kb_staging_packages(package_id,digest_sha256),
  FOREIGN KEY(relation_vocabulary_version,relation_vocabulary_digest_sha256)
    REFERENCES kb_relation_vocabulary_versions(version,digest_sha256)
);
CREATE INDEX IF NOT EXISTS kb_relation_review_lookup
  ON kb_relation_review_decisions(package_id,package_digest_sha256,relation_code);
