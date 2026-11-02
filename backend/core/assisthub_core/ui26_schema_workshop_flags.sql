-- Pending fragment, no migration number. Apply on the engineering control Store
-- connection, by its host writer only; NOT on a second lab/Core database.
CREATE TABLE IF NOT EXISTS ui26_flag_decisions (
 decision_ref TEXT PRIMARY KEY, repo_id TEXT NOT NULL, incident_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version > 0), request_key TEXT NOT NULL,
 binding TEXT NOT NULL, body TEXT NOT NULL,
 UNIQUE(repo_id, incident_id, version), UNIQUE(repo_id, request_key)
);
CREATE TABLE IF NOT EXISTS ui26_flag_effects (
 decision_ref TEXT PRIMARY KEY REFERENCES ui26_flag_decisions(decision_ref),
 repo_id TEXT NOT NULL, body TEXT NOT NULL
);
