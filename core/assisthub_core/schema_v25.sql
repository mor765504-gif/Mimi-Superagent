-- Pending Core fragment. I0 alone assigns a migration version and registers it.
CREATE TABLE ui26_attachment_uploads (
    principal TEXT NOT NULL,
    profile TEXT NOT NULL,
    session_id TEXT NOT NULL,
    request_key TEXT NOT NULL,
    original_name TEXT NOT NULL,
    declared_mime TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    status TEXT NOT NULL CHECK(status IN ('uploading','registered','failed','cancelled','bound')),
    material_ref TEXT,
    error TEXT,
    message_id TEXT,
    PRIMARY KEY (principal, profile, session_id, request_key)
);
CREATE INDEX ui26_attachment_message ON ui26_attachment_uploads(principal, profile, session_id, message_id);
