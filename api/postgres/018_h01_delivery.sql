-- 018 H01 delivery storage; installed only in the isolated 017 successor candidate.
CREATE TABLE h01_delivery (
  delivery_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES accounts(actor_id),
  purpose TEXT NOT NULL CHECK(purpose IN ('h01_invite','h01_resend')),
  generation TEXT NOT NULL UNIQUE, template_version TEXT NOT NULL,
  recipient_email TEXT NOT NULL, code_hash TEXT NOT NULL,
  ciphertext BYTEA NOT NULL, key_id TEXT NOT NULL,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('queued','leased','accepted','cancelled','expired','failed')),
  claim_count INTEGER NOT NULL DEFAULT 0, lease_owner TEXT,
  lease_token INTEGER NOT NULL DEFAULT 0, lease_until TEXT,
  next_retry_at TEXT, receipt_digest TEXT
);
CREATE UNIQUE INDEX h01_delivery_active_actor ON h01_delivery(actor_id)
  WHERE state IN ('queued','leased');
