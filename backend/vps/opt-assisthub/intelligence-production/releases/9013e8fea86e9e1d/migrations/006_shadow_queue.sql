BEGIN;
CREATE TABLE ai_shadow_queue (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 scope_key text NOT NULL,
 revision bigint NOT NULL CHECK(revision>0),
 UNIQUE(scope_key,revision),
 request_key text NOT NULL UNIQUE,
 role text NOT NULL CHECK(role IN ('course','ra','astra')),
 periodic boolean NOT NULL DEFAULT false,
 payload jsonb NOT NULL,
 request_hash text NOT NULL CHECK(request_hash ~ '^[0-9a-f]{64}$'),
 source_revision text NOT NULL CHECK(source_revision ~ '^[0-9a-f]{64}$'),
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','review','rejected','failed','uncertain','obsolete')),
 lease_token uuid,
 lease_until timestamptz,
 available_at timestamptz NOT NULL DEFAULT now(),
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 last_error text,
 CHECK(NOT periodic OR role='astra'),
 CHECK((status='running' AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
    OR (status<>'running' AND lease_token IS NULL AND lease_until IS NULL))
);
CREATE INDEX ai_shadow_queue_pending ON ai_shadow_queue(status,available_at,created_at);
CREATE UNIQUE INDEX ai_shadow_queue_scope_running ON ai_shadow_queue(scope_key) WHERE status='running';
GRANT SELECT,INSERT,UPDATE ON ai_shadow_queue TO assisthub_intelligence;
CREATE TABLE ai_shadow_queue_settings (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 max_inflight integer NOT NULL CHECK(max_inflight>0)
);
INSERT INTO ai_shadow_queue_settings(singleton,max_inflight) VALUES(true,2);
REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON ai_shadow_queue_settings FROM assisthub_intelligence;
GRANT SELECT ON ai_shadow_queue_settings TO assisthub_intelligence;
INSERT INTO intelligence_schema_migrations(version) VALUES('006_shadow_queue');
COMMIT;
