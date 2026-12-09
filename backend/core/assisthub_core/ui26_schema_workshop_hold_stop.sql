-- U17 engineering control metadata. Apply ONLY to WorkshopStore's private P1
-- database, NOT the Core business database. No Core schema version is reserved.
-- WorkshopStore installs these additive tables under the existing writer lock.
CREATE TABLE IF NOT EXISTS ui26_workshop_holds (
 repo_id TEXT NOT NULL, task_id TEXT NOT NULL, body TEXT NOT NULL,
 PRIMARY KEY(repo_id, task_id)
);
CREATE TABLE IF NOT EXISTS ui26_workshop_hold_requests (
 request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL
);
