BEGIN;
CREATE TABLE IF NOT EXISTS ra_documents (
 id uuid PRIMARY KEY,
 source_id uuid NOT NULL REFERENCES ra_sources(id),
 content_hash text NOT NULL,
 parser_version text NOT NULL,
 body bytea NOT NULL,
 text_content text NOT NULL,
 text_hash text NOT NULL,
 title text,
 final_url text NOT NULL,
 headers jsonb NOT NULL,
 fetched_at timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_id,content_hash,parser_version)
);
CREATE TABLE IF NOT EXISTS ra_fetch_runs (
 attempt_id uuid PRIMARY KEY,
 source_id uuid NOT NULL REFERENCES ra_sources(id),
 document_id uuid REFERENCES ra_documents(id),
 requested_url text NOT NULL,
 final_url text,
 status text NOT NULL CHECK(status IN ('failed','fetched_pending_review')),
 error_code text,
 http_status integer,
 started_at timestamptz NOT NULL,
 finished_at timestamptz NOT NULL,
 result_hash text NOT NULL,
 metadata jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(finished_at >= started_at)
);
CREATE INDEX IF NOT EXISTS ra_fetch_runs_source_started_idx ON ra_fetch_runs(source_id,started_at DESC);
-- IMMUTABILITY AND PRIVILEGES: TEMP harness exercises table DDL above.
CREATE OR REPLACE FUNCTION ra_reject_document_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'RA documents are immutable';
END $$;
DROP TRIGGER IF EXISTS ra_documents_immutable ON ra_documents;
CREATE TRIGGER ra_documents_immutable BEFORE UPDATE OR DELETE ON ra_documents
 FOR EACH ROW EXECUTE FUNCTION ra_reject_document_mutation();
REVOKE ALL ON ra_documents,ra_fetch_runs FROM PUBLIC;
DO $$
DECLARE role_name text;
BEGIN
 FOREACH role_name IN ARRAY ARRAY['assisthub_intelligence','assisthub_shadow_query'] LOOP
  IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
   EXECUTE format('REVOKE ALL ON ra_documents,ra_fetch_runs FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON ra_documents,ra_fetch_runs TO %I',role_name);
  END IF;
 END LOOP;
END $$;
COMMIT;
