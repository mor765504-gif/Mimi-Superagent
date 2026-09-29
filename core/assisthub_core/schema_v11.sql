-- P4 additive schema, numbered and wired by integration coordinator (v8 base).
CREATE TABLE resource_requests (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL,
 request_key TEXT NOT NULL, query_json TEXT NOT NULL, status TEXT NOT NULL,
 version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(owner, profile, request_key)
);
CREATE TABLE resource_snapshots (
 request_id TEXT NOT NULL REFERENCES resource_requests(id), version INTEGER NOT NULL,
 candidates_json TEXT NOT NULL, sources_json TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(request_id, version)
);
CREATE TABLE resource_acquisitions (
 id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES resource_requests(id),
 request_key TEXT NOT NULL, candidate_id TEXT NOT NULL, candidate_version INTEGER NOT NULL,
 candidate_json TEXT NOT NULL, status TEXT NOT NULL, artifact_id TEXT,
 UNIQUE(request_id, request_key)
);
CREATE TABLE resource_artifacts (
 id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES resource_requests(id),
 acquisition_id TEXT NOT NULL UNIQUE REFERENCES resource_acquisitions(id),
 blob_sha TEXT NOT NULL REFERENCES blobs(sha256), media_type TEXT NOT NULL,
 bytes INTEGER NOT NULL CHECK(bytes > 0), edition_id TEXT,
 source_json TEXT NOT NULL, verification_json TEXT NOT NULL, acquired_at TEXT NOT NULL
);
CREATE INDEX resource_artifacts_request ON resource_artifacts(request_id);
CREATE TABLE resource_deliveries (
 id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL REFERENCES resource_artifacts(id),
 request_key TEXT NOT NULL, target_chat TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('unknown','sent','failed')),
 message_id TEXT, evidence_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(artifact_id, request_key)
);
CREATE INDEX resource_deliveries_artifact ON resource_deliveries(artifact_id, target_chat);
