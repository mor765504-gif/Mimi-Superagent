-- Pending additive fragment. I0 assigns version and registers with Core migrations.
CREATE TABLE ui26_routines (
 provider TEXT NOT NULL, job_id TEXT NOT NULL, state_json TEXT NOT NULL,
 PRIMARY KEY(provider, job_id)
);
CREATE TABLE ui26_routine_runs (
 provider TEXT NOT NULL, job_id TEXT NOT NULL, run_id TEXT NOT NULL,
 terminal_at TEXT NOT NULL, status TEXT NOT NULL, result_ref TEXT,
 UNIQUE(provider, run_id),
 PRIMARY KEY(provider, job_id, run_id)
);
CREATE TABLE ui26_routine_requests (
 principal TEXT NOT NULL, request_key TEXT NOT NULL, payload_json TEXT NOT NULL,
 plan_json TEXT NOT NULL, response_json TEXT,
 PRIMARY KEY(principal, request_key)
);
