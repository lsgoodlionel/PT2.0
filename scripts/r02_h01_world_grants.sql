-- Disposable extension of r02_candidate_grants.sql. Never apply to a real role.
-- World read code uses SELECT * on these relations, so table-level SELECT is
-- required until BE replaces those projections with explicit columns.
GRANT SELECT ON taxonomies, concept_placements, concept_sources TO pt2_runtime;

-- H01 activation/resend reads and writes a pending challenge and rotates the
-- actor/session state. These are exact write columns used by email_activation.py.
GRANT SELECT, INSERT ON account_email_challenges TO pt2_runtime;
GRANT UPDATE(challenge_hash, issued_at, expires_at, consumed_at, attempts)
  ON account_email_challenges TO pt2_runtime;
GRANT UPDATE(password_hash, email_verified_at) ON accounts TO pt2_runtime;
GRANT UPDATE(auth_epoch) ON actors TO pt2_runtime;
