-- AssistHub production schema: structure only, generated from the catalog (no data).
-- PostgreSQL server 180006

CREATE TABLE ai_budget_reservations (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  request_key text NOT NULL,
  job_id uuid,
  route text NOT NULL,
  model text NOT NULL,
  period_day date NOT NULL DEFAULT CURRENT_DATE,
  period_month date NOT NULL DEFAULT (date_trunc('month'::text, (CURRENT_DATE)::timestamp with time zone))::date,
  estimated_input_tokens integer NOT NULL,
  estimated_output_tokens integer NOT NULL,
  estimated_usd numeric NOT NULL,
  status text NOT NULL DEFAULT 'reserved'::text,
  actual_input_tokens integer,
  actual_output_tokens integer,
  actual_usd numeric,
  usage jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  settled_at timestamp with time zone,
  CONSTRAINT ai_budget_reservations_actual_input_tokens_check CHECK (((actual_input_tokens IS NULL) OR (actual_input_tokens >= 0))),
  CONSTRAINT ai_budget_reservations_actual_output_tokens_check CHECK (((actual_output_tokens IS NULL) OR (actual_output_tokens >= 0))),
  CONSTRAINT ai_budget_reservations_actual_usd_check CHECK (((actual_usd IS NULL) OR (actual_usd >= (0)::numeric))),
  CONSTRAINT ai_budget_reservations_check CHECK (((status = 'reserved'::text) OR (settled_at IS NOT NULL))),
  CONSTRAINT ai_budget_reservations_estimated_input_tokens_check CHECK ((estimated_input_tokens >= 0)),
  CONSTRAINT ai_budget_reservations_estimated_output_tokens_check CHECK ((estimated_output_tokens >= 0)),
  CONSTRAINT ai_budget_reservations_estimated_usd_check CHECK ((estimated_usd >= (0)::numeric)),
  CONSTRAINT ai_budget_reservations_model_check CHECK ((model = ANY (ARRAY['gpt-5.6-luna'::text, 'gpt-5.6-terra'::text, 'gpt-5.6-sol'::text, 'gpt-6-astra'::text]))),
  CONSTRAINT ai_budget_reservations_route_check CHECK ((route = ANY (ARRAY['crawl_shadow_screen'::text, 'canonical_extraction'::text, 'complex_synthesis'::text, 'ra_assessment'::text, 'conflict_review'::text, 'daily_strategy'::text, 'periodic_strategy'::text]))),
  CONSTRAINT ai_budget_reservations_status_check CHECK ((status = ANY (ARRAY['reserved'::text, 'settled'::text, 'released'::text, 'failed'::text]))),
  CONSTRAINT ai_budget_reservations_job_id_fkey FOREIGN KEY (job_id) REFERENCES ai_processing_jobs(id),
  CONSTRAINT ai_budget_reservations_created_at_not_null NOT NULL created_at,
  CONSTRAINT ai_budget_reservations_estimated_input_tokens_not_null NOT NULL estimated_input_tokens,
  CONSTRAINT ai_budget_reservations_estimated_output_tokens_not_null NOT NULL estimated_output_tokens,
  CONSTRAINT ai_budget_reservations_estimated_usd_not_null NOT NULL estimated_usd,
  CONSTRAINT ai_budget_reservations_id_not_null NOT NULL id,
  CONSTRAINT ai_budget_reservations_model_not_null NOT NULL model,
  CONSTRAINT ai_budget_reservations_period_day_not_null NOT NULL period_day,
  CONSTRAINT ai_budget_reservations_period_month_not_null NOT NULL period_month,
  CONSTRAINT ai_budget_reservations_request_key_not_null NOT NULL request_key,
  CONSTRAINT ai_budget_reservations_route_not_null NOT NULL route,
  CONSTRAINT ai_budget_reservations_status_not_null NOT NULL status,
  CONSTRAINT ai_budget_reservations_usage_not_null NOT NULL usage,
  CONSTRAINT ai_budget_reservations_pkey PRIMARY KEY (id),
  CONSTRAINT ai_budget_reservations_request_key_key UNIQUE (request_key)
);
CREATE INDEX ai_budget_day_idx ON public.ai_budget_reservations USING btree (period_day, status);
CREATE INDEX ai_budget_month_idx ON public.ai_budget_reservations USING btree (period_month, status);

CREATE TABLE ai_extractions (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  job_id uuid NOT NULL,
  evidence_source_ids _uuid NOT NULL,
  confidence numeric NOT NULL,
  model text NOT NULL,
  prompt_version text NOT NULL,
  processed_at timestamp with time zone NOT NULL DEFAULT now(),
  input_hash text NOT NULL,
  result jsonb NOT NULL,
  provider_response_id text,
  provider_model text,
  model_attempts jsonb NOT NULL,
  usage jsonb NOT NULL DEFAULT '{}'::jsonb,
  CONSTRAINT ai_extractions_confidence_check CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric))),
  CONSTRAINT ai_extractions_evidence_source_ids_check CHECK ((cardinality(evidence_source_ids) > 0)),
  CONSTRAINT ai_extractions_input_hash_check CHECK ((input_hash ~ '^[a-f0-9]{64}$'::text)),
  CONSTRAINT ai_extractions_model_check CHECK ((model = ANY (ARRAY['gpt-5.6-terra'::text, 'gpt-5.6-sol'::text]))),
  CONSTRAINT ai_extractions_job_id_fkey FOREIGN KEY (job_id) REFERENCES ai_processing_jobs(id),
  CONSTRAINT ai_extractions_confidence_not_null NOT NULL confidence,
  CONSTRAINT ai_extractions_evidence_source_ids_not_null NOT NULL evidence_source_ids,
  CONSTRAINT ai_extractions_id_not_null NOT NULL id,
  CONSTRAINT ai_extractions_input_hash_not_null NOT NULL input_hash,
  CONSTRAINT ai_extractions_job_id_not_null NOT NULL job_id,
  CONSTRAINT ai_extractions_model_attempts_not_null NOT NULL model_attempts,
  CONSTRAINT ai_extractions_model_not_null NOT NULL model,
  CONSTRAINT ai_extractions_processed_at_not_null NOT NULL processed_at,
  CONSTRAINT ai_extractions_prompt_version_not_null NOT NULL prompt_version,
  CONSTRAINT ai_extractions_result_not_null NOT NULL result,
  CONSTRAINT ai_extractions_usage_not_null NOT NULL usage,
  CONSTRAINT ai_extractions_pkey PRIMARY KEY (id),
  CONSTRAINT ai_extractions_job_id_key UNIQUE (job_id)
);

CREATE TABLE ai_model_usage (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  reservation_id uuid,
  job_id uuid,
  route text NOT NULL,
  model text NOT NULL,
  provider_model text,
  provider_response_id text,
  attempts jsonb NOT NULL DEFAULT '[]'::jsonb,
  usage jsonb NOT NULL DEFAULT '{}'::jsonb,
  estimated_usd numeric NOT NULL,
  actual_usd numeric NOT NULL,
  status text NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT ai_model_usage_actual_usd_check CHECK ((actual_usd >= (0)::numeric)),
  CONSTRAINT ai_model_usage_estimated_usd_check CHECK ((estimated_usd >= (0)::numeric)),
  CONSTRAINT ai_model_usage_model_check CHECK ((model = ANY (ARRAY['gpt-5.6-luna'::text, 'gpt-5.6-terra'::text, 'gpt-5.6-sol'::text, 'gpt-6-astra'::text]))),
  CONSTRAINT ai_model_usage_route_check CHECK ((route = ANY (ARRAY['crawl_shadow_screen'::text, 'canonical_extraction'::text, 'complex_synthesis'::text, 'ra_assessment'::text, 'conflict_review'::text, 'daily_strategy'::text, 'periodic_strategy'::text]))),
  CONSTRAINT ai_model_usage_status_check CHECK ((status = ANY (ARRAY['succeeded'::text, 'failed'::text, 'skipped'::text]))),
  CONSTRAINT ai_model_usage_job_id_fkey FOREIGN KEY (job_id) REFERENCES ai_processing_jobs(id),
  CONSTRAINT ai_model_usage_reservation_id_fkey FOREIGN KEY (reservation_id) REFERENCES ai_budget_reservations(id),
  CONSTRAINT ai_model_usage_actual_usd_not_null NOT NULL actual_usd,
  CONSTRAINT ai_model_usage_attempts_not_null NOT NULL attempts,
  CONSTRAINT ai_model_usage_created_at_not_null NOT NULL created_at,
  CONSTRAINT ai_model_usage_estimated_usd_not_null NOT NULL estimated_usd,
  CONSTRAINT ai_model_usage_id_not_null NOT NULL id,
  CONSTRAINT ai_model_usage_model_not_null NOT NULL model,
  CONSTRAINT ai_model_usage_route_not_null NOT NULL route,
  CONSTRAINT ai_model_usage_status_not_null NOT NULL status,
  CONSTRAINT ai_model_usage_usage_not_null NOT NULL usage,
  CONSTRAINT ai_model_usage_pkey PRIMARY KEY (id)
);
CREATE INDEX ai_model_usage_job_idx ON public.ai_model_usage USING btree (job_id, created_at);

CREATE TABLE ai_processing_jobs (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scope_key text NOT NULL,
  input_hash text NOT NULL,
  prompt_version text NOT NULL,
  input_payload jsonb NOT NULL,
  status text NOT NULL DEFAULT 'pending'::text,
  attempts integer NOT NULL DEFAULT 0,
  available_at timestamp with time zone NOT NULL DEFAULT now(),
  lease_until timestamp with time zone,
  lease_token uuid,
  last_error text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  finished_at timestamp with time zone,
  CONSTRAINT ai_processing_jobs_attempts_check CHECK (((attempts >= 0) AND (attempts <= 4))),
  CONSTRAINT ai_processing_jobs_check CHECK (((status = 'running'::text) = ((lease_until IS NOT NULL) AND (lease_token IS NOT NULL)))),
  CONSTRAINT ai_processing_jobs_input_hash_check CHECK ((input_hash ~ '^[a-f0-9]{64}$'::text)),
  CONSTRAINT ai_processing_jobs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'running'::text, 'succeeded'::text, 'failed'::text, 'obsolete'::text]))),
  CONSTRAINT ai_processing_jobs_attempts_not_null NOT NULL attempts,
  CONSTRAINT ai_processing_jobs_available_at_not_null NOT NULL available_at,
  CONSTRAINT ai_processing_jobs_created_at_not_null NOT NULL created_at,
  CONSTRAINT ai_processing_jobs_id_not_null NOT NULL id,
  CONSTRAINT ai_processing_jobs_input_hash_not_null NOT NULL input_hash,
  CONSTRAINT ai_processing_jobs_input_payload_not_null NOT NULL input_payload,
  CONSTRAINT ai_processing_jobs_prompt_version_not_null NOT NULL prompt_version,
  CONSTRAINT ai_processing_jobs_scope_key_not_null NOT NULL scope_key,
  CONSTRAINT ai_processing_jobs_status_not_null NOT NULL status,
  CONSTRAINT ai_processing_jobs_pkey PRIMARY KEY (id),
  CONSTRAINT ai_processing_jobs_scope_key_input_hash_prompt_version_key UNIQUE (scope_key, input_hash, prompt_version)
);
CREATE INDEX ai_jobs_claim_idx ON public.ai_processing_jobs USING btree (status, available_at, created_at);

CREATE TABLE ai_shadow_queue (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scope_key text NOT NULL,
  revision bigint NOT NULL,
  request_key text NOT NULL,
  role text NOT NULL,
  periodic boolean NOT NULL DEFAULT false,
  payload jsonb NOT NULL,
  request_hash text NOT NULL,
  source_revision text NOT NULL,
  status text NOT NULL DEFAULT 'pending'::text,
  lease_token uuid,
  lease_until timestamp with time zone,
  available_at timestamp with time zone NOT NULL DEFAULT now(),
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  last_error text,
  CONSTRAINT ai_shadow_queue_check CHECK (((NOT periodic) OR (role = 'astra'::text))),
  CONSTRAINT ai_shadow_queue_check1 CHECK ((((status = 'running'::text) AND (lease_token IS NOT NULL) AND (lease_until IS NOT NULL)) OR ((status <> 'running'::text) AND (lease_token IS NULL) AND (lease_until IS NULL)))),
  CONSTRAINT ai_shadow_queue_request_hash_check CHECK ((request_hash ~ '^[0-9a-f]{64}$'::text)),
  CONSTRAINT ai_shadow_queue_revision_check CHECK ((revision > 0)),
  CONSTRAINT ai_shadow_queue_role_check CHECK ((role = ANY (ARRAY['course'::text, 'ra'::text, 'astra'::text]))),
  CONSTRAINT ai_shadow_queue_source_revision_check CHECK ((source_revision ~ '^[0-9a-f]{64}$'::text)),
  CONSTRAINT ai_shadow_queue_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'running'::text, 'review'::text, 'rejected'::text, 'failed'::text, 'uncertain'::text, 'obsolete'::text]))),
  CONSTRAINT ai_shadow_queue_available_at_not_null NOT NULL available_at,
  CONSTRAINT ai_shadow_queue_created_at_not_null NOT NULL created_at,
  CONSTRAINT ai_shadow_queue_id_not_null NOT NULL id,
  CONSTRAINT ai_shadow_queue_payload_not_null NOT NULL payload,
  CONSTRAINT ai_shadow_queue_periodic_not_null NOT NULL periodic,
  CONSTRAINT ai_shadow_queue_request_hash_not_null NOT NULL request_hash,
  CONSTRAINT ai_shadow_queue_request_key_not_null NOT NULL request_key,
  CONSTRAINT ai_shadow_queue_revision_not_null NOT NULL revision,
  CONSTRAINT ai_shadow_queue_role_not_null NOT NULL role,
  CONSTRAINT ai_shadow_queue_scope_key_not_null NOT NULL scope_key,
  CONSTRAINT ai_shadow_queue_source_revision_not_null NOT NULL source_revision,
  CONSTRAINT ai_shadow_queue_status_not_null NOT NULL status,
  CONSTRAINT ai_shadow_queue_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT ai_shadow_queue_pkey PRIMARY KEY (id),
  CONSTRAINT ai_shadow_queue_request_key_key UNIQUE (request_key),
  CONSTRAINT ai_shadow_queue_scope_key_revision_key UNIQUE (scope_key, revision)
);
CREATE INDEX ai_shadow_queue_pending ON public.ai_shadow_queue USING btree (status, available_at, created_at);
CREATE UNIQUE INDEX ai_shadow_queue_scope_running ON public.ai_shadow_queue USING btree (scope_key) WHERE (status = 'running'::text);

CREATE TABLE ai_shadow_queue_settings (
  singleton boolean NOT NULL DEFAULT true,
  max_inflight integer NOT NULL,
  CONSTRAINT ai_shadow_queue_settings_max_inflight_check CHECK ((max_inflight > 0)),
  CONSTRAINT ai_shadow_queue_settings_singleton_check CHECK (singleton),
  CONSTRAINT ai_shadow_queue_settings_max_inflight_not_null NOT NULL max_inflight,
  CONSTRAINT ai_shadow_queue_settings_singleton_not_null NOT NULL singleton,
  CONSTRAINT ai_shadow_queue_settings_pkey PRIMARY KEY (singleton)
);

CREATE TABLE ai_shadow_results (
  request_key text NOT NULL,
  reservation_id uuid NOT NULL,
  role text NOT NULL,
  route text NOT NULL,
  request_hash text NOT NULL,
  payload_hash text NOT NULL,
  schema_version text NOT NULL,
  prompt_hash text NOT NULL,
  input_payload jsonb NOT NULL,
  status text NOT NULL,
  shadow_only boolean NOT NULL DEFAULT true,
  error_code text,
  result jsonb NOT NULL,
  validation jsonb NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  generation_terminal boolean NOT NULL DEFAULT false,
  CONSTRAINT ai_shadow_results_check CHECK (((status = 'failed'::text) = (error_code IS NOT NULL))),
  CONSTRAINT ai_shadow_results_check1 CHECK ((((role = 'course'::text) AND (route = 'canonical_extraction'::text)) OR ((role = 'ra'::text) AND (route = 'ra_assessment'::text)) OR ((role = 'astra'::text) AND (route = ANY (ARRAY['daily_strategy'::text, 'periodic_strategy'::text]))))),
  CONSTRAINT ai_shadow_results_payload_hash_check CHECK ((payload_hash ~ '^[0-9a-f]{64}$'::text)),
  CONSTRAINT ai_shadow_results_prompt_hash_check CHECK ((prompt_hash ~ '^[0-9a-f]{64}$'::text)),
  CONSTRAINT ai_shadow_results_request_hash_check CHECK ((request_hash ~ '^[0-9a-f]{64}$'::text)),
  CONSTRAINT ai_shadow_results_role_check CHECK ((role = ANY (ARRAY['course'::text, 'ra'::text, 'astra'::text]))),
  CONSTRAINT ai_shadow_results_route_check CHECK ((route = ANY (ARRAY['canonical_extraction'::text, 'ra_assessment'::text, 'daily_strategy'::text, 'periodic_strategy'::text]))),
  CONSTRAINT ai_shadow_results_shadow_only_check CHECK (shadow_only),
  CONSTRAINT ai_shadow_results_status_check CHECK ((status = ANY (ARRAY['review'::text, 'rejected'::text, 'failed'::text]))),
  CONSTRAINT ai_shadow_results_reservation_id_fkey FOREIGN KEY (reservation_id) REFERENCES ai_budget_reservations(id),
  CONSTRAINT ai_shadow_results_created_at_not_null NOT NULL created_at,
  CONSTRAINT ai_shadow_results_generation_terminal_not_null NOT NULL generation_terminal,
  CONSTRAINT ai_shadow_results_input_payload_not_null NOT NULL input_payload,
  CONSTRAINT ai_shadow_results_payload_hash_not_null NOT NULL payload_hash,
  CONSTRAINT ai_shadow_results_prompt_hash_not_null NOT NULL prompt_hash,
  CONSTRAINT ai_shadow_results_request_hash_not_null NOT NULL request_hash,
  CONSTRAINT ai_shadow_results_request_key_not_null NOT NULL request_key,
  CONSTRAINT ai_shadow_results_reservation_id_not_null NOT NULL reservation_id,
  CONSTRAINT ai_shadow_results_result_not_null NOT NULL result,
  CONSTRAINT ai_shadow_results_role_not_null NOT NULL role,
  CONSTRAINT ai_shadow_results_route_not_null NOT NULL route,
  CONSTRAINT ai_shadow_results_schema_version_not_null NOT NULL schema_version,
  CONSTRAINT ai_shadow_results_shadow_only_not_null NOT NULL shadow_only,
  CONSTRAINT ai_shadow_results_status_not_null NOT NULL status,
  CONSTRAINT ai_shadow_results_validation_not_null NOT NULL validation,
  CONSTRAINT ai_shadow_results_pkey PRIMARY KEY (request_key),
  CONSTRAINT ai_shadow_results_reservation_id_key UNIQUE (reservation_id)
);

CREATE TABLE announcements (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  course_id uuid,
  external_announcement_id text NOT NULL,
  title text NOT NULL,
  body text,
  published_at timestamp with time zone,
  url text,
  content_hash text NOT NULL,
  raw_json jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT announcements_course_id_fkey FOREIGN KEY (course_id) REFERENCES courses(id),
  CONSTRAINT announcements_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT announcements_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT announcements_created_at_not_null NOT NULL created_at,
  CONSTRAINT announcements_external_announcement_id_not_null NOT NULL external_announcement_id,
  CONSTRAINT announcements_id_not_null NOT NULL id,
  CONSTRAINT announcements_source_id_not_null NOT NULL source_id,
  CONSTRAINT announcements_title_not_null NOT NULL title,
  CONSTRAINT announcements_pkey PRIMARY KEY (id),
  CONSTRAINT announcements_source_id_external_announcement_id_key UNIQUE (source_id, external_announcement_id)
);

CREATE TABLE assignments (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  course_id uuid NOT NULL,
  external_assignment_id text NOT NULL,
  title text NOT NULL,
  due_at timestamp with time zone,
  weight numeric,
  submission_status text,
  instructions text,
  rubric_url text,
  source_updated_at timestamp with time zone,
  content_hash text NOT NULL,
  raw_json jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT assignments_course_id_fkey FOREIGN KEY (course_id) REFERENCES courses(id),
  CONSTRAINT assignments_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT assignments_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT assignments_course_id_not_null NOT NULL course_id,
  CONSTRAINT assignments_created_at_not_null NOT NULL created_at,
  CONSTRAINT assignments_external_assignment_id_not_null NOT NULL external_assignment_id,
  CONSTRAINT assignments_id_not_null NOT NULL id,
  CONSTRAINT assignments_source_id_not_null NOT NULL source_id,
  CONSTRAINT assignments_title_not_null NOT NULL title,
  CONSTRAINT assignments_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT assignments_pkey PRIMARY KEY (id),
  CONSTRAINT assignments_source_id_external_assignment_id_key UNIQUE (source_id, external_assignment_id)
);
CREATE INDEX assignments_due_idx ON public.assignments USING btree (due_at);

CREATE TABLE attendance_assets (
  id bigint NOT NULL DEFAULT nextval('attendance_assets_id_seq'::regclass),
  post_id bigint,
  parent_asset_id bigint,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  source_kind text NOT NULL,
  source_url text NOT NULL,
  locator text NOT NULL DEFAULT ''::text,
  week_hint integer,
  week_hint_source text,
  heading_text text,
  doc_position integer,
  mime text,
  bytes bytea,
  sha256 text NOT NULL DEFAULT ''::text,
  byte_length integer,
  fetch_status text NOT NULL,
  fetch_error text,
  source_modified_at timestamp with time zone,
  extraction_status text NOT NULL DEFAULT 'pending'::text,
  extraction_error text,
  attempts integer NOT NULL DEFAULT 0,
  extracted_at timestamp with time zone,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  last_seen_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT attendance_assets_extraction_status_check CHECK ((extraction_status = ANY (ARRAY['pending'::text, 'not_attendance'::text, 'extracted'::text, 'extraction_ambiguous'::text, 'resource_unreadable'::text, 'failed'::text, 'superseded'::text, 'container'::text]))),
  CONSTRAINT attendance_assets_fetch_status_check CHECK ((fetch_status = ANY (ARRAY['fetched'::text, 'unreadable'::text]))),
  CONSTRAINT attendance_assets_source_kind_check CHECK ((source_kind = ANY (ARRAY['moodle_text'::text, 'moodle_image'::text, 'linked_document'::text, 'docx_image'::text]))),
  CONSTRAINT attendance_assets_parent_asset_id_fkey FOREIGN KEY (parent_asset_id) REFERENCES attendance_assets(id) ON DELETE CASCADE,
  CONSTRAINT attendance_assets_post_id_fkey FOREIGN KEY (post_id) REFERENCES attendance_posts(id) ON DELETE CASCADE,
  CONSTRAINT attendance_assets_attempts_not_null NOT NULL attempts,
  CONSTRAINT attendance_assets_course_code_not_null NOT NULL course_code,
  CONSTRAINT attendance_assets_created_at_not_null NOT NULL created_at,
  CONSTRAINT attendance_assets_extraction_status_not_null NOT NULL extraction_status,
  CONSTRAINT attendance_assets_fetch_status_not_null NOT NULL fetch_status,
  CONSTRAINT attendance_assets_id_not_null NOT NULL id,
  CONSTRAINT attendance_assets_last_seen_at_not_null NOT NULL last_seen_at,
  CONSTRAINT attendance_assets_locator_not_null NOT NULL locator,
  CONSTRAINT attendance_assets_sha256_not_null NOT NULL sha256,
  CONSTRAINT attendance_assets_source_kind_not_null NOT NULL source_kind,
  CONSTRAINT attendance_assets_source_url_not_null NOT NULL source_url,
  CONSTRAINT attendance_assets_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT attendance_assets_pkey PRIMARY KEY (id),
  CONSTRAINT attendance_assets_source_url_locator_sha256_key UNIQUE (source_url, locator, sha256)
);
CREATE INDEX attendance_assets_pending_idx ON public.attendance_assets USING btree (extraction_status) WHERE (extraction_status = ANY (ARRAY['pending'::text, 'resource_unreadable'::text]));

CREATE TABLE attendance_codes (
  id bigint NOT NULL DEFAULT nextval('attendance_codes_id_seq'::regclass),
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  week integer NOT NULL,
  activity_type text NOT NULL,
  tutorial_group text NOT NULL,
  tutorial_group_raw text,
  class_date date,
  class_time text,
  attendance_code text NOT NULL,
  confidence numeric NOT NULL,
  status text NOT NULL,
  source_kind text NOT NULL,
  source_post_url text,
  source_asset_url text,
  source_asset_id bigint,
  source_asset_sha256 text,
  source_modified_at timestamp with time zone,
  extracted_at timestamp with time zone NOT NULL DEFAULT now(),
  raw_extraction_json jsonb NOT NULL,
  validation_notes jsonb NOT NULL DEFAULT '[]'::jsonb,
  previous_code text,
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT attendance_codes_status_check CHECK ((status = ANY (ARRAY['verified'::text, 'ambiguous'::text]))),
  CONSTRAINT attendance_codes_source_asset_id_fkey FOREIGN KEY (source_asset_id) REFERENCES attendance_assets(id) ON DELETE SET NULL,
  CONSTRAINT attendance_codes_activity_type_not_null NOT NULL activity_type,
  CONSTRAINT attendance_codes_attendance_code_not_null NOT NULL attendance_code,
  CONSTRAINT attendance_codes_confidence_not_null NOT NULL confidence,
  CONSTRAINT attendance_codes_course_code_not_null NOT NULL course_code,
  CONSTRAINT attendance_codes_extracted_at_not_null NOT NULL extracted_at,
  CONSTRAINT attendance_codes_id_not_null NOT NULL id,
  CONSTRAINT attendance_codes_raw_extraction_json_not_null NOT NULL raw_extraction_json,
  CONSTRAINT attendance_codes_source_kind_not_null NOT NULL source_kind,
  CONSTRAINT attendance_codes_status_not_null NOT NULL status,
  CONSTRAINT attendance_codes_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT attendance_codes_tutorial_group_not_null NOT NULL tutorial_group,
  CONSTRAINT attendance_codes_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT attendance_codes_validation_notes_not_null NOT NULL validation_notes,
  CONSTRAINT attendance_codes_week_not_null NOT NULL week,
  CONSTRAINT attendance_codes_pkey PRIMARY KEY (id),
  CONSTRAINT attendance_codes_teaching_period_course_code_week_activity__key UNIQUE (teaching_period, course_code, week, activity_type, tutorial_group)
);

CREATE TABLE attendance_document_checks (
  id bigint NOT NULL DEFAULT nextval('attendance_document_checks_id_seq'::regclass),
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  document_url text NOT NULL,
  status text NOT NULL,
  sha256 text,
  weeks_found _int4 NOT NULL DEFAULT '{}'::integer[],
  error text,
  checked_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT attendance_document_checks_status_check CHECK ((status = ANY (ARRAY['fetched'::text, 'unreadable'::text]))),
  CONSTRAINT attendance_document_checks_checked_at_not_null NOT NULL checked_at,
  CONSTRAINT attendance_document_checks_course_code_not_null NOT NULL course_code,
  CONSTRAINT attendance_document_checks_document_url_not_null NOT NULL document_url,
  CONSTRAINT attendance_document_checks_id_not_null NOT NULL id,
  CONSTRAINT attendance_document_checks_status_not_null NOT NULL status,
  CONSTRAINT attendance_document_checks_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT attendance_document_checks_weeks_found_not_null NOT NULL weeks_found,
  CONSTRAINT attendance_document_checks_pkey PRIMARY KEY (id)
);
CREATE INDEX attendance_document_checks_latest_idx ON public.attendance_document_checks USING btree (course_code, document_url, checked_at DESC);

CREATE TABLE attendance_extraction_runs (
  id bigint NOT NULL DEFAULT nextval('attendance_extraction_runs_id_seq'::regclass),
  asset_id bigint NOT NULL,
  attempt integer NOT NULL,
  model text,
  response_id text,
  outcome text NOT NULL,
  usage jsonb,
  raw_output jsonb,
  notes jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT attendance_extraction_runs_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES attendance_assets(id) ON DELETE CASCADE,
  CONSTRAINT attendance_extraction_runs_asset_id_not_null NOT NULL asset_id,
  CONSTRAINT attendance_extraction_runs_attempt_not_null NOT NULL attempt,
  CONSTRAINT attendance_extraction_runs_created_at_not_null NOT NULL created_at,
  CONSTRAINT attendance_extraction_runs_id_not_null NOT NULL id,
  CONSTRAINT attendance_extraction_runs_notes_not_null NOT NULL notes,
  CONSTRAINT attendance_extraction_runs_outcome_not_null NOT NULL outcome,
  CONSTRAINT attendance_extraction_runs_pkey PRIMARY KEY (id)
);

CREATE TABLE attendance_notifications (
  id bigint NOT NULL DEFAULT nextval('attendance_notifications_id_seq'::regclass),
  dedupe_key text NOT NULL,
  kind text NOT NULL,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  week integer,
  message text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  delivered_at timestamp with time zone,
  CONSTRAINT attendance_notifications_kind_check CHECK ((kind = ANY (ARRAY['code_verified'::text, 'code_changed'::text, 'action_required'::text]))),
  CONSTRAINT attendance_notifications_course_code_not_null NOT NULL course_code,
  CONSTRAINT attendance_notifications_created_at_not_null NOT NULL created_at,
  CONSTRAINT attendance_notifications_dedupe_key_not_null NOT NULL dedupe_key,
  CONSTRAINT attendance_notifications_id_not_null NOT NULL id,
  CONSTRAINT attendance_notifications_kind_not_null NOT NULL kind,
  CONSTRAINT attendance_notifications_message_not_null NOT NULL message,
  CONSTRAINT attendance_notifications_payload_not_null NOT NULL payload,
  CONSTRAINT attendance_notifications_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT attendance_notifications_pkey PRIMARY KEY (id),
  CONSTRAINT attendance_notifications_dedupe_key_key UNIQUE (dedupe_key)
);

CREATE TABLE attendance_posts (
  id bigint NOT NULL DEFAULT nextval('attendance_posts_id_seq'::regclass),
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  moodle_course_id text,
  discussion_id text NOT NULL,
  post_id text NOT NULL,
  post_url text NOT NULL,
  title text,
  author text,
  posted_at timestamp with time zone,
  body_text text,
  body_html text,
  links jsonb NOT NULL DEFAULT '[]'::jsonb,
  tables jsonb NOT NULL DEFAULT '[]'::jsonb,
  attachments jsonb NOT NULL DEFAULT '[]'::jsonb,
  week_hint integer,
  content_sha256 text NOT NULL,
  first_seen_at timestamp with time zone NOT NULL DEFAULT now(),
  last_seen_at timestamp with time zone NOT NULL DEFAULT now(),
  captured_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT attendance_posts_attachments_not_null NOT NULL attachments,
  CONSTRAINT attendance_posts_captured_at_not_null NOT NULL captured_at,
  CONSTRAINT attendance_posts_content_sha256_not_null NOT NULL content_sha256,
  CONSTRAINT attendance_posts_course_code_not_null NOT NULL course_code,
  CONSTRAINT attendance_posts_discussion_id_not_null NOT NULL discussion_id,
  CONSTRAINT attendance_posts_first_seen_at_not_null NOT NULL first_seen_at,
  CONSTRAINT attendance_posts_id_not_null NOT NULL id,
  CONSTRAINT attendance_posts_last_seen_at_not_null NOT NULL last_seen_at,
  CONSTRAINT attendance_posts_links_not_null NOT NULL links,
  CONSTRAINT attendance_posts_post_id_not_null NOT NULL post_id,
  CONSTRAINT attendance_posts_post_url_not_null NOT NULL post_url,
  CONSTRAINT attendance_posts_tables_not_null NOT NULL tables,
  CONSTRAINT attendance_posts_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT attendance_posts_pkey PRIMARY KEY (id),
  CONSTRAINT attendance_posts_post_id_key UNIQUE (post_id)
);

CREATE TABLE change_events (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  entity_type text NOT NULL,
  entity_id uuid NOT NULL,
  event_type text NOT NULL,
  old_value jsonb,
  new_value jsonb,
  detected_at timestamp with time zone NOT NULL DEFAULT now(),
  content_hash text NOT NULL,
  CONSTRAINT change_events_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT change_events_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT change_events_detected_at_not_null NOT NULL detected_at,
  CONSTRAINT change_events_entity_id_not_null NOT NULL entity_id,
  CONSTRAINT change_events_entity_type_not_null NOT NULL entity_type,
  CONSTRAINT change_events_event_type_not_null NOT NULL event_type,
  CONSTRAINT change_events_id_not_null NOT NULL id,
  CONSTRAINT change_events_source_id_not_null NOT NULL source_id,
  CONSTRAINT change_events_pkey PRIMARY KEY (id)
);
CREATE INDEX change_events_entity_idx ON public.change_events USING btree (entity_type, entity_id, detected_at DESC);

CREATE TABLE courses (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  external_course_id text NOT NULL,
  name text NOT NULL,
  url text,
  term text,
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT courses_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT courses_external_course_id_not_null NOT NULL external_course_id,
  CONSTRAINT courses_id_not_null NOT NULL id,
  CONSTRAINT courses_name_not_null NOT NULL name,
  CONSTRAINT courses_source_id_not_null NOT NULL source_id,
  CONSTRAINT courses_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT courses_pkey PRIMARY KEY (id),
  CONSTRAINT courses_source_id_external_course_id_key UNIQUE (source_id, external_course_id)
);

CREATE TABLE daily_snapshots (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  snapshot_date date NOT NULL,
  timezone text NOT NULL DEFAULT 'Asia/Kuala_Lumpur'::text,
  generated_at timestamp with time zone NOT NULL DEFAULT now(),
  payload jsonb NOT NULL,
  CONSTRAINT daily_snapshots_generated_at_not_null NOT NULL generated_at,
  CONSTRAINT daily_snapshots_id_not_null NOT NULL id,
  CONSTRAINT daily_snapshots_payload_not_null NOT NULL payload,
  CONSTRAINT daily_snapshots_snapshot_date_not_null NOT NULL snapshot_date,
  CONSTRAINT daily_snapshots_timezone_not_null NOT NULL timezone,
  CONSTRAINT daily_snapshots_pkey PRIMARY KEY (id),
  CONSTRAINT daily_snapshots_snapshot_date_timezone_key UNIQUE (snapshot_date, timezone)
);

CREATE TABLE feedback_events (
  idempotency_key uuid NOT NULL,
  target_kind text NOT NULL,
  target_id uuid NOT NULL,
  request_hash text NOT NULL,
  action text NOT NULL,
  expected_revision bigint NOT NULL,
  actor text NOT NULL,
  result jsonb NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT feedback_events_action_check CHECK ((action = ANY (ARRAY['complete'::text, 'pause'::text, 'not_mine'::text, 'restore'::text, 'plan'::text]))),
  CONSTRAINT feedback_events_actor_check CHECK ((actor = 'owner_credential'::text)),
  CONSTRAINT feedback_events_expected_revision_check CHECK ((expected_revision >= 0)),
  CONSTRAINT feedback_events_target_kind_check CHECK ((target_kind = ANY (ARRAY['assignment'::text, 'task'::text]))),
  CONSTRAINT feedback_events_action_not_null NOT NULL action,
  CONSTRAINT feedback_events_actor_not_null NOT NULL actor,
  CONSTRAINT feedback_events_created_at_not_null NOT NULL created_at,
  CONSTRAINT feedback_events_expected_revision_not_null NOT NULL expected_revision,
  CONSTRAINT feedback_events_idempotency_key_not_null NOT NULL idempotency_key,
  CONSTRAINT feedback_events_request_hash_not_null NOT NULL request_hash,
  CONSTRAINT feedback_events_result_not_null NOT NULL result,
  CONSTRAINT feedback_events_target_id_not_null NOT NULL target_id,
  CONSTRAINT feedback_events_target_kind_not_null NOT NULL target_kind,
  CONSTRAINT feedback_events_pkey PRIMARY KEY (idempotency_key)
);

CREATE TABLE intelligence_events (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  canonical_key text NOT NULL,
  candidate_id uuid NOT NULL,
  scope_key text NOT NULL,
  title text NOT NULL,
  starts_at timestamp with time zone NOT NULL,
  ends_at timestamp with time zone,
  payload jsonb NOT NULL,
  evidence_source_ids _uuid NOT NULL,
  evidence_fact_ids _text NOT NULL,
  confidence numeric NOT NULL,
  model text NOT NULL,
  prompt_version text NOT NULL,
  processed_at timestamp with time zone NOT NULL DEFAULT now(),
  input_hash text NOT NULL,
  CONSTRAINT intelligence_events_check CHECK (((ends_at IS NULL) OR (ends_at >= starts_at))),
  CONSTRAINT intelligence_events_confidence_check CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric))),
  CONSTRAINT intelligence_events_evidence_fact_ids_check CHECK ((cardinality(evidence_fact_ids) > 0)),
  CONSTRAINT intelligence_events_evidence_source_ids_check CHECK ((cardinality(evidence_source_ids) > 0)),
  CONSTRAINT intelligence_events_input_hash_check CHECK ((input_hash ~ '^[a-f0-9]{64}$'::text)),
  CONSTRAINT intelligence_events_model_check CHECK ((model = ANY (ARRAY['gpt-5.6-terra'::text, 'gpt-5.6-sol'::text]))),
  CONSTRAINT intelligence_events_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES task_candidates(id),
  CONSTRAINT intelligence_events_candidate_id_not_null NOT NULL candidate_id,
  CONSTRAINT intelligence_events_canonical_key_not_null NOT NULL canonical_key,
  CONSTRAINT intelligence_events_confidence_not_null NOT NULL confidence,
  CONSTRAINT intelligence_events_evidence_fact_ids_not_null NOT NULL evidence_fact_ids,
  CONSTRAINT intelligence_events_evidence_source_ids_not_null NOT NULL evidence_source_ids,
  CONSTRAINT intelligence_events_id_not_null NOT NULL id,
  CONSTRAINT intelligence_events_input_hash_not_null NOT NULL input_hash,
  CONSTRAINT intelligence_events_model_not_null NOT NULL model,
  CONSTRAINT intelligence_events_payload_not_null NOT NULL payload,
  CONSTRAINT intelligence_events_processed_at_not_null NOT NULL processed_at,
  CONSTRAINT intelligence_events_prompt_version_not_null NOT NULL prompt_version,
  CONSTRAINT intelligence_events_scope_key_not_null NOT NULL scope_key,
  CONSTRAINT intelligence_events_starts_at_not_null NOT NULL starts_at,
  CONSTRAINT intelligence_events_title_not_null NOT NULL title,
  CONSTRAINT intelligence_events_pkey PRIMARY KEY (id),
  CONSTRAINT intelligence_events_canonical_key_key UNIQUE (canonical_key)
);

CREATE TABLE intelligence_schema_migrations (
  version text NOT NULL,
  applied_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT intelligence_schema_migrations_applied_at_not_null NOT NULL applied_at,
  CONSTRAINT intelligence_schema_migrations_version_not_null NOT NULL version,
  CONSTRAINT intelligence_schema_migrations_pkey PRIMARY KEY (version)
);

CREATE TABLE personal_item_states (
  target_kind text NOT NULL,
  target_id uuid NOT NULL,
  personal_status text NOT NULL,
  planned_at timestamp with time zone,
  revision bigint NOT NULL,
  actor text NOT NULL,
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT personal_item_states_actor_check CHECK ((actor = 'owner_credential'::text)),
  CONSTRAINT personal_item_states_personal_status_check CHECK ((personal_status = ANY (ARRAY['active'::text, 'completed'::text, 'paused'::text, 'not_mine'::text]))),
  CONSTRAINT personal_item_states_revision_check CHECK ((revision > 0)),
  CONSTRAINT personal_item_states_target_kind_check CHECK ((target_kind = ANY (ARRAY['assignment'::text, 'task'::text]))),
  CONSTRAINT personal_item_states_actor_not_null NOT NULL actor,
  CONSTRAINT personal_item_states_personal_status_not_null NOT NULL personal_status,
  CONSTRAINT personal_item_states_revision_not_null NOT NULL revision,
  CONSTRAINT personal_item_states_target_id_not_null NOT NULL target_id,
  CONSTRAINT personal_item_states_target_kind_not_null NOT NULL target_kind,
  CONSTRAINT personal_item_states_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT personal_item_states_pkey PRIMARY KEY (target_kind, target_id)
);

CREATE TABLE ra_documents (
  id uuid NOT NULL,
  source_id uuid NOT NULL,
  content_hash text NOT NULL,
  parser_version text NOT NULL,
  body bytea NOT NULL,
  text_content text NOT NULL,
  text_hash text NOT NULL,
  title text,
  final_url text NOT NULL,
  headers jsonb NOT NULL,
  fetched_at timestamp with time zone NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT ra_documents_source_id_fkey FOREIGN KEY (source_id) REFERENCES ra_sources(id),
  CONSTRAINT ra_documents_body_not_null NOT NULL body,
  CONSTRAINT ra_documents_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT ra_documents_created_at_not_null NOT NULL created_at,
  CONSTRAINT ra_documents_fetched_at_not_null NOT NULL fetched_at,
  CONSTRAINT ra_documents_final_url_not_null NOT NULL final_url,
  CONSTRAINT ra_documents_headers_not_null NOT NULL headers,
  CONSTRAINT ra_documents_id_not_null NOT NULL id,
  CONSTRAINT ra_documents_parser_version_not_null NOT NULL parser_version,
  CONSTRAINT ra_documents_source_id_not_null NOT NULL source_id,
  CONSTRAINT ra_documents_text_content_not_null NOT NULL text_content,
  CONSTRAINT ra_documents_text_hash_not_null NOT NULL text_hash,
  CONSTRAINT ra_documents_pkey PRIMARY KEY (id),
  CONSTRAINT ra_documents_source_id_content_hash_parser_version_key UNIQUE (source_id, content_hash, parser_version)
);

CREATE TABLE ra_fetch_runs (
  attempt_id uuid NOT NULL,
  source_id uuid NOT NULL,
  document_id uuid,
  requested_url text NOT NULL,
  final_url text,
  status text NOT NULL,
  error_code text,
  http_status integer,
  started_at timestamp with time zone NOT NULL,
  finished_at timestamp with time zone NOT NULL,
  result_hash text NOT NULL,
  metadata jsonb NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT ra_fetch_runs_check CHECK ((finished_at >= started_at)),
  CONSTRAINT ra_fetch_runs_status_check CHECK ((status = ANY (ARRAY['failed'::text, 'fetched_pending_review'::text]))),
  CONSTRAINT ra_fetch_runs_document_id_fkey FOREIGN KEY (document_id) REFERENCES ra_documents(id),
  CONSTRAINT ra_fetch_runs_source_id_fkey FOREIGN KEY (source_id) REFERENCES ra_sources(id),
  CONSTRAINT ra_fetch_runs_attempt_id_not_null NOT NULL attempt_id,
  CONSTRAINT ra_fetch_runs_created_at_not_null NOT NULL created_at,
  CONSTRAINT ra_fetch_runs_finished_at_not_null NOT NULL finished_at,
  CONSTRAINT ra_fetch_runs_metadata_not_null NOT NULL metadata,
  CONSTRAINT ra_fetch_runs_requested_url_not_null NOT NULL requested_url,
  CONSTRAINT ra_fetch_runs_result_hash_not_null NOT NULL result_hash,
  CONSTRAINT ra_fetch_runs_source_id_not_null NOT NULL source_id,
  CONSTRAINT ra_fetch_runs_started_at_not_null NOT NULL started_at,
  CONSTRAINT ra_fetch_runs_status_not_null NOT NULL status,
  CONSTRAINT ra_fetch_runs_pkey PRIMARY KEY (attempt_id)
);
CREATE INDEX ra_fetch_runs_source_started_idx ON public.ra_fetch_runs USING btree (source_id, started_at DESC);

CREATE TABLE ra_import_batches (
  id uuid NOT NULL,
  source_content_hash text NOT NULL,
  baseline_as_of date NOT NULL,
  comparison_as_of date NOT NULL,
  imported_at timestamp with time zone NOT NULL DEFAULT now(),
  statistics jsonb NOT NULL DEFAULT '{}'::jsonb,
  CONSTRAINT ra_import_batches_baseline_as_of_not_null NOT NULL baseline_as_of,
  CONSTRAINT ra_import_batches_comparison_as_of_not_null NOT NULL comparison_as_of,
  CONSTRAINT ra_import_batches_id_not_null NOT NULL id,
  CONSTRAINT ra_import_batches_imported_at_not_null NOT NULL imported_at,
  CONSTRAINT ra_import_batches_source_content_hash_not_null NOT NULL source_content_hash,
  CONSTRAINT ra_import_batches_statistics_not_null NOT NULL statistics,
  CONSTRAINT ra_import_batches_pkey PRIMARY KEY (id)
);

CREATE TABLE ra_opportunities (
  id uuid NOT NULL,
  legacy_id text NOT NULL,
  normalized jsonb NOT NULL,
  imported_raw jsonb NOT NULL,
  content_hash text NOT NULL,
  import_batch_id uuid NOT NULL,
  selected boolean NOT NULL DEFAULT false,
  contact_state text NOT NULL DEFAULT 'unrecorded'::text,
  first_contact_at timestamp with time zone,
  last_contact_at timestamp with time zone,
  suggested_followup_at timestamp with time zone,
  personal_notes text,
  personal_revision bigint NOT NULL DEFAULT 0,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT ra_opportunities_contact_state_check CHECK ((contact_state = ANY (ARRAY['unrecorded'::text, 'not_contacted'::text, 'contacted_waiting'::text, 'replied'::text, 'applied'::text, 'interviewing'::text, 'offered'::text, 'declined'::text, 'paused'::text]))),
  CONSTRAINT ra_opportunities_import_batch_id_fkey FOREIGN KEY (import_batch_id) REFERENCES ra_import_batches(id),
  CONSTRAINT ra_opportunities_contact_state_not_null NOT NULL contact_state,
  CONSTRAINT ra_opportunities_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT ra_opportunities_created_at_not_null NOT NULL created_at,
  CONSTRAINT ra_opportunities_id_not_null NOT NULL id,
  CONSTRAINT ra_opportunities_import_batch_id_not_null NOT NULL import_batch_id,
  CONSTRAINT ra_opportunities_imported_raw_not_null NOT NULL imported_raw,
  CONSTRAINT ra_opportunities_legacy_id_not_null NOT NULL legacy_id,
  CONSTRAINT ra_opportunities_normalized_not_null NOT NULL normalized,
  CONSTRAINT ra_opportunities_personal_revision_not_null NOT NULL personal_revision,
  CONSTRAINT ra_opportunities_selected_not_null NOT NULL selected,
  CONSTRAINT ra_opportunities_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT ra_opportunities_pkey PRIMARY KEY (id),
  CONSTRAINT ra_opportunities_legacy_id_key UNIQUE (legacy_id)
);

CREATE TABLE ra_sources (
  id uuid NOT NULL,
  source_seed_id text NOT NULL,
  original_url text NOT NULL,
  canonical_url text NOT NULL,
  normalized jsonb NOT NULL,
  imported_raw jsonb NOT NULL,
  content_hash text NOT NULL,
  import_batch_id uuid NOT NULL,
  enabled boolean NOT NULL DEFAULT false,
  access_status text NOT NULL DEFAULT 'unverified_seed'::text,
  last_success_at timestamp with time zone,
  last_attempt_at timestamp with time zone,
  http_status integer,
  final_url text,
  fetch_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT ra_sources_import_batch_id_fkey FOREIGN KEY (import_batch_id) REFERENCES ra_import_batches(id),
  CONSTRAINT ra_sources_access_status_not_null NOT NULL access_status,
  CONSTRAINT ra_sources_canonical_url_not_null NOT NULL canonical_url,
  CONSTRAINT ra_sources_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT ra_sources_created_at_not_null NOT NULL created_at,
  CONSTRAINT ra_sources_enabled_not_null NOT NULL enabled,
  CONSTRAINT ra_sources_fetch_metadata_not_null NOT NULL fetch_metadata,
  CONSTRAINT ra_sources_id_not_null NOT NULL id,
  CONSTRAINT ra_sources_import_batch_id_not_null NOT NULL import_batch_id,
  CONSTRAINT ra_sources_imported_raw_not_null NOT NULL imported_raw,
  CONSTRAINT ra_sources_normalized_not_null NOT NULL normalized,
  CONSTRAINT ra_sources_original_url_not_null NOT NULL original_url,
  CONSTRAINT ra_sources_source_seed_id_not_null NOT NULL source_seed_id,
  CONSTRAINT ra_sources_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT ra_sources_pkey PRIMARY KEY (id),
  CONSTRAINT ra_sources_source_seed_id_key UNIQUE (source_seed_id)
);

CREATE TABLE sources (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  kind text NOT NULL,
  account_label text NOT NULL,
  external_account_id text,
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT sources_kind_check CHECK ((kind = ANY (ARRAY['whatsapp'::text, 'moodle'::text, 'calendar'::text]))),
  CONSTRAINT sources_account_label_not_null NOT NULL account_label,
  CONSTRAINT sources_created_at_not_null NOT NULL created_at,
  CONSTRAINT sources_enabled_not_null NOT NULL enabled,
  CONSTRAINT sources_id_not_null NOT NULL id,
  CONSTRAINT sources_kind_not_null NOT NULL kind,
  CONSTRAINT sources_pkey PRIMARY KEY (id),
  CONSTRAINT sources_kind_account_label_key UNIQUE (kind, account_label)
);

CREATE TABLE student_class_map (
  id bigint NOT NULL DEFAULT nextval('student_class_map_id_seq'::regclass),
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  activity_type text NOT NULL,
  tutorial_group text NOT NULL,
  valid_from date,
  valid_to date,
  source text NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT student_class_map_activity_type_not_null NOT NULL activity_type,
  CONSTRAINT student_class_map_course_code_not_null NOT NULL course_code,
  CONSTRAINT student_class_map_created_at_not_null NOT NULL created_at,
  CONSTRAINT student_class_map_id_not_null NOT NULL id,
  CONSTRAINT student_class_map_source_not_null NOT NULL source,
  CONSTRAINT student_class_map_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT student_class_map_tutorial_group_not_null NOT NULL tutorial_group,
  CONSTRAINT student_class_map_pkey PRIMARY KEY (id),
  CONSTRAINT student_class_map_teaching_period_course_code_activity_type_key UNIQUE (teaching_period, course_code, activity_type, tutorial_group)
);

CREATE TABLE sync_runs (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  started_at timestamp with time zone NOT NULL DEFAULT now(),
  finished_at timestamp with time zone,
  status text NOT NULL,
  cursor text,
  items_seen integer NOT NULL DEFAULT 0,
  error_text text,
  CONSTRAINT sync_runs_status_check CHECK ((status = ANY (ARRAY['running'::text, 'success'::text, 'partial'::text, 'failed'::text]))),
  CONSTRAINT sync_runs_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT sync_runs_id_not_null NOT NULL id,
  CONSTRAINT sync_runs_items_seen_not_null NOT NULL items_seen,
  CONSTRAINT sync_runs_source_id_not_null NOT NULL source_id,
  CONSTRAINT sync_runs_started_at_not_null NOT NULL started_at,
  CONSTRAINT sync_runs_status_not_null NOT NULL status,
  CONSTRAINT sync_runs_pkey PRIMARY KEY (id)
);

CREATE TABLE task_candidates (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  extraction_id uuid NOT NULL,
  item_index integer NOT NULL,
  kind text NOT NULL,
  payload jsonb NOT NULL,
  validation_status text NOT NULL,
  validation_reasons jsonb NOT NULL,
  canonical_key text,
  evidence_source_ids _uuid NOT NULL,
  evidence_fact_ids _text NOT NULL,
  confidence numeric NOT NULL,
  model text NOT NULL,
  prompt_version text NOT NULL,
  processed_at timestamp with time zone NOT NULL DEFAULT now(),
  input_hash text NOT NULL,
  CONSTRAINT task_candidates_confidence_check CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric))),
  CONSTRAINT task_candidates_evidence_fact_ids_check CHECK ((cardinality(evidence_fact_ids) > 0)),
  CONSTRAINT task_candidates_evidence_source_ids_check CHECK ((cardinality(evidence_source_ids) > 0)),
  CONSTRAINT task_candidates_input_hash_check CHECK ((input_hash ~ '^[a-f0-9]{64}$'::text)),
  CONSTRAINT task_candidates_kind_check CHECK ((kind = ANY (ARRAY['task'::text, 'event'::text, 'announcement'::text, 'context'::text, 'relationship'::text]))),
  CONSTRAINT task_candidates_model_check CHECK ((model = ANY (ARRAY['gpt-5.6-terra'::text, 'gpt-5.6-sol'::text]))),
  CONSTRAINT task_candidates_validation_status_check CHECK ((validation_status = ANY (ARRAY['accepted'::text, 'review'::text, 'rejected'::text]))),
  CONSTRAINT task_candidates_extraction_id_fkey FOREIGN KEY (extraction_id) REFERENCES ai_extractions(id),
  CONSTRAINT task_candidates_confidence_not_null NOT NULL confidence,
  CONSTRAINT task_candidates_evidence_fact_ids_not_null NOT NULL evidence_fact_ids,
  CONSTRAINT task_candidates_evidence_source_ids_not_null NOT NULL evidence_source_ids,
  CONSTRAINT task_candidates_extraction_id_not_null NOT NULL extraction_id,
  CONSTRAINT task_candidates_id_not_null NOT NULL id,
  CONSTRAINT task_candidates_input_hash_not_null NOT NULL input_hash,
  CONSTRAINT task_candidates_item_index_not_null NOT NULL item_index,
  CONSTRAINT task_candidates_kind_not_null NOT NULL kind,
  CONSTRAINT task_candidates_model_not_null NOT NULL model,
  CONSTRAINT task_candidates_payload_not_null NOT NULL payload,
  CONSTRAINT task_candidates_processed_at_not_null NOT NULL processed_at,
  CONSTRAINT task_candidates_prompt_version_not_null NOT NULL prompt_version,
  CONSTRAINT task_candidates_validation_reasons_not_null NOT NULL validation_reasons,
  CONSTRAINT task_candidates_validation_status_not_null NOT NULL validation_status,
  CONSTRAINT task_candidates_pkey PRIMARY KEY (id),
  CONSTRAINT task_candidates_extraction_id_item_index_key UNIQUE (extraction_id, item_index)
);

CREATE TABLE task_evidence (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  task_id uuid NOT NULL,
  source_id uuid NOT NULL,
  wa_message_id uuid,
  assignment_id uuid,
  announcement_id uuid,
  excerpt text,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT task_evidence_check CHECK ((num_nonnulls(wa_message_id, assignment_id, announcement_id) = 1)),
  CONSTRAINT task_evidence_announcement_id_fkey FOREIGN KEY (announcement_id) REFERENCES announcements(id),
  CONSTRAINT task_evidence_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES assignments(id),
  CONSTRAINT task_evidence_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT task_evidence_task_id_fkey FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
  CONSTRAINT task_evidence_wa_message_id_fkey FOREIGN KEY (wa_message_id) REFERENCES wa_messages(id),
  CONSTRAINT task_evidence_created_at_not_null NOT NULL created_at,
  CONSTRAINT task_evidence_id_not_null NOT NULL id,
  CONSTRAINT task_evidence_source_id_not_null NOT NULL source_id,
  CONSTRAINT task_evidence_task_id_not_null NOT NULL task_id,
  CONSTRAINT task_evidence_pkey PRIMARY KEY (id)
);

CREATE TABLE task_intelligence (
  task_id uuid NOT NULL,
  canonical_key text NOT NULL,
  candidate_id uuid NOT NULL,
  scope_key text NOT NULL,
  assignment_id uuid,
  inferred_due_at timestamp with time zone,
  owner_kind text NOT NULL,
  urgency text NOT NULL,
  importance text NOT NULL,
  reply_needed boolean NOT NULL,
  waiting_on text NOT NULL,
  evidence_source_ids _uuid NOT NULL,
  evidence_fact_ids _text NOT NULL,
  confidence numeric NOT NULL,
  model text NOT NULL,
  prompt_version text NOT NULL,
  processed_at timestamp with time zone NOT NULL DEFAULT now(),
  input_hash text NOT NULL,
  CONSTRAINT task_intelligence_confidence_check CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric))),
  CONSTRAINT task_intelligence_evidence_fact_ids_check CHECK ((cardinality(evidence_fact_ids) > 0)),
  CONSTRAINT task_intelligence_evidence_source_ids_check CHECK ((cardinality(evidence_source_ids) > 0)),
  CONSTRAINT task_intelligence_input_hash_check CHECK ((input_hash ~ '^[a-f0-9]{64}$'::text)),
  CONSTRAINT task_intelligence_model_check CHECK ((model = ANY (ARRAY['gpt-5.6-terra'::text, 'gpt-5.6-sol'::text]))),
  CONSTRAINT task_intelligence_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES assignments(id),
  CONSTRAINT task_intelligence_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES task_candidates(id),
  CONSTRAINT task_intelligence_task_id_fkey FOREIGN KEY (task_id) REFERENCES tasks(id),
  CONSTRAINT task_intelligence_candidate_id_not_null NOT NULL candidate_id,
  CONSTRAINT task_intelligence_canonical_key_not_null NOT NULL canonical_key,
  CONSTRAINT task_intelligence_confidence_not_null NOT NULL confidence,
  CONSTRAINT task_intelligence_evidence_fact_ids_not_null NOT NULL evidence_fact_ids,
  CONSTRAINT task_intelligence_evidence_source_ids_not_null NOT NULL evidence_source_ids,
  CONSTRAINT task_intelligence_importance_not_null NOT NULL importance,
  CONSTRAINT task_intelligence_input_hash_not_null NOT NULL input_hash,
  CONSTRAINT task_intelligence_model_not_null NOT NULL model,
  CONSTRAINT task_intelligence_owner_kind_not_null NOT NULL owner_kind,
  CONSTRAINT task_intelligence_processed_at_not_null NOT NULL processed_at,
  CONSTRAINT task_intelligence_prompt_version_not_null NOT NULL prompt_version,
  CONSTRAINT task_intelligence_reply_needed_not_null NOT NULL reply_needed,
  CONSTRAINT task_intelligence_scope_key_not_null NOT NULL scope_key,
  CONSTRAINT task_intelligence_task_id_not_null NOT NULL task_id,
  CONSTRAINT task_intelligence_urgency_not_null NOT NULL urgency,
  CONSTRAINT task_intelligence_waiting_on_not_null NOT NULL waiting_on,
  CONSTRAINT task_intelligence_pkey PRIMARY KEY (task_id),
  CONSTRAINT task_intelligence_canonical_key_key UNIQUE (canonical_key)
);

CREATE TABLE tasks (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  title text NOT NULL,
  owner text,
  status text NOT NULL DEFAULT 'candidate'::text,
  due_at timestamp with time zone,
  confidence numeric,
  source_kind text NOT NULL,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  updated_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT tasks_confidence_check CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric))),
  CONSTRAINT tasks_status_check CHECK ((status = ANY (ARRAY['candidate'::text, 'confirmed'::text, 'active'::text, 'completed'::text, 'cancelled'::text, 'superseded'::text]))),
  CONSTRAINT tasks_created_at_not_null NOT NULL created_at,
  CONSTRAINT tasks_id_not_null NOT NULL id,
  CONSTRAINT tasks_source_kind_not_null NOT NULL source_kind,
  CONSTRAINT tasks_status_not_null NOT NULL status,
  CONSTRAINT tasks_title_not_null NOT NULL title,
  CONSTRAINT tasks_updated_at_not_null NOT NULL updated_at,
  CONSTRAINT tasks_pkey PRIMARY KEY (id)
);

CREATE TABLE teaching_weeks (
  teaching_period text NOT NULL,
  week integer NOT NULL,
  starts_on date NOT NULL,
  ends_on date NOT NULL,
  source text NOT NULL,
  CONSTRAINT teaching_weeks_week_check CHECK (((week >= 0) AND (week <= 20))),
  CONSTRAINT teaching_weeks_ends_on_not_null NOT NULL ends_on,
  CONSTRAINT teaching_weeks_source_not_null NOT NULL source,
  CONSTRAINT teaching_weeks_starts_on_not_null NOT NULL starts_on,
  CONSTRAINT teaching_weeks_teaching_period_not_null NOT NULL teaching_period,
  CONSTRAINT teaching_weeks_week_not_null NOT NULL week,
  CONSTRAINT teaching_weeks_pkey PRIMARY KEY (teaching_period, week)
);

CREATE TABLE wa_chats (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  external_chat_id text NOT NULL,
  name text NOT NULL,
  chat_type text,
  allowlisted boolean NOT NULL DEFAULT false,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT wa_chats_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT wa_chats_allowlisted_not_null NOT NULL allowlisted,
  CONSTRAINT wa_chats_created_at_not_null NOT NULL created_at,
  CONSTRAINT wa_chats_external_chat_id_not_null NOT NULL external_chat_id,
  CONSTRAINT wa_chats_id_not_null NOT NULL id,
  CONSTRAINT wa_chats_name_not_null NOT NULL name,
  CONSTRAINT wa_chats_source_id_not_null NOT NULL source_id,
  CONSTRAINT wa_chats_pkey PRIMARY KEY (id),
  CONSTRAINT wa_chats_source_id_external_chat_id_key UNIQUE (source_id, external_chat_id)
);

CREATE TABLE wa_messages (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL,
  chat_id uuid NOT NULL,
  external_message_id text NOT NULL,
  sender_external_id text,
  sender_name text,
  sent_at timestamp with time zone NOT NULL,
  text_body text,
  content_hash text NOT NULL,
  raw_json jsonb,
  created_at timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT wa_messages_chat_id_fkey FOREIGN KEY (chat_id) REFERENCES wa_chats(id),
  CONSTRAINT wa_messages_source_id_fkey FOREIGN KEY (source_id) REFERENCES sources(id),
  CONSTRAINT wa_messages_chat_id_not_null NOT NULL chat_id,
  CONSTRAINT wa_messages_content_hash_not_null NOT NULL content_hash,
  CONSTRAINT wa_messages_created_at_not_null NOT NULL created_at,
  CONSTRAINT wa_messages_external_message_id_not_null NOT NULL external_message_id,
  CONSTRAINT wa_messages_id_not_null NOT NULL id,
  CONSTRAINT wa_messages_sent_at_not_null NOT NULL sent_at,
  CONSTRAINT wa_messages_source_id_not_null NOT NULL source_id,
  CONSTRAINT wa_messages_pkey PRIMARY KEY (id),
  CONSTRAINT wa_messages_source_id_external_message_id_key UNIQUE (source_id, external_message_id)
);
CREATE INDEX wa_messages_chat_sent_idx ON public.wa_messages USING btree (chat_id, sent_at DESC);

CREATE VIEW intelligence_current_candidates AS
 WITH latest AS (
         SELECT DISTINCT ON (j.scope_key) e.id
           FROM (ai_extractions e
             JOIN ai_processing_jobs j ON ((j.id = e.job_id)))
          ORDER BY j.scope_key, e.processed_at DESC, e.id
        )
 SELECT c.id,
    c.extraction_id,
    c.item_index,
    c.kind,
    c.payload,
    c.validation_status,
    c.validation_reasons,
    c.canonical_key,
    c.evidence_source_ids,
    c.evidence_fact_ids,
    c.confidence,
    c.model,
    c.prompt_version,
    c.processed_at,
    c.input_hash
   FROM (task_candidates c
     JOIN latest l ON ((l.id = c.extraction_id)));

CREATE VIEW intelligence_task_brief AS
 SELECT t.id,
    COALESCE(a.title, t.title) AS title,
    t.owner,
        CASE
            WHEN (a.id IS NOT NULL) THEN
            CASE
                WHEN (a.submission_status = ANY (ARRAY['Submitted for grading'::text, 'Graded'::text])) THEN 'completed'::text
                WHEN (a.submission_status IS NULL) THEN 'candidate'::text
                ELSE 'active'::text
            END
            ELSE t.status
        END AS status,
        CASE
            WHEN (a.id IS NOT NULL) THEN a.due_at
            ELSE t.due_at
        END AS due_at,
    a.due_at AS official_due_at,
    a.submission_status,
    i.inferred_due_at,
    t.source_kind,
    i.canonical_key,
    i.owner_kind,
    i.urgency,
    i.importance,
    i.reply_needed,
    i.waiting_on,
    i.evidence_source_ids,
    i.evidence_fact_ids,
    i.confidence,
    i.model,
    i.prompt_version,
    i.processed_at,
    i.input_hash,
    i.candidate_id,
    i.assignment_id
   FROM ((tasks t
     JOIN task_intelligence i ON ((i.task_id = t.id)))
     LEFT JOIN assignments a ON ((a.id = i.assignment_id)));

CREATE OR REPLACE FUNCTION public.digest(text, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_digest$function$
;

CREATE OR REPLACE FUNCTION public.digest(bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_digest$function$
;

CREATE OR REPLACE FUNCTION public.hmac(text, text, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_hmac$function$
;

CREATE OR REPLACE FUNCTION public.hmac(bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_hmac$function$
;

CREATE OR REPLACE FUNCTION public.crypt(text, text)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_crypt$function$
;

CREATE OR REPLACE FUNCTION public.gen_salt(text)
 RETURNS text
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_gen_salt$function$
;

CREATE OR REPLACE FUNCTION public.gen_salt(text, integer)
 RETURNS text
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_gen_salt_rounds$function$
;

CREATE OR REPLACE FUNCTION public.encrypt(bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_encrypt$function$
;

CREATE OR REPLACE FUNCTION public.decrypt(bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_decrypt$function$
;

CREATE OR REPLACE FUNCTION public.encrypt_iv(bytea, bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_encrypt_iv$function$
;

CREATE OR REPLACE FUNCTION public.decrypt_iv(bytea, bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_decrypt_iv$function$
;

CREATE OR REPLACE FUNCTION public.gen_random_bytes(integer)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_random_bytes$function$
;

CREATE OR REPLACE FUNCTION public.gen_random_uuid()
 RETURNS uuid
 LANGUAGE c
 PARALLEL SAFE
AS '$libdir/pgcrypto', $function$pg_random_uuid$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_encrypt(text, text)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_encrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_encrypt_bytea(bytea, text)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_encrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_encrypt(text, text, text)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_encrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_encrypt_bytea(bytea, text, text)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_encrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_decrypt(bytea, text)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_decrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_decrypt_bytea(bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_decrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_decrypt(bytea, text, text)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_decrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_sym_decrypt_bytea(bytea, text, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_sym_decrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_encrypt(text, bytea)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_encrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_encrypt_bytea(bytea, bytea)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_encrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_encrypt(text, bytea, text)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_encrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_encrypt_bytea(bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_encrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_decrypt(bytea, bytea)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_decrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_decrypt_bytea(bytea, bytea)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_decrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_decrypt(bytea, bytea, text)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_decrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_decrypt_bytea(bytea, bytea, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_decrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_decrypt(bytea, bytea, text, text)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_decrypt_text$function$
;

CREATE OR REPLACE FUNCTION public.pgp_pub_decrypt_bytea(bytea, bytea, text, text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_pub_decrypt_bytea$function$
;

CREATE OR REPLACE FUNCTION public.pgp_key_id(bytea)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_key_id_w$function$
;

CREATE OR REPLACE FUNCTION public.armor(bytea)
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_armor$function$
;

CREATE OR REPLACE FUNCTION public.armor(bytea, text[], text[])
 RETURNS text
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_armor$function$
;

CREATE OR REPLACE FUNCTION public.dearmor(text)
 RETURNS bytea
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_dearmor$function$
;

CREATE OR REPLACE FUNCTION public.pgp_armor_headers(text, OUT key text, OUT value text)
 RETURNS SETOF record
 LANGUAGE c
 IMMUTABLE PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pgp_armor_headers$function$
;

CREATE OR REPLACE FUNCTION public.fips_mode()
 RETURNS boolean
 LANGUAGE c
 PARALLEL SAFE STRICT
AS '$libdir/pgcrypto', $function$pg_check_fipsmode$function$
;

CREATE OR REPLACE FUNCTION public.ra_reject_document_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
 RAISE EXCEPTION 'RA documents are immutable';
END $function$
;

CREATE OR REPLACE FUNCTION public.personal_feedback_reject_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
 RAISE EXCEPTION 'Feedback events are immutable';
END $function$
;

CREATE OR REPLACE FUNCTION public.show_db_tree()
 RETURNS TABLE(tree_structure text)
 LANGUAGE plpgsql
AS $function$
BEGIN
    -- First show all databases
    RETURN QUERY
    SELECT ':file_folder: ' || datname || ' (DATABASE)'
    FROM pg_database 
    WHERE datistemplate = false;

    -- Then show current database structure
    RETURN QUERY
    WITH RECURSIVE 
    -- Get schemas
    schemas AS (
        SELECT 
            n.nspname AS object_name,
            1 AS level,
            n.nspname AS path,
            'SCHEMA' AS object_type
        FROM pg_namespace n
        WHERE n.nspname NOT LIKE 'pg_%' 
        AND n.nspname != 'information_schema'
    ),

    -- Get all objects (tables, views, functions, etc.)
    objects AS (
        SELECT 
            c.relname AS object_name,
            2 AS level,
            s.path || ' → ' || c.relname AS path,
            CASE c.relkind
                WHEN 'r' THEN 'TABLE'
                WHEN 'v' THEN 'VIEW'
                WHEN 'm' THEN 'MATERIALIZED VIEW'
                WHEN 'i' THEN 'INDEX'
                WHEN 'S' THEN 'SEQUENCE'
                WHEN 'f' THEN 'FOREIGN TABLE'
            END AS object_type
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN schemas s ON n.nspname = s.object_name
        WHERE c.relkind IN ('r','v','m','i','S','f')

        UNION ALL

        SELECT 
            p.proname AS object_name,
            2 AS level,
            s.path || ' → ' || p.proname AS path,
            'FUNCTION' AS object_type
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        JOIN schemas s ON n.nspname = s.object_name
    ),

    -- Combine schemas and objects
    combined AS (
        SELECT * FROM schemas
        UNION ALL
        SELECT * FROM objects
    )

    -- Final output with tree-like formatting
    SELECT 
        REPEAT('    ', level) || 
        CASE 
            WHEN level = 1 THEN '└── :open_file_folder: '
            ELSE '    └── ' || 
                CASE object_type
                    WHEN 'TABLE' THEN ':bar_chart: '
                    WHEN 'VIEW' THEN ':eye: '
                    WHEN 'MATERIALIZED VIEW' THEN ':newspaper: '
                    WHEN 'FUNCTION' THEN ':zap: '
                    WHEN 'INDEX' THEN ':mag: '
                    WHEN 'SEQUENCE' THEN ':1234: '
                    WHEN 'FOREIGN TABLE' THEN ':globe_with_meridians: '
                    ELSE ''
                END
        END || object_name || ' (' || object_type || ')'
    FROM combined
    ORDER BY path;
END;
$function$
;

