-- Attendance-code extraction sub-pipeline.
-- Idempotent: safe to re-run. Evidence tables are written by the Moodle
-- collector (capture) and the host extractor (vision/docx); attendance_codes
-- is the only fact table read by get_my_attendance_codes(week).

CREATE TABLE IF NOT EXISTS teaching_weeks (
  teaching_period text NOT NULL,
  week int NOT NULL CHECK (week BETWEEN 0 AND 20),
  starts_on date NOT NULL,
  ends_on date NOT NULL,
  source text NOT NULL,
  PRIMARY KEY (teaching_period, week)
);

-- One row per Moodle forum post that looks like an attendance announcement.
CREATE TABLE IF NOT EXISTS attendance_posts (
  id bigserial PRIMARY KEY,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  moodle_course_id text,
  discussion_id text NOT NULL,
  post_id text NOT NULL UNIQUE,
  post_url text NOT NULL,
  title text,
  author text,
  posted_at timestamptz,
  body_text text,
  body_html text,
  links jsonb NOT NULL DEFAULT '[]',
  tables jsonb NOT NULL DEFAULT '[]',
  attachments jsonb NOT NULL DEFAULT '[]',
  week_hint int,
  content_sha256 text NOT NULL,
  first_seen_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  captured_at timestamptz NOT NULL DEFAULT now()
);

-- Every resource that may hold codes: post text, inline image, linked
-- document, image embedded in a linked document. A lecturer edit produces a
-- new sha256 and therefore a new row; the old row becomes 'superseded'.
CREATE TABLE IF NOT EXISTS attendance_assets (
  id bigserial PRIMARY KEY,
  post_id bigint REFERENCES attendance_posts(id) ON DELETE CASCADE,
  parent_asset_id bigint REFERENCES attendance_assets(id) ON DELETE CASCADE,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  source_kind text NOT NULL CHECK (source_kind IN ('moodle_text','moodle_image','linked_document','docx_image')),
  source_url text NOT NULL,
  locator text NOT NULL DEFAULT '',
  week_hint int,
  week_hint_source text,
  heading_text text,
  doc_position int,
  mime text,
  bytes bytea,
  sha256 text NOT NULL DEFAULT '',
  byte_length int,
  fetch_status text NOT NULL CHECK (fetch_status IN ('fetched','unreadable')),
  fetch_error text,
  source_modified_at timestamptz,
  extraction_status text NOT NULL DEFAULT 'pending' CHECK (extraction_status IN
    ('pending','not_attendance','extracted','extraction_ambiguous','resource_unreadable','failed','superseded','container')),
  extraction_error text,
  attempts int NOT NULL DEFAULT 0,
  extracted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_url, locator, sha256)
);
CREATE INDEX IF NOT EXISTS attendance_assets_pending_idx
  ON attendance_assets (extraction_status) WHERE extraction_status IN ('pending','resource_unreadable');

-- Raw model calls (audit trail); never read at query time.
CREATE TABLE IF NOT EXISTS attendance_extraction_runs (
  id bigserial PRIMARY KEY,
  asset_id bigint NOT NULL REFERENCES attendance_assets(id) ON DELETE CASCADE,
  attempt int NOT NULL,
  model text,
  response_id text,
  outcome text NOT NULL,
  usage jsonb,
  raw_output jsonb,
  notes jsonb NOT NULL DEFAULT '[]',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS attendance_codes (
  id bigserial PRIMARY KEY,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  week int NOT NULL,
  activity_type text NOT NULL,
  tutorial_group text NOT NULL,
  tutorial_group_raw text,
  class_date date,
  class_time text,
  attendance_code text NOT NULL,
  confidence numeric(4,3) NOT NULL,
  status text NOT NULL CHECK (status IN ('verified','ambiguous')),
  source_kind text NOT NULL,
  source_post_url text,
  source_asset_url text,
  source_asset_id bigint REFERENCES attendance_assets(id) ON DELETE SET NULL,
  source_asset_sha256 text,
  source_modified_at timestamptz,
  extracted_at timestamptz NOT NULL DEFAULT now(),
  raw_extraction_json jsonb NOT NULL,
  validation_notes jsonb NOT NULL DEFAULT '[]',
  previous_code text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (teaching_period, course_code, week, activity_type, tutorial_group)
);

CREATE TABLE IF NOT EXISTS student_class_map (
  id bigserial PRIMARY KEY,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  activity_type text NOT NULL,
  tutorial_group text NOT NULL,
  valid_from date,
  valid_to date,
  source text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (teaching_period, course_code, activity_type, tutorial_group)
);

CREATE TABLE IF NOT EXISTS attendance_notifications (
  id bigserial PRIMARY KEY,
  dedupe_key text NOT NULL UNIQUE,
  kind text NOT NULL CHECK (kind IN ('code_verified','code_changed','action_required')),
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  week int,
  message text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  delivered_at timestamptz
);

-- Record of each linked-document check so "doc fetched, no Week N yet" is
-- distinguishable from "doc could not be fetched".
CREATE TABLE IF NOT EXISTS attendance_document_checks (
  id bigserial PRIMARY KEY,
  teaching_period text NOT NULL,
  course_code text NOT NULL,
  document_url text NOT NULL,
  status text NOT NULL CHECK (status IN ('fetched','unreadable')),
  sha256 text,
  weeks_found int[] NOT NULL DEFAULT '{}',
  error text,
  checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS attendance_document_checks_latest_idx
  ON attendance_document_checks (course_code, document_url, checked_at DESC);

-- Monash University Malaysia S2 2026. Week 1 = Mon 27 Jul 2026 (cross-checked
-- against MGW3681 Week 7 table dated Tue 8 Sep). Weeks 9+ assume no break
-- until confirmed; the validator treats 'assumed' dates as advisory only.
INSERT INTO teaching_weeks (teaching_period, week, starts_on, ends_on, source)
SELECT 'S2 2026', w, DATE '2026-07-27' + (w-1)*7, DATE '2026-07-27' + (w-1)*7 + 6,
       CASE WHEN w <= 8 THEN 'derived_from_announcements' ELSE 'assumed_contiguous' END
FROM generate_series(1, 12) AS w
ON CONFLICT (teaching_period, week) DO NOTHING;

-- Student's own classes (given by the student, 2026-09-14).
INSERT INTO student_class_map (teaching_period, course_code, activity_type, tutorial_group, valid_from, valid_to, source) VALUES
  ('S2 2026','MGW3681','Tutorial','3','2026-07-27','2026-11-30','student_declared_2026-09-14'),
  ('S2 2026','BTW3201','Tutorial','5','2026-07-27','2026-11-30','student_declared_2026-09-14'),
  ('S2 2026','MGM3782','Tutorial','3','2026-07-27','2026-11-30','student_declared_2026-09-14'),
  ('S2 2026','MKW1120','Tutorial','10','2026-07-27','2026-11-30','student_declared_2026-09-14')
ON CONFLICT DO NOTHING;

-- Runtime role (collector, extractor, API) — least privilege, no DDL.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'runcaihub_app') THEN
    GRANT SELECT ON teaching_weeks, student_class_map TO runcaihub_app;
    GRANT SELECT, INSERT, UPDATE ON attendance_posts, attendance_assets, attendance_extraction_runs,
      attendance_codes, attendance_notifications, attendance_document_checks TO runcaihub_app;
    GRANT USAGE, SELECT ON SEQUENCE attendance_posts_id_seq, attendance_assets_id_seq, attendance_extraction_runs_id_seq,
      attendance_codes_id_seq, attendance_notifications_id_seq, attendance_document_checks_id_seq TO runcaihub_app;
  END IF;
END $$;
