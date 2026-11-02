-- Pending feature migration. I0 assigns the actual schema version and registry.
CREATE TABLE IF NOT EXISTS mimi_goals (
    goal_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    profile TEXT NOT NULL,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    sub TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL CHECK(version >= 1),
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mimi_goals_scope ON mimi_goals(owner, profile, created_at);
CREATE TABLE IF NOT EXISTS mimi_goal_steps (
    step_id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL REFERENCES mimi_goals(goal_id),
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    position INTEGER NOT NULL CHECK(position >= 0),
    done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0, 1)),
    UNIQUE(goal_id, position)
);
CREATE TABLE IF NOT EXISTS mimi_goal_requests (
    owner TEXT NOT NULL,
    profile TEXT NOT NULL,
    request_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    PRIMARY KEY(owner, profile, request_key)
);
