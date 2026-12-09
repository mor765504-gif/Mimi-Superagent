-- AssistHub Lean Core schema v3 delta (controller-owned). Applied after v2.
-- Minimum secretary task state. Only new tables: existing data is untouched.
-- Every change goes through a named command (record_task, complete_task, snooze,
-- reschedule_task) inside Core's single writer and is logged in task_events.
CREATE TABLE tasks (
  task_id       TEXT PRIMARY KEY,
  title         TEXT NOT NULL CHECK (length(trim(title)) > 0),
  notes         TEXT,
  due_at        TEXT,              -- tz-aware ISO-8601 when due_kind='datetime'; YYYY-MM-DD when 'date'
  due_kind      TEXT CHECK (due_kind IN ('datetime','date')),
  status        TEXT NOT NULL CHECK (status IN ('open','done','cancelled')),
  snoozed_until TEXT,              -- tz-aware ISO-8601; hidden from open lists until then
  origin        TEXT NOT NULL,     -- who recorded it: hermes | manual | ...
  request_key   TEXT UNIQUE,       -- idempotency key of the recording command
  version       INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  completed_at  TEXT,
  CHECK ((due_at IS NULL) = (due_kind IS NULL)),
  CHECK ((status = 'done') = (completed_at IS NOT NULL))
);
CREATE INDEX tasks_open_due ON tasks (status, due_at);

CREATE TABLE task_events (
  id          INTEGER PRIMARY KEY,
  task_id     TEXT NOT NULL REFERENCES tasks(task_id),
  command     TEXT NOT NULL,
  args_json   TEXT NOT NULL,
  version     INTEGER NOT NULL,     -- task version after the command
  at          TEXT NOT NULL
);
CREATE INDEX task_events_task ON task_events (task_id, id);
