-- Proposed v41: durable first-import receipt, not an authorization grant.
CREATE TABLE finance_initial_import_receipts (
 customer TEXT NOT NULL CHECK(length(trim(customer)) > 0),
 principal TEXT NOT NULL CHECK(length(trim(principal)) > 0),
 profile TEXT NOT NULL CHECK(length(trim(profile)) > 0),
 request_key TEXT NOT NULL CHECK(length(trim(request_key)) > 0),
 intent_json TEXT NOT NULL CHECK(json_valid(intent_json) AND json_type(intent_json) = 'object'),
 document_id TEXT NOT NULL, revision TEXT NOT NULL,
 job_key TEXT NOT NULL UNIQUE, attempt INTEGER NOT NULL CHECK(typeof(attempt)='integer' AND attempt = 1),
 evidence_digest TEXT NOT NULL CHECK(length(evidence_digest)=64 AND evidence_digest NOT GLOB '*[^0-9a-f]*'),
 PRIMARY KEY(customer, principal, profile, request_key),
 FOREIGN KEY(document_id) REFERENCES finance_documents(document_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
 FOREIGN KEY(document_id,revision) REFERENCES finance_revisions(document_id,revision) ON UPDATE RESTRICT ON DELETE RESTRICT,
 FOREIGN KEY(job_key,attempt) REFERENCES finance_attempts(job_key,attempt) ON UPDATE RESTRICT ON DELETE RESTRICT,
 FOREIGN KEY(job_key) REFERENCES finance_jobs(job_key) ON UPDATE RESTRICT ON DELETE RESTRICT
);
CREATE TRIGGER finance_initial_import_no_update BEFORE UPDATE ON finance_initial_import_receipts
BEGIN SELECT RAISE(ABORT,'initial import receipt immutable'); END;
CREATE TRIGGER finance_initial_import_no_delete BEFORE DELETE ON finance_initial_import_receipts
BEGIN SELECT RAISE(ABORT,'initial import receipt immutable'); END;
CREATE TRIGGER finance_initial_import_no_replace BEFORE INSERT ON finance_initial_import_receipts
WHEN EXISTS (SELECT 1 FROM finance_initial_import_receipts WHERE job_key=NEW.job_key OR
 (customer=NEW.customer AND principal=NEW.principal AND profile=NEW.profile AND request_key=NEW.request_key))
BEGIN SELECT RAISE(ABORT,'initial import receipt immutable'); END;
