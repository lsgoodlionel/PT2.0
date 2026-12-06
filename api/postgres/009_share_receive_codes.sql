CREATE TABLE personal_tree_receive_codes (
  actor_id TEXT PRIMARY KEY REFERENCES actors(id),
  code_hash TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed_at TEXT
);
CREATE TABLE personal_tree_share_receipts (
  share_id TEXT PRIMARY KEY REFERENCES personal_tree_shares(id),
  recipient_label TEXT NOT NULL,
  receive_code_hash TEXT NOT NULL UNIQUE
);
