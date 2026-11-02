-- The student's own attendance codes. attendance_codes holds EVERY tutorial
-- group a unit publishes (e.g. 23 MKW1120 groups per week); readers that only
-- want "my code" must go through student_class_map. This view does that join
-- so a direct Neon query cannot return another group's code by mistake.
-- Idempotent and additive.

CREATE OR REPLACE VIEW my_attendance_codes AS
SELECT c.teaching_period, c.week, c.course_code, c.activity_type, c.tutorial_group,
       c.attendance_code, c.class_date, c.class_time, c.confidence, c.source_kind,
       c.source_post_url, c.extracted_at, c.previous_code
FROM attendance_codes c
JOIN student_class_map m
  ON m.teaching_period = c.teaching_period AND m.course_code = c.course_code
 AND m.activity_type = c.activity_type AND m.tutorial_group = c.tutorial_group
 AND (c.class_date IS NULL OR m.valid_from IS NULL OR c.class_date >= m.valid_from)
 AND (c.class_date IS NULL OR m.valid_to IS NULL OR c.class_date <= m.valid_to)
WHERE c.status = 'verified';

COMMENT ON VIEW my_attendance_codes IS
  'The student''s own verified attendance code per course/week (joined through student_class_map). Use this, or GET /v1/attendance, to answer "my attendance code / 签到码" questions. Not Gmail.';
COMMENT ON TABLE attendance_codes IS
  'All tutorial groups'' codes as published by each unit, NOT only the student''s. For the student''s own code query the view my_attendance_codes or GET /v1/attendance.';
COMMENT ON TABLE student_class_map IS
  'Which tutorial group the student attends per course (MGW3681 T3, BTW3201 T5, MGM3782 T3, MKW1120 T10 in S2 2026).';

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'runcaihub_app') THEN
    GRANT SELECT ON my_attendance_codes TO runcaihub_app;
  END IF;
END $$;
