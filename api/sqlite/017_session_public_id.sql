-- R01b expand phase. Cutover and the non-null guard are separate, after old writers stop.
ALTER TABLE sessions ADD COLUMN public_id TEXT;
ALTER TABLE sessions ADD COLUMN created_at TEXT;
CREATE UNIQUE INDEX sessions_public_id_unique ON sessions(public_id);
CREATE TABLE r01b_session_cutover (
  id INTEGER PRIMARY KEY CHECK(id=1), completed_at TEXT NOT NULL
);
