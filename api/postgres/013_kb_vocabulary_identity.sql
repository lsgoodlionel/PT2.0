-- Candidate additive companion to frozen 012. No approvals or publication writes.
ALTER TABLE kb_relation_vocabulary_versions
  ADD COLUMN created_by_actor_id TEXT REFERENCES actors(id)
  CHECK(created_by_actor_id IS NOT NULL);

ALTER TABLE kb_relation_vocabulary_decisions
  ADD COLUMN conflict_declaration TEXT
  CHECK(conflict_declaration IS NOT NULL AND
        conflict_declaration IN ('no_conflict','conflict') AND
        (decision<>'approve' OR conflict_declaration='no_conflict'));
