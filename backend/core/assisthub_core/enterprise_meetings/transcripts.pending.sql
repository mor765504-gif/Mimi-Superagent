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
