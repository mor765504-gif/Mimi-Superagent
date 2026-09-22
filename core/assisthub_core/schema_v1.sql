-- AssistHub Lean Core canonical schema v1 (controller-owned).
-- Applied only by the single-writer Core. Lanes add tables only via a
-- controller-approved schema_v2 file, never ad hoc.
PRAGMA foreign_keys = ON;

CREATE TABLE schema_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- Raw source events. One row per (idempotency_key, content_hash) version.
CREATE TABLE source_events (
  id              INTEGER PRIMARY KEY,
  idempotency_key TEXT NOT NULL,
  version         INTEGER NOT NULL,
  source          TEXT NOT NULL,
  source_event_id TEXT NOT NULL,
  kind            TEXT NOT NULL,
  content_hash    TEXT NOT NULL,
  occurred_at     TEXT,
  observed_at     TEXT NOT NULL,
  ingested_at     TEXT NOT NULL,
  payload_json    TEXT NOT NULL,
  blob_refs_json  TEXT NOT NULL DEFAULT '[]',
  UNIQUE (idempotency_key, version),
  UNIQUE (idempotency_key, content_hash)
);
CREATE INDEX source_events_source_time ON source_events (source, observed_at);

CREATE TABLE receipts (
  receipt_id      TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL,
  status          TEXT NOT NULL CHECK (status IN ('accepted','duplicate','conflict')),
  content_hash    TEXT NOT NULL,
  event_id        INTEGER NOT NULL REFERENCES source_events(id),
  recorded_at     TEXT NOT NULL
);

CREATE TABLE blobs (
  sha256     TEXT PRIMARY KEY,
  media_type TEXT NOT NULL,
  bytes      INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

-- Work queue with short leases and attempt fencing.
CREATE TABLE jobs (
  id             INTEGER PRIMARY KEY,
  kind           TEXT NOT NULL,
  dedupe_key     TEXT UNIQUE,
  input_version  TEXT NOT NULL,
  payload_json   TEXT NOT NULL,
  state          TEXT NOT NULL CHECK (state IN ('queued','leased','done','failed','uncertain')),
  attempt_id     TEXT,
  attempts       INTEGER NOT NULL DEFAULT 0,
  max_attempts   INTEGER NOT NULL DEFAULT 5,
  lease_until    TEXT,
  run_after      TEXT NOT NULL,
  last_error     TEXT,
  result_json    TEXT,
  updated_at     TEXT NOT NULL
);
CREATE INDEX jobs_ready ON jobs (state, run_after);

CREATE TABLE usage_ledger (
  attempt_id          TEXT PRIMARY KEY,
  subsystem           TEXT NOT NULL,
  provider            TEXT NOT NULL,
  requested_model     TEXT,
  response_model      TEXT,
  billing_mode        TEXT NOT NULL,
  request_id          TEXT,
  started_at          TEXT NOT NULL,
  input_tokens        INTEGER,
  cached_input_tokens INTEGER,
  output_tokens       INTEGER,
  cost_usd            REAL,
  cost_status         TEXT NOT NULL CHECK (cost_status IN ('known','estimated','unknown')),
  pricing_version     TEXT,
  raw_usage_json      TEXT,
  CHECK (cost_status <> 'unknown' OR cost_usd IS NULL)
);
CREATE INDEX usage_ledger_time ON usage_ledger (started_at);

-- Source health observations written by Ops / adapters via ingest (kind='health').
CREATE TABLE source_health (
  source        TEXT PRIMARY KEY,
  state         TEXT NOT NULL CHECK (state IN ('green','yellow','grey','red')),
  detail        TEXT,
  observed_at   TEXT NOT NULL,
  last_ok_at    TEXT
);

-- Controlled external actions and their approvals.
CREATE TABLE action_requests (
  id            TEXT PRIMARY KEY,
  action_type   TEXT NOT NULL,
  level         TEXT NOT NULL CHECK (level IN ('P0','P1','P2','P3')),
  target        TEXT NOT NULL,
  body_hash     TEXT NOT NULL,
  state         TEXT NOT NULL CHECK (state IN ('staged','approved','executing','done','failed','unknown_effect','expired')),
  approval_json TEXT,
  expires_at    TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
