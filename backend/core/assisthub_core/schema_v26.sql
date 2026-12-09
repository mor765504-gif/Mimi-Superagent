-- Pending fragment. I0 assigns migration version and registers with Core writer.
CREATE TABLE IF NOT EXISTS ui26_asr_jobs (
  principal TEXT NOT NULL,
  profile TEXT NOT NULL,
  session_id TEXT NOT NULL,
  request_key TEXT NOT NULL,
  upload_request_key TEXT NOT NULL,
  draft_id TEXT NOT NULL,
  draft_revision INTEGER NOT NULL CHECK(draft_revision >= 0),
  material_ref TEXT NOT NULL,
  options TEXT NOT NULL,
  attempt_id TEXT NOT NULL UNIQUE,
  task_ref TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL DEFAULT 'prepared',
  dispatched INTEGER NOT NULL DEFAULT 0 CHECK(dispatched IN (0,1)),
  created_at TEXT NOT NULL,
  PRIMARY KEY (principal, profile, session_id, request_key)
);
