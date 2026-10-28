-- Pending only: I-D assigns and integrates the production migration.
CREATE TABLE finance_documents (document_id TEXT PRIMARY KEY, current_revision TEXT NOT NULL);
CREATE TABLE finance_revisions (document_id TEXT NOT NULL, revision TEXT NOT NULL, cells_json TEXT NOT NULL, PRIMARY KEY(document_id, revision));
CREATE TABLE finance_jobs (job_key TEXT PRIMARY KEY, document_id TEXT NOT NULL, revision TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, result_json TEXT);
CREATE TABLE finance_attempts (job_key TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, PRIMARY KEY(job_key, attempt));
-- Pending migration: I-D assigns migration number and registers it with Core.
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
