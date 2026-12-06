-- Isolated candidate storage only. No numbered migration or product install.
CREATE TABLE account_recovery_challenges (
  actor_id TEXT PRIMARY KEY REFERENCES accounts(actor_id),
  challenge_hash TEXT NOT NULL CHECK(length(challenge_hash)=64),
  issued_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
  request_generation TEXT NOT NULL CHECK(length(request_generation)>0)
);
CREATE TABLE account_recovery_rate_limits (
  bucket_kind TEXT NOT NULL CHECK(bucket_kind IN ('request_email','request_network','complete_email','complete_network')),
  bucket_key TEXT NOT NULL CHECK(length(bucket_key)=64),
  attempts INTEGER NOT NULL CHECK(attempts >= 0),
  window_started_at TEXT NOT NULL,
  blocked_until TEXT,
  PRIMARY KEY(bucket_kind,bucket_key)
);
