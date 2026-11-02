-- Pending Core migration. I0 allocates the migration version at integration.
-- Apply only through the existing Core single writer, never from the UI host.
CREATE TABLE IF NOT EXISTS ui26_approvals (
 approval_id TEXT PRIMARY KEY,
 principal TEXT NOT NULL,
 profile TEXT NOT NULL,
 session_id TEXT NOT NULL,
 run_id TEXT NOT NULL,
 request_id TEXT NOT NULL,
 message_id TEXT NOT NULL,
 document TEXT NOT NULL,
 status TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version > 0),
 UNIQUE(principal, profile, run_id, request_id)
);
CREATE INDEX IF NOT EXISTS ui26_approval_session ON ui26_approvals(principal, profile, session_id);
CREATE TABLE IF NOT EXISTS ui26_approval_requests (
 principal TEXT NOT NULL,
 profile TEXT NOT NULL,
 request_key TEXT NOT NULL,
 fingerprint TEXT NOT NULL,
 approval_id TEXT NOT NULL REFERENCES ui26_approvals(approval_id),
 PRIMARY KEY(principal, profile, request_key)
);
