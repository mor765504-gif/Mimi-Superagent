-- Pending only: I-D assigns and integrates the production migration.
CREATE TABLE finance_documents (document_id TEXT PRIMARY KEY, current_revision TEXT NOT NULL);
CREATE TABLE finance_revisions (document_id TEXT NOT NULL, revision TEXT NOT NULL, cells_json TEXT NOT NULL, PRIMARY KEY(document_id, revision));
CREATE TABLE finance_jobs (job_key TEXT PRIMARY KEY, document_id TEXT NOT NULL, revision TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, result_json TEXT);
CREATE TABLE finance_attempts (job_key TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, PRIMARY KEY(job_key, attempt));
CREATE TABLE finance_edit_receipts (request_key TEXT PRIMARY KEY, request_json TEXT NOT NULL, receipt_json TEXT NOT NULL);
