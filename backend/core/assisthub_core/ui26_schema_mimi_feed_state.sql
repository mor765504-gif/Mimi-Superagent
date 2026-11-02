-- Pending Core migration. I0 assigns/registers the actual schema version.
CREATE TABLE feed_states (
 owner TEXT NOT NULL,
 content_id TEXT NOT NULL,
 read_at TEXT,
 rating TEXT CHECK(rating IN ('up','down') OR rating IS NULL),
 version INTEGER NOT NULL CHECK(version >= 1),
 updated_at TEXT NOT NULL,
 PRIMARY KEY(owner, content_id)
);
CREATE TABLE feed_state_requests (
 owner TEXT NOT NULL,
 request_key TEXT NOT NULL,
 command_json TEXT NOT NULL,
 receipt_json TEXT NOT NULL,
 PRIMARY KEY(owner, request_key)
);
