ALTER TABLE concepts ADD COLUMN IF NOT EXISTS type_code TEXT NOT NULL DEFAULT 'general';
CREATE INDEX IF NOT EXISTS concept_type_code ON concepts(type_code, id);
