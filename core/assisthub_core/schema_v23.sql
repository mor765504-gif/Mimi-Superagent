-- Pending fragment: I0 assigns migration order/version. No automatic installation.
CREATE TABLE ui26_event_tracking (
    event_id TEXT PRIMARY KEY REFERENCES events(event_id),
    handled INTEGER NOT NULL CHECK (handled IN (0, 1)),
    state_revision INTEGER NOT NULL CHECK (state_revision > 0),
    source_version INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE ui26_event_tracking_requests (
    request_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES events(event_id)
);
