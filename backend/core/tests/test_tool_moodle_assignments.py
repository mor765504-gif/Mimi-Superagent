import json
import unittest
from datetime import datetime, timezone

from assisthub_core import contracts as c
from assisthub_core.tools.moodle_assignments import get_moodle_assignments, submitted

NOW = datetime(2026, 9, 23, 13, 0, tzinfo=timezone.utc)
BODY = {"updated_at": "2026-09-23T13:30:00+00:00", "assignments": [
    {"assignment_id": "5713895", "course_external_id": "44468", "course_code": "MGW3681",
     "course_name": "MGW3681 International Management - MUM S2 2026", "title": "Assignment 3",
     "due_at": "2026-10-23T12:55:00+00:00", "submission_status": "No submissions have been made yet",
     "description": None, "url": "u"},
    {"assignment_id": "5715109", "course_external_id": "44477", "course_code": "MKW1120",
     "course_name": "MKW1120 Marketing Fundamentals - MUM S2 2026", "title": "Assessment 3",
     "due_at": "2026-10-23T12:55:00+00:00", "submission_status": "Submitted for grading",
     "description": "Write a plan", "url": "u"}]}


def http_get(status=200, body=BODY):
    calls = []

    def get(url, headers, timeout_s):
        calls.append((url, headers))
        return status, json.dumps(body).encode()
    get.calls = calls
    return get


class MoodleAssignmentsTest(unittest.TestCase):
    def test_filters_by_id_and_reports_submission(self):
        get = http_get()
        r = get_moodle_assignments({"assignment_ids": ["5715109", "999"]}, "http://api/", "tok", get, NOW)
        c.validate_tool_response(r)
        self.assertEqual([a["assignment_id"] for a in r["data"]["assignments"]], ["5715109"])
        self.assertEqual(r["data"]["assignments"][0]["submitted"], "yes")
        self.assertIn("not found: 999", r["coverage_gaps"])
        self.assertEqual(get.calls[0][0], "http://api/v1/moodle/assignments")
        self.assertEqual(get.calls[0][1]["Authorization"], "Bearer tok")

    def test_course_filter_and_missing_description_gap(self):
        r = get_moodle_assignments({"course": "mgw3681"}, "http://api", "t", http_get(), NOW)
        self.assertEqual(r["data"]["assignments"][0]["submitted"], "no")
        self.assertTrue(any("description" in g for g in r["coverage_gaps"]))

    def test_unavailable_on_http_error_or_no_config(self):
        self.assertEqual(get_moodle_assignments({}, "http://api", "t", http_get(503), NOW)["status"], "unavailable")
        self.assertEqual(get_moodle_assignments({}, None, "t", http_get(), NOW)["status"], "unavailable")

    def test_submitted_texts(self):
        self.assertEqual(submitted("Nothing has been submitted for this assignment"), "no")
        self.assertEqual(submitted("Draft (not submitted)"), "draft")
        self.assertEqual(submitted("Something else"), "unknown")


if __name__ == "__main__":
    unittest.main()
