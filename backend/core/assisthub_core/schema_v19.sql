-- D06/D10 thin Case identity, typed relations and exact successful receipts.
-- trim explicitly includes ASCII whitespace; SQLite default trims spaces only.
-- Additive only: v18 rows/definitions remain untouched. No domain evaluator.
CREATE TABLE cases (
  case_id TEXT PRIMARY KEY NOT NULL CHECK (length(trim(case_id, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  kind TEXT NOT NULL CHECK (length(kind) BETWEEN 1 AND 64 AND substr(kind,1,1) GLOB '[a-z]' AND kind NOT GLOB '*[^a-z0-9_]*'),
  subject TEXT NOT NULL CHECK (length(trim(subject, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) BETWEEN 1 AND 500 AND subject = trim(subject, char(9)||char(10)||char(11)||char(12)||char(13)||' ')),
  lifecycle TEXT NOT NULL CHECK (lifecycle IN ('open','closed')),
  outcome TEXT CHECK (outcome IS NULL OR (length(outcome) BETWEEN 1 AND 64 AND substr(outcome,1,1) GLOB '[a-z]' AND outcome NOT GLOB '*[^a-z0-9_]*')),
  version INTEGER NOT NULL DEFAULT 1 CHECK (typeof(version) = 'integer' AND version > 0),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  owner_ref TEXT NOT NULL CHECK (length(trim(owner_ref, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  scope TEXT NOT NULL CHECK (length(trim(scope, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  UNIQUE (case_id, owner_ref, scope)
);
CREATE INDEX cases_scope ON cases(owner_ref, scope, lifecycle);

CREATE TABLE case_relations (
  relation_id TEXT PRIMARY KEY NOT NULL CHECK (length(trim(relation_id, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  case_id TEXT NOT NULL REFERENCES cases(case_id),
  object_kind TEXT NOT NULL CHECK (object_kind IN ('task','waiting','event','context','material','evidence')),
  object_id TEXT NOT NULL CHECK (length(trim(object_id, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  relation_type TEXT NOT NULL CHECK (length(relation_type) BETWEEN 1 AND 64 AND substr(relation_type,1,1) GLOB '[a-z]' AND relation_type NOT GLOB '*[^a-z0-9_]*'),
  source_ref TEXT CHECK (source_ref IS NULL OR length(trim(source_ref, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  created_at TEXT NOT NULL
);
CREATE INDEX case_relations_case ON case_relations(case_id);

CREATE TABLE case_events (
  owner_ref TEXT NOT NULL CHECK (length(trim(owner_ref, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  scope TEXT NOT NULL CHECK (length(trim(scope, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  request_key TEXT NOT NULL CHECK (length(request_key) <= 256 AND length(trim(request_key, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  case_id TEXT NOT NULL,
  command TEXT NOT NULL CHECK (command IN ('record_case','update_case')),
  request_hash TEXT NOT NULL CHECK (length(request_hash) = 64 AND request_hash NOT GLOB '*[^0-9a-f]*'),
  receipt_json TEXT NOT NULL CHECK (json_valid(receipt_json) AND json_type(receipt_json) = 'object' AND json_type(receipt_json,'$.applied') IS 'true'),
  recorded_at TEXT NOT NULL,
  PRIMARY KEY (owner_ref, scope, request_key),
  FOREIGN KEY (case_id, owner_ref, scope) REFERENCES cases(case_id, owner_ref, scope)
);
CREATE INDEX case_events_case ON case_events(case_id);

CREATE TABLE interpretation_receipts (
  request_key TEXT NOT NULL CHECK (length(request_key) <= 256 AND length(trim(request_key, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  proposal_hash TEXT NOT NULL CHECK (length(proposal_hash) = 64 AND proposal_hash NOT GLOB '*[^0-9a-f]*'),
  source_refs_json TEXT NOT NULL CHECK (json_valid(source_refs_json) AND json_type(source_refs_json) = 'array' AND json_array_length(source_refs_json) BETWEEN 1 AND 128),
  effects_json TEXT NOT NULL CHECK (json_valid(effects_json) AND json_type(effects_json) = 'array' AND json_array_length(effects_json) BETWEEN 1 AND 64),
  applied_at TEXT NOT NULL,
  owner_ref TEXT NOT NULL CHECK (length(trim(owner_ref, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  scope TEXT NOT NULL CHECK (length(trim(scope, char(9)||char(10)||char(11)||char(12)||char(13)||' ')) > 0),
  receipt_json TEXT NOT NULL CHECK (json_valid(receipt_json) AND json_type(receipt_json) = 'object' AND json_type(receipt_json,'$.applied') IS 'true'),
  PRIMARY KEY (owner_ref, scope, request_key)
);
