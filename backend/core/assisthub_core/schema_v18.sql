-- v18: terminal context withdrawal and durable content confirmations. Forward only.
CREATE TABLE context_items_v18 (
  context_id TEXT PRIMARY KEY,
  subject_key TEXT NOT NULL CHECK (length(trim(subject_key)) > 0),
  domain TEXT,
  summary TEXT NOT NULL CHECK (length(trim(summary)) > 0),
  lifecycle TEXT NOT NULL CHECK (lifecycle IN ('stable','active','temporary','historical','withdrawn')),
  importance TEXT NOT NULL CHECK (importance IN ('high','medium','low')),
  valid_until TEXT,
  source TEXT NOT NULL,
  source_ref TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  owner_ref TEXT NOT NULL DEFAULT 'legacy' CHECK (length(trim(owner_ref)) > 0),
  scope TEXT NOT NULL DEFAULT 'shared' CHECK (length(trim(scope)) > 0),
  UNIQUE (owner_ref, scope, subject_key)
);
INSERT INTO context_items_v18 SELECT * FROM context_items;
CREATE TABLE context_events_v18 (
  id INTEGER PRIMARY KEY,
  context_id TEXT NOT NULL REFERENCES context_items_v18(context_id),
  command TEXT NOT NULL CHECK (command IN ('create','update','close','withdraw')),
  summary TEXT NOT NULL,
  lifecycle TEXT NOT NULL,
  request_key TEXT,
  version INTEGER NOT NULL,
  at TEXT NOT NULL,
  owner_ref TEXT NOT NULL DEFAULT 'legacy',
  scope TEXT NOT NULL DEFAULT 'shared',
  UNIQUE (owner_ref, scope, request_key)
);
INSERT INTO context_events_v18 SELECT * FROM context_events;
DROP TABLE context_events;
DROP TABLE context_items;
ALTER TABLE context_items_v18 RENAME TO context_items;
ALTER TABLE context_events_v18 RENAME TO context_events;
CREATE INDEX context_items_lifecycle ON context_items (owner_ref, scope, lifecycle, importance);
CREATE INDEX context_events_item ON context_events (context_id, id);

-- Content identity is distinct from the original envelope integrity hash.
ALTER TABLE source_events ADD COLUMN snapshot_hash TEXT;
ALTER TABLE source_events ADD COLUMN last_confirmed_at TEXT;
ALTER TABLE source_events ADD COLUMN last_confirmed_attempt_id TEXT;
CREATE INDEX source_events_snapshot ON source_events (idempotency_key, snapshot_hash);
CREATE INDEX source_events_confirmation ON source_events (idempotency_key, last_confirmed_at, version);
-- Each ingest receipt records its observation, even for duplicate/stale content.
CREATE TABLE source_observations (
  receipt_id TEXT PRIMARY KEY REFERENCES receipts(receipt_id),
  event_id INTEGER NOT NULL REFERENCES source_events(id),
  observed_at TEXT NOT NULL,
  attempt_id TEXT
);
CREATE INDEX source_observations_event ON source_observations (event_id, observed_at);
-- NULL confirmation time preserves the legacy arrival-version ordering.
CREATE VIEW source_event_latest AS
SELECT e.* FROM source_events e
WHERE NOT EXISTS (
  SELECT 1 FROM source_events newer
  WHERE newer.idempotency_key = e.idempotency_key
    AND (COALESCE(newer.last_confirmed_at, '') > COALESCE(e.last_confirmed_at, '')
      OR (COALESCE(newer.last_confirmed_at, '') = COALESCE(e.last_confirmed_at, '')
          AND newer.version > e.version))
);
