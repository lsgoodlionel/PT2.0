-- Disposable synthetic PostgreSQL role only. Not a migration or production grant set.
GRANT USAGE ON SCHEMA public TO pt2_runtime;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pt2_runtime;
GRANT INSERT ON kb_source_reviewer_grant_events, kb_source_review_events,
  kb_source_write_audit_events, kb_source_version_records,
  kb_source_rights_credentials, kb_source_use_decisions,
  kb_source_decision_credentials, kb_source_decision_attestations,
  idempotency, audit, role_grants TO pt2_runtime;
GRANT UPDATE(expires_at) ON role_grants TO pt2_runtime;
GRANT DELETE ON role_grants TO pt2_runtime;
GRANT UPDATE(revoked_at) ON kb_source_version_records TO pt2_runtime;
GRANT UPDATE(revoked_at) ON kb_source_rights_credentials TO pt2_runtime;
GRANT USAGE ON SEQUENCE audit_id_seq TO pt2_runtime;
