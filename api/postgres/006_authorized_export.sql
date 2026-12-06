CREATE TABLE export_object_grants (
  resource_kind TEXT NOT NULL CHECK(resource_kind IN ('concept','relation','source')),
  resource_id TEXT NOT NULL,
  allow_export INTEGER NOT NULL CHECK(allow_export IN (0,1)),
  required_level INTEGER NOT NULL CHECK(required_level BETWEEN 1 AND 3),
  domain_code TEXT NOT NULL, expires_at TEXT,
  PRIMARY KEY(resource_kind,resource_id)
);
CREATE TABLE export_field_grants (
  resource_kind TEXT NOT NULL CHECK(resource_kind IN ('concept','relation','source')),
  resource_id TEXT NOT NULL,
  field_name TEXT NOT NULL,
  allow_export INTEGER NOT NULL CHECK(allow_export IN (0,1)),
  required_level INTEGER NOT NULL CHECK(required_level BETWEEN 1 AND 3),
  domain_code TEXT NOT NULL, expires_at TEXT,
  PRIMARY KEY(resource_kind,resource_id,field_name)
);
CREATE TABLE export_jobs (
  id TEXT PRIMARY KEY,
  actor_id TEXT NOT NULL REFERENCES actors(id),
  root_category_id TEXT NOT NULL REFERENCES categories(id),
  format TEXT NOT NULL CHECK(format IN ('json','csv')),
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  content_digest TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  UNIQUE(actor_id,idempotency_key)
);
