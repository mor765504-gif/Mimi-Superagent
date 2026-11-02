-- P6: apply on v8; the coordinator assigns the integration migration number.
CREATE TABLE secretary_skill_candidates (
  skill_id TEXT NOT NULL, version INTEGER NOT NULL, content_hash TEXT NOT NULL,
  candidate_json TEXT NOT NULL, state TEXT NOT NULL,
  PRIMARY KEY(skill_id, version)
);
CREATE TABLE secretary_skill_approvals (
  action_id TEXT PRIMARY KEY REFERENCES action_requests(id),
  binding_hash TEXT NOT NULL, confirmed_at TEXT NOT NULL
);
CREATE TABLE secretary_skill_releases (
  action_id TEXT PRIMARY KEY REFERENCES action_requests(id),
  plan_json TEXT NOT NULL, status TEXT NOT NULL,
  receipt_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE secretary_skill_heads (
  profile TEXT NOT NULL, skill_id TEXT NOT NULL, action_id TEXT,
  version INTEGER, content_hash TEXT, PRIMARY KEY(profile, skill_id)
);
CREATE TABLE secretary_skill_locks (
  profile TEXT NOT NULL, skill_id TEXT NOT NULL, action_id TEXT NOT NULL,
  PRIMARY KEY(profile, skill_id)
);
CREATE TABLE secretary_skill_revoked_sources (
  source_id TEXT PRIMARY KEY, revoked_at TEXT NOT NULL
);
CREATE INDEX secretary_skill_candidate_state ON secretary_skill_candidates(state);
CREATE TABLE secretary_skill_receipts (
  receipt_id INTEGER PRIMARY KEY, action_id TEXT NOT NULL REFERENCES action_requests(id),
  receipt_json TEXT NOT NULL, recorded_at TEXT NOT NULL
);
CREATE TABLE secretary_skill_withdrawals (
  profile TEXT NOT NULL, skill_id TEXT NOT NULL, version INTEGER NOT NULL,
  action_id TEXT NOT NULL REFERENCES action_requests(id), PRIMARY KEY(profile, skill_id, version)
);
CREATE TABLE secretary_skill_reviews (
  action_id TEXT NOT NULL REFERENCES action_requests(id), source_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state='needs_review'), created_at TEXT NOT NULL,
  PRIMARY KEY(action_id, source_id)
);
CREATE TABLE secretary_skill_proposals (
  action_id TEXT PRIMARY KEY REFERENCES action_requests(id), binding_hash TEXT NOT NULL
);
