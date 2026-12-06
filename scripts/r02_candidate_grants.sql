-- Disposable G01/authentication slice only. Never a production role grant set.
GRANT CONNECT ON DATABASE pt2 TO pt2_runtime;
GRANT USAGE ON SCHEMA public TO pt2_runtime;
GRANT SELECT ON schema_migrations TO pt2_runtime;
GRANT SELECT ON
  accounts, actors, audit, categories, concepts, idempotency,
  kb_package_review_sessions, kb_source_decision_attestations,
  kb_source_decision_credentials, kb_source_review_events,
  kb_source_reviewer_grant_events, kb_source_rights_credentials,
  kb_source_use_decisions, kb_source_version_records,
  kb_source_write_audit_events, kb_staging_packages, kb_staging_records,
  login_failures, outbox, proposals, qualifications, relations,
  review_decisions, revisions, role_grants, sessions, sources, tokens
TO pt2_runtime;
GRANT INSERT ON kb_source_reviewer_grant_events, kb_source_review_events,
  kb_source_write_audit_events, kb_source_version_records,
  kb_source_rights_credentials, kb_source_use_decisions,
  kb_source_decision_credentials, kb_source_decision_attestations,
  idempotency, audit, role_grants, sessions, login_failures TO pt2_runtime;
GRANT UPDATE(expires_at) ON role_grants TO pt2_runtime;
GRANT DELETE ON role_grants, login_failures TO pt2_runtime;
GRANT UPDATE(revoked_at) ON kb_source_version_records TO pt2_runtime;
GRANT UPDATE(revoked_at) ON kb_source_rights_credentials TO pt2_runtime;
GRANT UPDATE(revoked) ON sessions TO pt2_runtime;
GRANT UPDATE(attempts, window_started_at, blocked_until) ON login_failures TO pt2_runtime;
GRANT USAGE ON SEQUENCE audit_id_seq TO pt2_runtime;
