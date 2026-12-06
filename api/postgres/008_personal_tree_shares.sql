CREATE TABLE personal_tree_shares (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES actors(id),
  recipient_id TEXT NOT NULL REFERENCES actors(id),
  tree_id TEXT NOT NULL REFERENCES personal_trees(id),
  tree_version INTEGER NOT NULL,
  branch_root_id TEXT NOT NULL,
  snapshot_json TEXT NOT NULL,
  snapshot_sha256 TEXT NOT NULL,
  allow_copy INTEGER NOT NULL CHECK(allow_copy IN (0,1)),
  allow_export INTEGER NOT NULL CHECK(allow_export IN (0,1)),
  created_at TEXT NOT NULL,
  revoked_at TEXT,
  CHECK(owner_id <> recipient_id)
);
CREATE INDEX personal_tree_shares_recipient ON personal_tree_shares(recipient_id, revoked_at, id);
CREATE INDEX personal_tree_shares_owner ON personal_tree_shares(owner_id, tree_id, id);
