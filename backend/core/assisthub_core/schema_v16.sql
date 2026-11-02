-- v16: default-only authenticated P3/P4 turns; no changes to v15 tables.
CREATE TABLE p34_turns (
    event_key TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    profile TEXT NOT NULL CHECK (profile = 'default'),
    chat TEXT NOT NULL,
    message_id TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    cancelled INTEGER NOT NULL DEFAULT 0 CHECK (cancelled IN (0,1)),
    UNIQUE(owner, profile, chat, message_id)
);
CREATE TABLE p34_operations (
    operation_key TEXT PRIMARY KEY,
    event_key TEXT NOT NULL REFERENCES p34_turns(event_key),
    tool TEXT NOT NULL,
    arguments_hash TEXT NOT NULL,
    UNIQUE(event_key, tool)
);
