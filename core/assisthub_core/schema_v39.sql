-- PROPOSED v39; C0 must allocate/register atomically with a reviewed host port.
-- Provenance is not authorization. Existing/manual transcripts are not backfilled.
CREATE TABLE enterprise_asr_transcript_receipts (
    store_id TEXT NOT NULL CHECK(length(trim(store_id)) > 0),
    attempt_id TEXT NOT NULL CHECK(length(trim(attempt_id)) > 0),
    task_ref TEXT NOT NULL CHECK(length(trim(task_ref)) > 0),
    job_ref TEXT NOT NULL CHECK(job_ref = attempt_id),
    domain_id TEXT NOT NULL CHECK(length(trim(domain_id)) > 0),
    transcript_id TEXT NOT NULL CHECK(length(trim(transcript_id)) > 0),
    expected_revision INTEGER NOT NULL CHECK(typeof(expected_revision) = 'integer' AND expected_revision >= 0),
    revision INTEGER NOT NULL CHECK(typeof(revision) = 'integer' AND revision = expected_revision + 1),
    intent_sha256 TEXT NOT NULL CHECK(length(intent_sha256) = 64 AND intent_sha256 NOT GLOB '*[^0-9a-f]*'),
    original_material_json TEXT NOT NULL CHECK(length(original_material_json) > 0),
    original_sha256 TEXT NOT NULL CHECK(length(original_sha256) = 64 AND original_sha256 NOT GLOB '*[^0-9a-f]*'),
    completion_sha256 TEXT NOT NULL CHECK(length(completion_sha256) = 64 AND completion_sha256 NOT GLOB '*[^0-9a-f]*'),
    evidence_json TEXT NOT NULL CHECK(length(evidence_json) > 0),
    speaker_status TEXT NOT NULL CHECK(speaker_status = 'unknown'),
    PRIMARY KEY(store_id, attempt_id),
    UNIQUE(domain_id, transcript_id, revision),
    FOREIGN KEY(domain_id, transcript_id, revision)
      REFERENCES enterprise_transcript_revisions(domain_id, transcript_id, revision) ON UPDATE RESTRICT ON DELETE RESTRICT
);
CREATE TRIGGER enterprise_asr_receipts_no_replace BEFORE INSERT ON enterprise_asr_transcript_receipts
WHEN EXISTS (SELECT 1 FROM enterprise_asr_transcript_receipts
             WHERE (store_id = NEW.store_id AND attempt_id = NEW.attempt_id)
                OR (domain_id = NEW.domain_id AND transcript_id = NEW.transcript_id AND revision = NEW.revision))
BEGIN SELECT RAISE(ABORT, 'receipt immutable'); END;
CREATE TRIGGER enterprise_asr_receipts_no_update BEFORE UPDATE ON enterprise_asr_transcript_receipts
BEGIN SELECT RAISE(ABORT, 'receipt immutable'); END;
CREATE TRIGGER enterprise_asr_receipts_no_delete BEFORE DELETE ON enterprise_asr_transcript_receipts
BEGIN SELECT RAISE(ABORT, 'receipt immutable'); END;
