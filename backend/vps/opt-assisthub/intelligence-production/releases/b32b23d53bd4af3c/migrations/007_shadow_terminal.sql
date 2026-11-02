BEGIN;
ALTER TABLE ai_shadow_results ADD COLUMN generation_terminal boolean NOT NULL DEFAULT false;
INSERT INTO intelligence_schema_migrations(version) VALUES('007_shadow_terminal');
COMMIT;
