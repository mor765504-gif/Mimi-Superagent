-- Additive migration. Run with owner on an isolated branch first.
BEGIN;
CREATE TABLE IF NOT EXISTS intelligence_schema_migrations (
 version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ai_processing_jobs (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), scope_key text NOT NULL,
 input_hash text NOT NULL CHECK(input_hash ~ '^[a-f0-9]{64}$'),
 prompt_version text NOT NULL, input_payload jsonb NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','succeeded','failed','obsolete')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 4),
 available_at timestamptz NOT NULL DEFAULT now(), lease_until timestamptz, lease_token uuid,
 last_error text, created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
 UNIQUE(scope_key,input_hash,prompt_version),
 CHECK ((status='running') = (lease_until IS NOT NULL AND lease_token IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ai_jobs_claim_idx ON ai_processing_jobs(status,available_at,created_at);
CREATE TABLE IF NOT EXISTS ai_extractions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), job_id uuid NOT NULL UNIQUE REFERENCES ai_processing_jobs(id),
 evidence_source_ids uuid[] NOT NULL CHECK(cardinality(evidence_source_ids)>0),
 confidence numeric NOT NULL CHECK(confidence BETWEEN 0 AND 1), model text NOT NULL CHECK(model IN ('gpt-5.6-terra','gpt-5.6-sol')),
 prompt_version text NOT NULL, processed_at timestamptz NOT NULL DEFAULT now(),
 input_hash text NOT NULL CHECK(input_hash ~ '^[a-f0-9]{64}$'),
 result jsonb NOT NULL, provider_response_id text, provider_model text,
 model_attempts jsonb NOT NULL, usage jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS task_candidates (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), extraction_id uuid NOT NULL REFERENCES ai_extractions(id),
 item_index integer NOT NULL, kind text NOT NULL CHECK(kind IN ('task','event','announcement','context','relationship')),
 payload jsonb NOT NULL, validation_status text NOT NULL CHECK(validation_status IN ('accepted','review','rejected')),
 validation_reasons jsonb NOT NULL, canonical_key text,
 evidence_source_ids uuid[] NOT NULL CHECK(cardinality(evidence_source_ids)>0), evidence_fact_ids text[] NOT NULL CHECK(cardinality(evidence_fact_ids)>0),
 confidence numeric NOT NULL CHECK(confidence BETWEEN 0 AND 1), model text NOT NULL CHECK(model IN ('gpt-5.6-terra','gpt-5.6-sol')),
 prompt_version text NOT NULL, processed_at timestamptz NOT NULL DEFAULT now(), input_hash text NOT NULL CHECK(input_hash ~ '^[a-f0-9]{64}$'),
 UNIQUE(extraction_id,item_index)
);
CREATE TABLE IF NOT EXISTS task_intelligence (
 task_id uuid PRIMARY KEY REFERENCES tasks(id), canonical_key text NOT NULL UNIQUE,
 candidate_id uuid NOT NULL REFERENCES task_candidates(id), scope_key text NOT NULL,
 assignment_id uuid REFERENCES assignments(id), inferred_due_at timestamptz,
 owner_kind text NOT NULL, urgency text NOT NULL, importance text NOT NULL,
 reply_needed boolean NOT NULL, waiting_on text NOT NULL,
 evidence_source_ids uuid[] NOT NULL CHECK(cardinality(evidence_source_ids)>0), evidence_fact_ids text[] NOT NULL CHECK(cardinality(evidence_fact_ids)>0),
 confidence numeric NOT NULL CHECK(confidence BETWEEN 0 AND 1), model text NOT NULL CHECK(model IN ('gpt-5.6-terra','gpt-5.6-sol')),
 prompt_version text NOT NULL, processed_at timestamptz NOT NULL DEFAULT now(), input_hash text NOT NULL CHECK(input_hash ~ '^[a-f0-9]{64}$')
);
CREATE TABLE IF NOT EXISTS intelligence_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), canonical_key text NOT NULL UNIQUE,
 candidate_id uuid NOT NULL REFERENCES task_candidates(id), scope_key text NOT NULL,
 title text NOT NULL, starts_at timestamptz NOT NULL, ends_at timestamptz, payload jsonb NOT NULL,
 evidence_source_ids uuid[] NOT NULL CHECK(cardinality(evidence_source_ids)>0), evidence_fact_ids text[] NOT NULL CHECK(cardinality(evidence_fact_ids)>0),
 confidence numeric NOT NULL CHECK(confidence BETWEEN 0 AND 1), model text NOT NULL CHECK(model IN ('gpt-5.6-terra','gpt-5.6-sol')),
 prompt_version text NOT NULL, processed_at timestamptz NOT NULL DEFAULT now(), input_hash text NOT NULL CHECK(input_hash ~ '^[a-f0-9]{64}$'),
 CHECK(ends_at IS NULL OR ends_at>=starts_at)
);
-- Live join ensures authoritative Moodle changes are visible even before another LLM run.
CREATE OR REPLACE VIEW intelligence_task_brief AS
SELECT t.id,COALESCE(a.title,t.title) AS title,t.owner,
 CASE WHEN a.id IS NOT NULL THEN CASE WHEN a.submission_status IN ('Submitted for grading','Graded') THEN 'completed' WHEN a.submission_status IS NULL THEN 'candidate' ELSE 'active' END ELSE t.status END AS status,
 CASE WHEN a.id IS NOT NULL THEN a.due_at ELSE t.due_at END AS due_at,
 a.due_at AS official_due_at,a.submission_status,i.inferred_due_at,
 t.source_kind,i.canonical_key,i.owner_kind,i.urgency,i.importance,i.reply_needed,i.waiting_on,
 i.evidence_source_ids,i.evidence_fact_ids,i.confidence,i.model,i.prompt_version,i.processed_at,i.input_hash,
 i.candidate_id,i.assignment_id
FROM tasks t JOIN task_intelligence i ON i.task_id=t.id LEFT JOIN assignments a ON a.id=i.assignment_id;
CREATE OR REPLACE VIEW intelligence_current_candidates AS
WITH latest AS (
 SELECT DISTINCT ON (j.scope_key) e.id FROM ai_extractions e
 JOIN ai_processing_jobs j ON j.id=e.job_id
 ORDER BY j.scope_key,e.processed_at DESC,e.id
)
SELECT c.* FROM task_candidates c JOIN latest l ON l.id=c.extraction_id;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='assisthub_query') THEN
  GRANT SELECT ON intelligence_task_brief,intelligence_current_candidates,intelligence_events,ai_processing_jobs TO assisthub_query;
 END IF;
END $$;
INSERT INTO intelligence_schema_migrations(version) VALUES('002_intelligence_v1') ON CONFLICT DO NOTHING;
COMMIT;
