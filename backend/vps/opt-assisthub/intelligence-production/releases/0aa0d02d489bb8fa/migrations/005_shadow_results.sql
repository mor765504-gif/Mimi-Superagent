-- Private additive storage; apply after 004 on an isolated branch first.
BEGIN;
CREATE TABLE ai_shadow_results (
 request_key text PRIMARY KEY,
 reservation_id uuid NOT NULL UNIQUE REFERENCES ai_budget_reservations(id),
 role text NOT NULL CHECK (role IN ('course','ra','astra')),
 route text NOT NULL CHECK (route IN ('canonical_extraction','ra_assessment','daily_strategy','periodic_strategy')),
 request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
 payload_hash text NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
 schema_version text NOT NULL,
 prompt_hash text NOT NULL CHECK (prompt_hash ~ '^[0-9a-f]{64}$'),
 input_payload jsonb NOT NULL,
 status text NOT NULL CHECK (status IN ('review','rejected','failed')),
 shadow_only boolean NOT NULL DEFAULT true CHECK (shadow_only),
 error_code text,
 result jsonb NOT NULL,
 validation jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK ((status='failed') = (error_code IS NOT NULL)),
 CHECK ((role='course' AND route='canonical_extraction') OR
        (role='ra' AND route='ra_assessment') OR
        (role='astra' AND route IN ('daily_strategy','periodic_strategy')))
);
-- No query-role grant: source ACL filtering is not yet implemented for these rows.
GRANT SELECT,INSERT ON ai_shadow_results TO assisthub_intelligence;
INSERT INTO intelligence_schema_migrations(version) VALUES ('005_shadow_results');
COMMIT;
