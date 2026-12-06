-- Numbered G01 review and audit storage after 015; no product write route or publication.
CREATE TABLE kb_source_review_events (
  id TEXT PRIMARY KEY, subject_kind TEXT NOT NULL CHECK(subject_kind IN ('version','credential')),
  target_id TEXT, supersedes_target_id TEXT,
  outcome TEXT NOT NULL CHECK(outcome IN ('approve','reject','needs_material')),
  package_id TEXT NOT NULL, package_digest_sha256 TEXT NOT NULL CHECK(length(package_digest_sha256)=64),
  source_code TEXT NOT NULL, source_record_sha256 TEXT NOT NULL CHECK(length(source_record_sha256)=64),
  use_code TEXT, actor_id TEXT NOT NULL REFERENCES actors(id),
  conflict_declaration TEXT NOT NULL CHECK(conflict_declaration IN ('no_conflict','conflict')),
  reason TEXT NOT NULL CHECK(length(reason)>0), payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
  recorded_at TEXT NOT NULL,
  CHECK((outcome='approve' AND target_id IS NOT NULL AND supersedes_target_id IS NULL) OR
        (outcome IN ('reject','needs_material') AND target_id IS NULL)),
  CHECK((subject_kind='version' AND use_code IS NULL) OR
        (subject_kind='credential' AND use_code IN ('link','excerpt','adaptation','public_display','export')))
);
CREATE TABLE kb_source_write_audit_events (
  id TEXT PRIMARY KEY, action TEXT NOT NULL, target_kind TEXT NOT NULL, target_id TEXT NOT NULL,
  package_id TEXT, package_digest_sha256 TEXT, source_record_sha256 TEXT, use_code TEXT,
  actor_id TEXT NOT NULL REFERENCES actors(id), domain_code TEXT NOT NULL,
  outcome TEXT NOT NULL, reason TEXT NOT NULL, before_sha256 TEXT, after_sha256 TEXT,
  request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
  request_id TEXT NOT NULL CHECK(length(request_id)>0),
  idempotency_key_digest TEXT NOT NULL CHECK(length(idempotency_key_digest)=64),
  recorded_at TEXT NOT NULL
);
CREATE FUNCTION kb_g01_immutable() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
  RAISE EXCEPTION 'immutable source review record';
END;
$body$;
CREATE TRIGGER kb_source_review_events_immutable BEFORE UPDATE OR DELETE ON kb_source_review_events
FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable();
CREATE TRIGGER kb_source_write_audit_immutable BEFORE UPDATE OR DELETE ON kb_source_write_audit_events
FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable();
CREATE TRIGGER kb_source_reviewer_grant_immutable BEFORE UPDATE OR DELETE ON kb_source_reviewer_grant_events
FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable();
CREATE TRIGGER kb_source_use_decisions_immutable BEFORE UPDATE OR DELETE ON kb_source_use_decisions
FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable();
CREATE TRIGGER kb_source_decision_credentials_immutable BEFORE UPDATE OR DELETE ON kb_source_decision_credentials
FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable();
CREATE TRIGGER kb_source_decision_attestations_immutable BEFORE UPDATE OR DELETE ON kb_source_decision_attestations
FOR EACH ROW EXECUTE FUNCTION kb_g01_immutable();
