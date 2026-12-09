-- Pending UI26 groups fragment. I0 assigns/registers the migration version.
CREATE TABLE IF NOT EXISTS ui26_groups (
  resource_id TEXT PRIMARY KEY,
  owner_ref TEXT NOT NULL,
  profile TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('group','side')),
  session_id TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  members_json TEXT NOT NULL,
  parent_session_id TEXT,
  fork_basis TEXT,
  state TEXT NOT NULL CHECK(state IN ('pending','active','deleted')),
  version INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ui26_groups_owner ON ui26_groups(owner_ref, profile, state);
CREATE TABLE IF NOT EXISTS ui26_group_requests (
  owner_ref TEXT NOT NULL,
  profile TEXT NOT NULL,
  request_key TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  resource_id TEXT NOT NULL REFERENCES ui26_groups(resource_id),
  receipt_json TEXT,
  PRIMARY KEY(owner_ref,profile,request_key)
);
