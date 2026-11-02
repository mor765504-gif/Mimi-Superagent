-- Pending Core migration. I0 assigns/registers a version; adapters never install it.
CREATE TABLE ui26_notifications (
    notification_id TEXT PRIMARY KEY,
    principal TEXT NOT NULL,
    profile TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    intent TEXT NOT NULL,
    reference TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    target TEXT NOT NULL,
    outbox_id TEXT NOT NULL UNIQUE,
    outbox_key TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('reserved','published','unknown')),
    UNIQUE(principal, profile, dedupe_key)
);
CREATE TABLE ui26_notification_reads (
    principal TEXT NOT NULL,
    profile TEXT NOT NULL,
    notification_id TEXT NOT NULL REFERENCES ui26_notifications(notification_id),
    read_at TEXT NOT NULL,
    PRIMARY KEY(principal, profile, notification_id)
);
CREATE INDEX ui26_notifications_owner ON ui26_notifications(principal,profile,created_at);
