-- Pending integration: caller owns connection and transaction boundaries.
CREATE TABLE meeting_action_intents (
  request_key TEXT PRIMARY KEY, binding TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('pending','unknown','complete')),
  task_id TEXT, receipt TEXT,
  CHECK ((state = 'complete' AND task_id IS NOT NULL AND receipt IS NOT NULL)
      OR (state != 'complete' AND task_id IS NULL AND receipt IS NULL))
);
CREATE TRIGGER meeting_action_no_delete BEFORE DELETE ON meeting_action_intents
BEGIN SELECT RAISE(ABORT, 'immutable intent'); END;
CREATE TRIGGER meeting_action_binding_immutable BEFORE UPDATE ON meeting_action_intents
WHEN NEW.request_key != OLD.request_key OR NEW.binding != OLD.binding OR OLD.state = 'complete'
BEGIN SELECT RAISE(ABORT, 'immutable intent'); END;
