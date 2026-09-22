import json
import unittest
from datetime import datetime, timezone

from assisthub_core import contracts as c
from assisthub_core.tools.attendance import CoreAttendance, LegacyAttendanceAPI, get_attendance

NOW = datetime(2026, 9, 22, 8, 0, 0, tzinfo=timezone.utc)

PAYLOAD_ONE_COURSE = {
    "teaching_period": "S2 2026", "week": 4, "current_week": 4, "week_dates": None,
    "generated_at": "2026-09-22T07:50:00+00:00", "model_calls": 0,
    "courses": [{"course_code": "FIT2004", "week": 4, "state": "code_verified", "attendance_code": "AB12",
                "my_class": {"activity_type": "tut", "tutorial_group": "01"}, "needs_group_mapping": False,
                "candidates": [], "reasons": []}],
}

PAYLOAD_NO_COURSES = {
    "teaching_period": "S2 2026", "week": 4, "current_week": 4, "week_dates": None,
    "generated_at": "2026-09-22T07:59:30+00:00", "model_calls": 0, "courses": [],
}

PAYLOAD_STALE = dict(PAYLOAD_ONE_COURSE, generated_at="2026-09-22T06:00:00+00:00")

PAYLOAD_WEEK_UNKNOWN = {"teaching_period": "S2 2026", "week": None, "error": "week_not_in_calendar", "courses": []}


class FakeHttp:
    """Records the request it was called with; returns a canned (status, body)."""

    def __init__(self, status=200, body=b"{}", raise_exc=None):
        self.status, self.body, self.raise_exc = status, body, raise_exc
        self.calls = []

    def __call__(self, url, headers, timeout_s):
        self.calls.append((url, headers, timeout_s))
        if self.raise_exc:
            raise self.raise_exc
        return self.status, self.body


class LegacyAttendanceAPITest(unittest.TestCase):
    def test_ok_response_is_parsed(self):
        http = FakeHttp(200, json.dumps(PAYLOAD_ONE_COURSE).encode())
        api = LegacyAttendanceAPI("http://127.0.0.1:8787", "tok123", http)
        status, payload, error = api.fetch(week=4)
        self.assertEqual(status, "ok")
        self.assertEqual(payload["week"], 4)
        self.assertIsNone(error)
        url, headers, _ = http.calls[0]
        self.assertIn("week=4", url)
        self.assertEqual(headers["Authorization"], "Bearer tok123")

    def test_network_error(self):
        http = FakeHttp(raise_exc=ConnectionError("connection refused"))
        api = LegacyAttendanceAPI("http://127.0.0.1:8787", "tok", http)
        status, payload, error = api.fetch()
        self.assertEqual(status, "network_error")
        self.assertIsNone(payload)
        self.assertTrue(error)

    def test_http_error_status(self):
        http = FakeHttp(503, b"")
        api = LegacyAttendanceAPI("http://127.0.0.1:8787", "tok", http)
        status, payload, error = api.fetch()
        self.assertEqual(status, "http_error")
        self.assertIsNone(payload)


class CoreAttendanceTest(unittest.TestCase):
    def test_stub_reports_not_migrated(self):
        status, payload, error = CoreAttendance().fetch()
        self.assertEqual(status, "not_migrated")
        self.assertIsNone(payload)


class FakeProvider:
    def __init__(self, status, payload=None, error=None):
        self.status, self.payload, self.error = status, payload, error
        self.calls = []

    def fetch(self, week=None):
        self.calls.append(week)
        return self.status, self.payload, self.error


class GetAttendanceTest(unittest.TestCase):
    def test_ok_with_courses(self):
        provider = FakeProvider("ok", PAYLOAD_ONE_COURSE)
        r = get_attendance(provider, now=NOW, week=4)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["data"]["courses"][0]["course_code"], "FIT2004")
        self.assertEqual(provider.calls, [4])

    def test_empty_when_no_courses_and_source_healthy(self):
        provider = FakeProvider("ok", PAYLOAD_NO_COURSES)
        r = get_attendance(provider, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "empty")
        self.assertEqual(r["coverage_gaps"], [])

    def test_unknown_when_stale(self):
        provider = FakeProvider("ok", PAYLOAD_STALE)
        r = get_attendance(provider, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unknown")
        self.assertTrue(r["coverage_gaps"])

    def test_unknown_when_week_not_in_calendar(self):
        provider = FakeProvider("ok", PAYLOAD_WEEK_UNKNOWN)
        r = get_attendance(provider, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unknown")

    def test_unavailable_on_network_error(self):
        provider = FakeProvider("network_error", None, "connection refused")
        r = get_attendance(provider, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unavailable")
        self.assertIsNone(r["data"])
        self.assertTrue(r["error"])

    def test_unavailable_on_http_error(self):
        provider = FakeProvider("http_error", None, "http_503")
        r = get_attendance(provider, now=NOW)
        self.assertEqual(r["status"], "unavailable")

    def test_unknown_when_core_not_migrated(self):
        r = get_attendance(CoreAttendance(), now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unknown")
        self.assertIn("core attendance not migrated", r["coverage_gaps"])


if __name__ == "__main__":
    unittest.main()
