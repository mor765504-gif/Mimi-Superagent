-- AssistHub Lean Core schema v4 delta (controller-owned). Applied after v3.
-- Waiting items: something the user is waiting for from someone else. Kept apart from
-- tasks because the next action belongs to the other side, and because "received" is
-- not "done": a reply can arrive and still leave the matter open.
CREATE TABLE waiting (
  waiting_id    TEXT PRIMARY KEY,
  subject       TEXT NOT NULL CHECK (length(trim(subject)) > 0),
  counterparty  TEXT,              -- who owes the answer, as the user names them
  channel       TEXT,              -- email | whatsapp | moodle | person | ...
  status        TEXT NOT NULL CHECK (status IN ('waiting','received','needs_more','done','cancelled')),
  since         TEXT NOT NULL,     -- when the wait started (tz-aware ISO-8601)
  expect_by     TEXT,              -- tz-aware ISO-8601 or YYYY-MM-DD
  expect_kind   TEXT CHECK (expect_kind IN ('datetime','date')),
  last_event_at TEXT NOT NULL,     -- last time anything changed on this item
  notes         TEXT,
  origin        TEXT NOT NULL,
  request_key   TEXT UNIQUE,
  version       INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  closed_at     TEXT,
  CHECK ((expect_by IS NULL) = (expect_kind IS NULL)),
  CHECK ((status IN ('done','cancelled')) = (closed_at IS NOT NULL))
);
CREATE INDEX waiting_open ON waiting (status, expect_by);

CREATE TABLE waiting_events (
  id         INTEGER PRIMARY KEY,
  waiting_id TEXT NOT NULL REFERENCES waiting(waiting_id),
  command    TEXT NOT NULL,
  args_json  TEXT NOT NULL,
  status     TEXT NOT NULL,        -- status after the command
  version    INTEGER NOT NULL,
  at         TEXT NOT NULL
);
CREATE INDEX waiting_events_item ON waiting_events (waiting_id, id);
