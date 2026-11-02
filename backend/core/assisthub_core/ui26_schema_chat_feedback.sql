-- Pending U25 fragment. I0 assigns/installs a Core migration version.
CREATE TABLE IF NOT EXISTS chat_feedback (
    owner_ref TEXT NOT NULL,
    profile TEXT NOT NULL,
    session_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    rating TEXT CHECK (rating IN ('up', 'down') OR rating IS NULL),
    version INTEGER NOT NULL CHECK (version >= 1),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (owner_ref, profile, session_id, message_id)
);
CREATE TABLE IF NOT EXISTS chat_feedback_requests (
    owner_ref TEXT NOT NULL,
    profile TEXT NOT NULL,
    request_key TEXT NOT NULL,
    session_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    receipt TEXT NOT NULL,
    PRIMARY KEY (owner_ref, profile, request_key)
);
