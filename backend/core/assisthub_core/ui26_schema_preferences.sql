-- I0 assigns the migration number and registers this fragment in Core.
CREATE TABLE IF NOT EXISTS ui26_preferences (
    principal TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version >= 1),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ui26_preference_requests (
    principal TEXT NOT NULL,
    request_key TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    saved_version INTEGER NOT NULL,
    PRIMARY KEY(principal, request_key)
);
CREATE TABLE IF NOT EXISTS ui26_preference_consumers (
    principal TEXT NOT NULL,
    consumer TEXT NOT NULL,
    version INTEGER NOT NULL,
    reason TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY(principal, consumer)
);
CREATE TABLE IF NOT EXISTS ui26_preference_effects (
    principal TEXT NOT NULL,
    consumer TEXT NOT NULL,
    request_key TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    local_day TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','succeeded','failed','unknown')),
    receipt_json TEXT,
    PRIMARY KEY(principal, consumer, request_key)
);
