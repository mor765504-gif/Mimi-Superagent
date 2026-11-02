-- Pending schema proposal: only I-D allocates and installs a migration.
-- Transaction and connection ownership remain with the Core caller.
CREATE TABLE enterprise_minutes (
    domain_id TEXT NOT NULL,
    retry_key TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (domain_id, retry_key)
);
CREATE TRIGGER enterprise_minutes_no_update BEFORE UPDATE ON enterprise_minutes
BEGIN SELECT RAISE(ABORT, 'immutable minutes'); END;
CREATE TRIGGER enterprise_minutes_no_delete BEFORE DELETE ON enterprise_minutes
BEGIN SELECT RAISE(ABORT, 'immutable minutes'); END;
