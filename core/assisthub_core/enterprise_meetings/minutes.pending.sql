-- Pending schema proposal: only I-D allocates and installs a migration.
-- Transaction and connection ownership remain with the Core caller.
CREATE TABLE enterprise_minutes (
    retry_key TEXT PRIMARY KEY NOT NULL,
    record_json TEXT NOT NULL
);
CREATE TRIGGER enterprise_minutes_no_update BEFORE UPDATE ON enterprise_minutes
BEGIN SELECT RAISE(ABORT, 'immutable minutes'); END;
CREATE TRIGGER enterprise_minutes_no_delete BEFORE DELETE ON enterprise_minutes
BEGIN SELECT RAISE(ABORT, 'immutable minutes'); END;
