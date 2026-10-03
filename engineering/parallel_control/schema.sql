-- Engineering-only state; SQLite DELETE/FULL, one process owns writer.lock.
CREATE TABLE metadata (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
 controller_epoch INTEGER NOT NULL, controller_principal TEXT NOT NULL,
 controller_state TEXT NOT NULL, capacity INTEGER NOT NULL, integration_slots INTEGER NOT NULL,
 new_writes_stopped INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE tasks (task_id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE operations (op_id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE claims (
 repo_id TEXT NOT NULL, owner_ref TEXT NOT NULL, resource_id TEXT NOT NULL,
 scope TEXT NOT NULL, body TEXT NOT NULL,
 PRIMARY KEY(owner_ref,resource_id,scope)
);
CREATE TABLE evidence (evidence_id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, repo_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE requests (request_id TEXT PRIMARY KEY, binding TEXT NOT NULL, body TEXT NOT NULL, repo_id TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE checkpoints (checkpoint_id TEXT PRIMARY KEY, repo_id TEXT NOT NULL,
 new_principal TEXT NOT NULL, expected_epoch INTEGER NOT NULL, body TEXT NOT NULL);
CREATE TABLE termination_receipts (owner_ref TEXT PRIMARY KEY, receipt_ref TEXT NOT NULL);
CREATE TABLE controller_leases (repo_id TEXT PRIMARY KEY, body TEXT NOT NULL,
 last_wall REAL NOT NULL, last_monotonic REAL NOT NULL);
PRAGMA user_version=2;
