-- Enterprise finance, minutes, and transcript schemas.
CREATE TABLE finance_documents (document_id TEXT PRIMARY KEY, current_revision TEXT NOT NULL);
CREATE TABLE finance_revisions (document_id TEXT NOT NULL, revision TEXT NOT NULL, cells_json TEXT NOT NULL, PRIMARY KEY(document_id, revision));
CREATE TABLE finance_jobs (job_key TEXT PRIMARY KEY, document_id TEXT NOT NULL, revision TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, result_json TEXT);
CREATE TABLE finance_attempts (job_key TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, PRIMARY KEY(job_key, attempt));
CREATE TABLE finance_edit_receipts (request_key TEXT PRIMARY KEY, request_json TEXT NOT NULL, receipt_json TEXT NOT NULL);
CREATE TABLE enterprise_transcript_revisions (
    domain_id TEXT NOT NULL,
    transcript_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    segments_json TEXT NOT NULL,
    PRIMARY KEY (domain_id, transcript_id, revision)
);
CREATE TRIGGER enterprise_transcript_revisions_no_update BEFORE UPDATE ON enterprise_transcript_revisions
BEGIN SELECT RAISE(ABORT, 'transcript revisions are immutable'); END;
CREATE TRIGGER enterprise_transcript_revisions_no_delete BEFORE DELETE ON enterprise_transcript_revisions
BEGIN SELECT RAISE(ABORT, 'transcript revisions are immutable'); END;
-- Minutes retry identity is scoped to the transcript's customer domain.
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
-- M02-C: caller owns the connection and transaction boundaries.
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
-- M01-D: persisted relation; a row is not a grant.
CREATE TABLE derived_materials (
    task TEXT NOT NULL,
    attempt TEXT NOT NULL,
    relation TEXT NOT NULL,
    PRIMARY KEY (task, attempt)
);
