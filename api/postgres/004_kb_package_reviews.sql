CREATE TABLE IF NOT EXISTS kb_package_review_sessions (
  package_id TEXT PRIMARY KEY REFERENCES kb_staging_packages(package_id),
  digest_sha256 TEXT NOT NULL,
  author_id TEXT NOT NULL REFERENCES actors(id),
  domains_json TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('pending_professional','pending_admin','rejected','approved_internal')),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_package_review_decisions (
  id TEXT PRIMARY KEY,
  package_id TEXT NOT NULL REFERENCES kb_package_review_sessions(package_id),
  digest_sha256 TEXT NOT NULL,
  stage TEXT NOT NULL CHECK(stage IN ('professional','admin')),
  domain_code TEXT NOT NULL,
  actor_id TEXT NOT NULL REFERENCES actors(id),
  decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
  reason TEXT NOT NULL,
  evidence_refs_json TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  at TEXT NOT NULL,
  UNIQUE(package_id,stage,domain_code)
);
