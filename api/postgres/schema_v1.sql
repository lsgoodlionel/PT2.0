-- W1-BE PostgreSQL migration candidate. Run only in a dedicated BE test database.
BEGIN;
CREATE TABLE IF NOT EXISTS actors (
  id TEXT PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1, read_level INTEGER NOT NULL DEFAULT 1,
  auth_epoch INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS accounts (
  actor_id TEXT PRIMARY KEY REFERENCES actors(id), email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL, created_at TEXT NOT NULL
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
CREATE TABLE IF NOT EXISTS tokens (
  token_hash TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES actors(id), revoked INTEGER NOT NULL DEFAULT 0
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
  evidence_refs_json TEXT NOT NULL, content_hash TEXT NOT NULL,
  state TEXT NOT NULL, revision_id TEXT NOT NULL,
  professional_reviewer_id TEXT, professional_hash TEXT,
  admin_reviewer_id TEXT, admin_hash TEXT, published_revision_id TEXT
);
CREATE TABLE IF NOT EXISTS idempotency (
  actor_id TEXT NOT NULL, action TEXT NOT NULL, key TEXT NOT NULL,
  request_hash TEXT NOT NULL, response_json TEXT NOT NULL,
  PRIMARY KEY(actor_id, action, key)
);
CREATE TABLE IF NOT EXISTS audit (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  actor_id TEXT NOT NULL, action TEXT NOT NULL,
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
  PRIMARY KEY(concept_id, source_id)
);
CREATE TABLE IF NOT EXISTS relations (
  id TEXT PRIMARY KEY, from_concept_id TEXT NOT NULL REFERENCES concepts(id),
  to_concept_id TEXT NOT NULL REFERENCES concepts(id), type_code TEXT NOT NULL,
  scope TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES sources(id),
  status TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('published','archived'))
);
CREATE INDEX IF NOT EXISTS relation_from ON relations(from_concept_id);
CREATE INDEX IF NOT EXISTS relation_to ON relations(to_concept_id);
COMMIT;
