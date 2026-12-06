ALTER TABLE accounts ADD COLUMN email_verified_at TEXT;
CREATE UNIQUE INDEX accounts_email_canonical_unique ON accounts(lower(email));
CREATE TABLE account_email_challenges (
  actor_id TEXT PRIMARY KEY REFERENCES accounts(actor_id),
  challenge_hash TEXT NOT NULL,
  issued_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 0
);
