CREATE TABLE IF NOT EXISTS kb_staging_packages (
  package_id TEXT PRIMARY KEY,
  digest_sha256 TEXT NOT NULL,
  manifest_json TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state = 'candidate_unreviewed'),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_staging_records (
  package_id TEXT NOT NULL REFERENCES kb_staging_packages(package_id),
  kind TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  code TEXT,
  payload_json TEXT NOT NULL,
  PRIMARY KEY(package_id, kind, ordinal)
);
CREATE INDEX IF NOT EXISTS kb_staging_record_code ON kb_staging_records(package_id, kind, code);
