-- Owner-only RA baseline import. Independent of model calls and existing tasks.
BEGIN;
CREATE TABLE IF NOT EXISTS ra_import_batches (
 id uuid PRIMARY KEY,
 source_content_hash text NOT NULL,
 baseline_as_of date NOT NULL,
 comparison_as_of date NOT NULL,
 imported_at timestamptz NOT NULL DEFAULT now(),
 statistics jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE TABLE IF NOT EXISTS ra_sources (
 id uuid PRIMARY KEY,
 source_seed_id text NOT NULL UNIQUE,
 original_url text NOT NULL,
 canonical_url text NOT NULL,
 normalized jsonb NOT NULL,
 imported_raw jsonb NOT NULL,
 content_hash text NOT NULL,
 import_batch_id uuid NOT NULL REFERENCES ra_import_batches(id),
 enabled boolean NOT NULL DEFAULT false,
 access_status text NOT NULL DEFAULT 'unverified_seed',
 last_success_at timestamptz,
 last_attempt_at timestamptz,
 http_status integer,
 final_url text,
 fetch_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ra_opportunities (
 id uuid PRIMARY KEY,
 legacy_id text NOT NULL UNIQUE,
 normalized jsonb NOT NULL,
 imported_raw jsonb NOT NULL,
 content_hash text NOT NULL,
 import_batch_id uuid NOT NULL REFERENCES ra_import_batches(id),
 selected boolean NOT NULL DEFAULT false,
 contact_state text NOT NULL DEFAULT 'unrecorded'
   CHECK (contact_state IN ('unrecorded','not_contacted','contacted_waiting','replied','applied','interviewing','offered','declined','paused')),
 first_contact_at timestamptz,
 last_contact_at timestamptz,
 suggested_followup_at timestamptz,
 personal_notes text,
 personal_revision bigint NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
-- RUNTIME PRIVILEGES: kept separate so isolated tests can exercise DDL in TEMP.
REVOKE ALL ON ra_sources,ra_opportunities,ra_import_batches FROM PUBLIC;
DO $$
DECLARE role_name text;
BEGIN
 FOREACH role_name IN ARRAY ARRAY['assisthub_intelligence','assisthub_shadow_query'] LOOP
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
   EXECUTE format('REVOKE ALL ON ra_sources,ra_opportunities,ra_import_batches FROM %I', role_name);
   EXECUTE format('GRANT SELECT ON ra_sources,ra_opportunities,ra_import_batches TO %I', role_name);
  END IF;
 END LOOP;
END $$;
COMMIT;
