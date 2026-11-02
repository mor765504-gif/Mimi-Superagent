-- Additive, opt-in compute policy ledger.  Apply on an isolated branch first.
BEGIN;

CREATE TABLE IF NOT EXISTS ai_budget_reservations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 request_key text NOT NULL UNIQUE,
 job_id uuid REFERENCES ai_processing_jobs(id),
 route text NOT NULL CHECK(route IN ('crawl_shadow_screen','canonical_extraction','complex_synthesis')),
 model text NOT NULL CHECK(model IN ('gpt-5.6-luna','gpt-5.6-terra','gpt-5.6-sol','gpt-6-astra')),
 period_day date NOT NULL DEFAULT CURRENT_DATE,
 period_month date NOT NULL DEFAULT date_trunc('month',CURRENT_DATE)::date,
 estimated_input_tokens integer NOT NULL CHECK(estimated_input_tokens>=0),
 estimated_output_tokens integer NOT NULL CHECK(estimated_output_tokens>=0),
 estimated_usd numeric(12,6) NOT NULL CHECK(estimated_usd>=0),
 status text NOT NULL DEFAULT 'reserved' CHECK(status IN ('reserved','settled','released','failed')),
 actual_input_tokens integer CHECK(actual_input_tokens IS NULL OR actual_input_tokens>=0),
 actual_output_tokens integer CHECK(actual_output_tokens IS NULL OR actual_output_tokens>=0),
 actual_usd numeric(12,6) CHECK(actual_usd IS NULL OR actual_usd>=0),
 usage jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now(), settled_at timestamptz,
 CHECK(status='reserved' OR settled_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ai_budget_day_idx ON ai_budget_reservations(period_day,status);
CREATE INDEX IF NOT EXISTS ai_budget_month_idx ON ai_budget_reservations(period_month,status);
CREATE TABLE IF NOT EXISTS ai_model_usage (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 reservation_id uuid REFERENCES ai_budget_reservations(id),
 job_id uuid REFERENCES ai_processing_jobs(id),
 route text NOT NULL CHECK(route IN ('crawl_shadow_screen','canonical_extraction','complex_synthesis')),
 model text NOT NULL CHECK(model IN ('gpt-5.6-luna','gpt-5.6-terra','gpt-5.6-sol','gpt-6-astra')),
 provider_model text, provider_response_id text, attempts jsonb NOT NULL DEFAULT '[]',
 usage jsonb NOT NULL DEFAULT '{}', estimated_usd numeric(12,6) NOT NULL CHECK(estimated_usd>=0),
 actual_usd numeric(12,6) NOT NULL CHECK(actual_usd>=0), status text NOT NULL CHECK(status IN ('succeeded','failed','skipped')),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ai_model_usage_job_idx ON ai_model_usage(job_id,created_at);
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='assisthub_query') THEN
  GRANT SELECT ON ai_budget_reservations,ai_model_usage TO assisthub_query;
 END IF;
END $$;
INSERT INTO intelligence_schema_migrations(version) VALUES('003_compute_policy_ledger') ON CONFLICT DO NOTHING;
COMMIT;
