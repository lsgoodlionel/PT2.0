ALTER TABLE personal_tree_shares ADD COLUMN expires_at TEXT;
CREATE TABLE personal_tree_copy_provenance (
  copied_tree_id TEXT PRIMARY KEY REFERENCES personal_trees(id),
  source_share_id TEXT NOT NULL REFERENCES personal_tree_shares(id),
  copied_at TEXT NOT NULL
);
