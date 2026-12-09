-- v17: host-bound context. Existing version is the monotonic revision.
-- Rebuild both tables atomically to remove SQLite's inline subject UNIQUE;
-- retain IDs, history, versions and legacy replay keys without disabling FKs.
CREATE TABLE context_items_v17 (
  context_id TEXT PRIMARY KEY,
  subject_key TEXT NOT NULL CHECK (length(trim(subject_key)) > 0),
  domain TEXT,
  summary TEXT NOT NULL CHECK (length(trim(summary)) > 0),
  lifecycle TEXT NOT NULL CHECK (lifecycle IN ('stable','active','temporary','historical')),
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
INSERT INTO context_items_v17 SELECT *, 'legacy', 'shared' FROM context_items;
CREATE TABLE context_events_v17 (
  id INTEGER PRIMARY KEY,
  context_id TEXT NOT NULL REFERENCES context_items_v17(context_id),
  command TEXT NOT NULL CHECK (command IN ('create','update','close')),
  summary TEXT NOT NULL,
  lifecycle TEXT NOT NULL,
  request_key TEXT,
  version INTEGER NOT NULL,
  at TEXT NOT NULL,
  owner_ref TEXT NOT NULL DEFAULT 'legacy',
  scope TEXT NOT NULL DEFAULT 'shared',
  UNIQUE (owner_ref, scope, request_key)
);
INSERT INTO context_events_v17 SELECT *, 'legacy', 'shared' FROM context_events;
DROP TABLE context_events;
DROP TABLE context_items;
ALTER TABLE context_items_v17 RENAME TO context_items;
ALTER TABLE context_events_v17 RENAME TO context_events;
CREATE INDEX context_items_lifecycle ON context_items (owner_ref, scope, lifecycle, importance);
CREATE INDEX context_events_item ON context_events (context_id, id);
