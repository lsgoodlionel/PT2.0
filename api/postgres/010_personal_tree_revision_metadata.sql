CREATE TABLE personal_tree_revision_metadata (
  tree_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  title TEXT NOT NULL,
  origin_kind TEXT NOT NULL CHECK(origin_kind IN ('create','save','restore')),
  restored_from_version INTEGER,
  reason TEXT,
  PRIMARY KEY(tree_id, version),
  FOREIGN KEY(tree_id, version) REFERENCES personal_tree_revisions(tree_id, version),
  CHECK((origin_kind = 'restore' AND restored_from_version IS NOT NULL AND reason IS NOT NULL)
     OR (origin_kind <> 'restore' AND restored_from_version IS NULL AND reason IS NULL))
);
