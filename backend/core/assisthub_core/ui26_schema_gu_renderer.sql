-- Pending Core migration fragment. I0 assigns migration number at integration.
CREATE TABLE IF NOT EXISTS ui26_gu_messages (
  owner_ref TEXT NOT NULL,
  profile TEXT NOT NULL,
  session_id TEXT NOT NULL,
  message_id TEXT NOT NULL,
  run_id TEXT,
  record_json TEXT NOT NULL,
  PRIMARY KEY(owner_ref, profile, session_id, message_id)
);
CREATE INDEX IF NOT EXISTS ui26_gu_messages_run ON ui26_gu_messages(owner_ref, profile, session_id, run_id);
CREATE TABLE IF NOT EXISTS ui26_gu_events (
  owner_ref TEXT NOT NULL,
  profile TEXT NOT NULL,
  session_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  PRIMARY KEY(owner_ref, profile, session_id, run_id, seq)
);
CREATE TABLE IF NOT EXISTS ui26_gu_blocks (
  owner_ref TEXT NOT NULL,
  profile TEXT NOT NULL,
  session_id TEXT NOT NULL,
  message_id TEXT NOT NULL,
  block_id TEXT NOT NULL,
  run_id TEXT,
  raw_markup TEXT NOT NULL,
  catalog_version TEXT NOT NULL,
  status TEXT NOT NULL,
  state_revision INTEGER NOT NULL CHECK(state_revision >= 0),
  state_json TEXT NOT NULL,
  PRIMARY KEY(owner_ref, profile, session_id, message_id, block_id),
  FOREIGN KEY(owner_ref, profile, session_id, message_id)
    REFERENCES ui26_gu_messages(owner_ref, profile, session_id, message_id) ON DELETE CASCADE
);
