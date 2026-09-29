-- Pending P5 migration: apply after v8; integration coordinator assigns version.
CREATE TABLE school_artifacts (
 owner TEXT NOT NULL, artifact_ref TEXT NOT NULL, revision TEXT NOT NULL,
 title TEXT NOT NULL, author TEXT NOT NULL, aliases_json TEXT NOT NULL,
 PRIMARY KEY(owner, artifact_ref)
);
CREATE TABLE school_units (
 owner TEXT NOT NULL, artifact_ref TEXT NOT NULL, revision TEXT NOT NULL,
 unit_ref TEXT NOT NULL, ordinal INTEGER NOT NULL, locator_json TEXT NOT NULL,
 blob_hash TEXT NOT NULL, PRIMARY KEY(owner, artifact_ref, revision, unit_ref)
);
CREATE TABLE school_authorizations (
 request_key TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL,
 event_id TEXT NOT NULL, artifact_ref TEXT NOT NULL, revision TEXT NOT NULL,
 goal TEXT NOT NULL, selection_json TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(owner, profile, event_id)
);
CREATE TABLE school_enrollments (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL,
 request_key TEXT NOT NULL UNIQUE REFERENCES school_authorizations(request_key),
 artifact_ref TEXT NOT NULL, revision TEXT NOT NULL, goal TEXT NOT NULL,
 selection_json TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('active','paused','revoked')),
 version INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE school_unit_jobs (
 enrollment_id TEXT NOT NULL REFERENCES school_enrollments(id), unit_ref TEXT NOT NULL,
 job_id INTEGER NOT NULL UNIQUE REFERENCES jobs(id), operation_id TEXT NOT NULL UNIQUE,
 PRIMARY KEY(enrollment_id, unit_ref)
);
CREATE TABLE school_records (
 enrollment_id TEXT NOT NULL REFERENCES school_enrollments(id), unit_ref TEXT NOT NULL,
 operation_id TEXT NOT NULL UNIQUE, attempt_id TEXT NOT NULL,
 note_json TEXT NOT NULL, search_text TEXT NOT NULL, read_at TEXT NOT NULL,
 PRIMARY KEY(enrollment_id, unit_ref)
);
CREATE TABLE school_attempts (
 attempt_id TEXT PRIMARY KEY, enrollment_id TEXT NOT NULL REFERENCES school_enrollments(id),
 unit_ref TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('ok','partial','unknown','failed')),
 evidence_json TEXT NOT NULL, usage_refs_json TEXT NOT NULL, errors_json TEXT NOT NULL,
 unknowns_json TEXT NOT NULL, payload_hash TEXT NOT NULL, recorded_at TEXT NOT NULL
);
CREATE INDEX school_scope ON school_enrollments(owner, profile, state);
