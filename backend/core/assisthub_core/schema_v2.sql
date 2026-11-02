-- AssistHub Lean Core schema v2 delta (controller-owned). Applied after v1.
-- component_health supersedes v1 source_health (kept, unused): a source has
-- several components (collector, spool, extractor) with independent health.
CREATE TABLE component_health (
  component_id TEXT PRIMARY KEY,
  source       TEXT,
  health       TEXT NOT NULL CHECK (health IN ('healthy','degraded','failed','unknown','not_applicable')),
  reason_code  TEXT,
  summary      TEXT,
  observed_at  TEXT NOT NULL,   -- UTC fixed-width; a report older than the stored one is ignored
  reported_at  TEXT NOT NULL
);
