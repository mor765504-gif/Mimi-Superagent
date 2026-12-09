-- Current answers require current extracted evidence. Historical facts and runs are retained.
CREATE OR REPLACE VIEW my_attendance_codes AS
SELECT c.teaching_period, c.week, c.course_code, c.activity_type, c.tutorial_group,
       c.attendance_code, c.class_date, c.class_time, c.confidence, c.source_kind,
       c.source_post_url, c.extracted_at, c.previous_code
FROM attendance_codes c
JOIN attendance_assets a ON a.id=c.source_asset_id
LEFT JOIN attendance_assets p ON p.id=a.parent_asset_id
JOIN student_class_map m
  ON m.teaching_period = c.teaching_period AND m.course_code = c.course_code
 AND m.activity_type = c.activity_type AND m.tutorial_group = c.tutorial_group
 AND (c.class_date IS NULL OR m.valid_from IS NULL OR c.class_date >= m.valid_from)
 AND (c.class_date IS NULL OR m.valid_to IS NULL OR c.class_date <= m.valid_to)
WHERE c.status = 'verified' AND a.fetch_status='fetched'
  AND a.extraction_status='extracted' AND a.sha256=c.source_asset_sha256
  AND (a.parent_asset_id IS NULL OR p.extraction_status='container');

