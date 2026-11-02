-- AssistHub Lean Core schema v5 delta (controller-owned). Applied after v4.
-- Scheduling: real commitments (events) and planned work blocks for movable tasks.
-- Capacity comes from declared working windows, never from blank calendar space.
ALTER TABLE tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'MOVABLE'
  CHECK (kind IN ('FIXED','SEMI_FIXED','MOVABLE'));
ALTER TABLE tasks ADD COLUMN estimate_minutes INTEGER
  CHECK (estimate_minutes IS NULL OR estimate_minutes > 0);
ALTER TABLE tasks ADD COLUMN earliest_start TEXT;

CREATE TABLE events (
  event_id     TEXT PRIMARY KEY,
  title        TEXT NOT NULL CHECK (length(trim(title)) > 0),
  starts_at    TEXT NOT NULL,          -- tz-aware ISO-8601 (UTC)
  ends_at      TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('FIXED','SEMI_FIXED','WORK_BLOCK')),
  status       TEXT NOT NULL CHECK (status IN ('planned','confirmed','cancelled')),
  task_id      TEXT REFERENCES tasks(task_id),   -- set for WORK_BLOCK
  plan_run_id  TEXT,                   -- the planning run that proposed this block
  source       TEXT NOT NULL,          -- manual | hermes | planner | calendar
  notes        TEXT,
  request_key  TEXT UNIQUE,
  version      INTEGER NOT NULL DEFAULT 1,
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  CHECK (ends_at > starts_at),
  CHECK ((kind = 'WORK_BLOCK') = (task_id IS NOT NULL))
);
CREATE INDEX events_window ON events (status, starts_at);

CREATE TABLE plan_runs (
  plan_run_id   TEXT PRIMARY KEY,
  started_at    TEXT NOT NULL,
  horizon_start TEXT NOT NULL,
  horizon_end   TEXT NOT NULL,
  blocks_made   INTEGER NOT NULL,
  unplaced_json TEXT NOT NULL,          -- what did not fit, with the reason
  policy_json   TEXT NOT NULL
);
