-- Additive role expansion only. Apply in an isolated branch before any deployment.
BEGIN;
ALTER TABLE ai_budget_reservations DROP CONSTRAINT ai_budget_reservations_route_check;
ALTER TABLE ai_budget_reservations ADD CONSTRAINT ai_budget_reservations_route_check
 CHECK(route IN ('crawl_shadow_screen','canonical_extraction','complex_synthesis',
 'ra_assessment','conflict_review','daily_strategy','periodic_strategy'));
ALTER TABLE ai_model_usage DROP CONSTRAINT ai_model_usage_route_check;
ALTER TABLE ai_model_usage ADD CONSTRAINT ai_model_usage_route_check
 CHECK(route IN ('crawl_shadow_screen','canonical_extraction','complex_synthesis',
 'ra_assessment','conflict_review','daily_strategy','periodic_strategy'));
INSERT INTO intelligence_schema_migrations(version) VALUES('004_model_roles') ON CONFLICT DO NOTHING;
COMMIT;
