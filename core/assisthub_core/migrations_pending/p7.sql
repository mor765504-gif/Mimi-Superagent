CREATE TABLE p7_requests (
 owner TEXT NOT NULL, request_key TEXT NOT NULL, binding TEXT NOT NULL,
 result_json TEXT, PRIMARY KEY(owner, request_key)
);
CREATE TABLE p7_candidates (
 owner TEXT NOT NULL, comparison_id TEXT NOT NULL REFERENCES travel_comparisons(id),
 source_ref TEXT NOT NULL, content_version TEXT NOT NULL, candidate_json TEXT NOT NULL,
 PRIMARY KEY(owner, comparison_id, source_ref, content_version)
);
CREATE INDEX p7_candidate_comparison ON p7_candidates(owner, comparison_id);
