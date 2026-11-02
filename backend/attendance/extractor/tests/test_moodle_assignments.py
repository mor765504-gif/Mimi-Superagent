import unittest
from datetime import datetime, timezone

from attendance.moodle_assignments import SQL, course_code, read_moodle_assignments


class FakeConn:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    def execute(self, sql):
        self.sql.append(sql)
        return self

    def fetchall(self):
        return self.rows


ROW = {"external_assignment_id": "5713895", "external_course_id": "44468",
       "course_name": "MGW3681 International Management - MUM S2 2026",
       "title": "Assignment 3: Case Study Analysis (50%)",
       "due_at": datetime(2026, 10, 23, 12, 55, tzinfo=timezone.utc),
       "due_text": "Friday, 23 October 2026, 11:55 PM",
       "submission_status": "No submissions have been made yet", "instructions": None,
       "url": "https://learning.monash.edu/mod/assign/view.php?id=5713895",
       "updated_at": datetime(2026, 9, 23, 13, 30, tzinfo=timezone.utc)}


class MoodleAssignmentsTest(unittest.TestCase):
    def test_course_code_from_name(self):
        self.assertEqual(course_code("MGM3782 Operations And Supply Chain Management - MUM S2 2026"), "MGM3782")
        self.assertIsNone(course_code("MUM Academic Success"))

    def test_rows_carry_course_and_status(self):
        conn = FakeConn([ROW])
        out = read_moodle_assignments(conn)
        item = out["assignments"][0]
        self.assertEqual(item["course_code"], "MGW3681")
        self.assertEqual(item["course_name"], ROW["course_name"])
        self.assertEqual(item["due_at"], "2026-10-23T12:55:00+00:00")
        self.assertEqual(item["submission_status"], "No submissions have been made yet")
        self.assertIsNone(item["description"])
        self.assertEqual(out["updated_at"], "2026-09-23T13:30:00+00:00")

    def test_query_is_a_single_select(self):
        self.assertTrue(SQL.strip().upper().startswith("SELECT"))
        for word in ("INSERT", "UPDATE", "DELETE"):
            self.assertNotRegex(SQL.upper(), r"\b%s\b" % word)


if __name__ == "__main__":
    unittest.main()
