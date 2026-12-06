CREATE TABLE personal_trees (
  id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES actors(id),
  title TEXT NOT NULL, root_node_id TEXT NOT NULL,
  current_version INTEGER NOT NULL CHECK(current_version >= 1),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX personal_trees_owner ON personal_trees(owner_id, updated_at, id);
CREATE TABLE personal_tree_revisions (
  tree_id TEXT NOT NULL REFERENCES personal_trees(id),
  version INTEGER NOT NULL CHECK(version >= 1),
  document_json TEXT NOT NULL, content_sha256 TEXT NOT NULL,
  actor_id TEXT NOT NULL REFERENCES actors(id), created_at TEXT NOT NULL,
  PRIMARY KEY(tree_id, version)
);
