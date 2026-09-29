CREATE TABLE research_requests (
 execution_id TEXT PRIMARY KEY,
 owner TEXT NOT NULL, profile TEXT NOT NULL, request_key TEXT NOT NULL,
 operation TEXT NOT NULL, input_json TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('pending','running','complete','cancelled')),
 generation INTEGER NOT NULL DEFAULT 0, attempt_id TEXT,
 created_at TEXT NOT NULL,
 UNIQUE(owner, profile, operation, request_key)
);
CREATE TABLE research_results (
 execution_id TEXT PRIMARY KEY REFERENCES research_requests(execution_id),
 result_json TEXT NOT NULL, recorded_at TEXT NOT NULL
);
CREATE INDEX research_scope ON research_requests(owner, profile, created_at);
CREATE TABLE research_attempt_usage (
 execution_id TEXT NOT NULL REFERENCES research_requests(execution_id),
 attempt_id TEXT NOT NULL, generation INTEGER NOT NULL,
 usage_refs_json TEXT,
 PRIMARY KEY(execution_id, attempt_id)
);
