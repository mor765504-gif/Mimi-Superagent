-- Travel domain is additive. Rollback must retain these tables and receipts.
CREATE TABLE travel_comparisons (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL, request_key TEXT NOT NULL,
 query_json TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL,
 latest_attempt_id TEXT, job_id INTEGER REFERENCES jobs(id), coverage_json TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, watch_id TEXT, watch_version INTEGER,
 UNIQUE(owner,profile,request_key)
);
CREATE TABLE travel_offers (
 comparison_id TEXT NOT NULL REFERENCES travel_comparisons(id), offer_id TEXT NOT NULL,
 version INTEGER NOT NULL, snapshot_json TEXT NOT NULL, observed_at TEXT NOT NULL,
 PRIMARY KEY(comparison_id,offer_id,version)
);
CREATE TABLE travel_promotions (
 owner TEXT NOT NULL, rule_id TEXT NOT NULL, version INTEGER NOT NULL,
 comparison_id TEXT, material_ref TEXT, snapshot_json TEXT NOT NULL,
 PRIMARY KEY(owner,rule_id,version)
);
CREATE TABLE travel_watches (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL,
 snapshot_json TEXT NOT NULL, next_check_at TEXT, expires_at TEXT NOT NULL,
 baseline_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE travel_deliveries (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, comparison_id TEXT, watch_id TEXT,
 watch_version INTEGER, target_chat TEXT NOT NULL, revision INTEGER NOT NULL,
 event_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
 message_id TEXT, snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE travel_requests (
 owner TEXT NOT NULL, operation TEXT NOT NULL, request_key TEXT NOT NULL,
 response_json TEXT NOT NULL, PRIMARY KEY(owner,operation,request_key)
);
CREATE TABLE travel_resources (
 resource TEXT PRIMARY KEY, comparison_id TEXT NOT NULL, attempt_id TEXT NOT NULL, lease_until TEXT NOT NULL
);
CREATE TABLE travel_materials (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, blob_sha TEXT NOT NULL REFERENCES blobs(sha256),
 created_at TEXT NOT NULL
);
CREATE TABLE travel_actions (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, chat TEXT NOT NULL, comparison_id TEXT,
 revision INTEGER, payload_json TEXT NOT NULL, expires_at TEXT NOT NULL, response_json TEXT
);
CREATE TABLE travel_ingress (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, operation TEXT NOT NULL, message_id TEXT NOT NULL,
 payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(owner,operation,message_id)
);
CREATE INDEX travel_due ON travel_watches(status,next_check_at);
