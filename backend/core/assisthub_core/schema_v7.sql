-- AssistHub Lean Core schema v7 delta (controller-owned). Applied after v6.
-- Context registry: where the user currently stands, one row per subject ("CUHK exchange
-- application", "phone"). Only confirmed summaries live here -- never a copied
-- conversation. It is current state, not a knowledge graph: one row per subject_key,
-- updated in place, with a short history in context_events.
CREATE TABLE context_items (
  context_id   TEXT PRIMARY KEY,
  subject_key  TEXT NOT NULL UNIQUE CHECK (length(trim(subject_key)) > 0),
  domain       TEXT,              -- study | work | health | money | life | ...
  summary      TEXT NOT NULL CHECK (length(trim(summary)) > 0),
  lifecycle    TEXT NOT NULL CHECK (lifecycle IN ('stable','active','temporary','historical')),
  importance   TEXT NOT NULL CHECK (importance IN ('high','medium','low')),
  valid_until  TEXT,              -- YYYY-MM-DD or tz-aware ISO-8601; NULL = until changed
  source       TEXT NOT NULL,     -- hermes | share_intake | ...
  source_ref   TEXT,              -- e.g. the share-intake snapshot id, never a full URL
  version      INTEGER NOT NULL DEFAULT 1,
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);
CREATE INDEX context_items_lifecycle ON context_items (lifecycle, importance);

CREATE TABLE context_events (
  id          INTEGER PRIMARY KEY,
  context_id  TEXT NOT NULL REFERENCES context_items(context_id),
  command     TEXT NOT NULL CHECK (command IN ('create','update','close')),
  summary     TEXT NOT NULL,     -- the summary after the command
  lifecycle   TEXT NOT NULL,
  request_key TEXT UNIQUE,       -- a repeated write with the same key is not applied twice
  version     INTEGER NOT NULL,
  at          TEXT NOT NULL
);
CREATE INDEX context_events_item ON context_events (context_id, id);
