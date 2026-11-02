import copy
import json
import unittest
from datetime import date, datetime

from adapters.grounding import calendar_port


def synthetic_evidence():
    return {
        "source_ref": {"site_ref": "synthetic-site", "account_ref": "synthetic-account",
                       "course_id": 1001, "kind": "calendar", "object_id": 3001},
        "revision": "synthetic-evidence-r1", "sha256": "a" * 64,
        "mime": "application/json", "original_name": "synthetic-calendar.json",
        "blob_ref": "blob:synthetic-calendar", "fetched_at": "2026-09-01T00:00:00Z",
        "locators": [], "kind": "original", "cmid": None,
        "module_instance_id": None, "url": None, "parser_version": "synthetic/1",
    }


def synthetic_calendar():
    # Acceptance boundary examples only; not an actual university calendar.
    return calendar_port.FakeTeachingCalendar(
        period="synthetic-2026", timezone="Asia/Kuala_Lumpur", revision="fixture-r1",
        weeks=[{"week": 8, "start_date": "2026-09-14", "end_date": "2026-09-20"},
               {"week": 9, "start_date": "2026-09-28", "end_date": "2026-10-04"},
               {"week": 10, "start_date": "2026-10-05", "end_date": "2026-10-11"}],
        explicit_breaks=[{"start_date": "2026-09-21", "end_date": "2026-09-27",
                          "evidence_refs": [synthetic_evidence()]}],
        evidence_refs=[synthetic_evidence()])


class CalendarTests(unittest.TestCase):
    def test_fake_satisfies_read_only_port(self):
        self.assertIsInstance(synthetic_calendar(), calendar_port.TeachingCalendarPort)

    def test_moodle_boundary_table_and_break_endpoints(self):
        calendar = synthetic_calendar()
        expected = [("2026-09-20", 8, "teaching"), ("2026-09-21", None, "break"),
                    ("2026-09-27", None, "break"), ("2026-09-28", 9, "teaching"),
                    ("2026-10-03", 9, "teaching"), ("2026-10-04", 9, "teaching"),
                    ("2026-10-05", 10, "teaching")]
        for day, week, reason in expected:
            with self.subTest(day=day):
                self.assertEqual(calendar_port.week_for(day, calendar),
                                 {"week": week, "reason": reason, "calendar_revision": "fixture-r1"})

    def test_every_day_of_explicit_break(self):
        for day in range(21, 28):
            result = calendar_port.week_for(date(2026, 9, day), synthetic_calendar())
            self.assertIsNone(result["week"])
            self.assertEqual(result["reason"], "break")

    def test_missing_coverage_is_unknown_not_holiday(self):
        calendar = synthetic_calendar()
        for day in ("2026-09-13", "2026-10-12", "2027-01-01"):
            with self.subTest(day=day):
                result = calendar_port.week_for(day, calendar)
                self.assertEqual(result, {"week": None, "reason": "unknown",
                                          "calendar_revision": "fixture-r1"})

    def test_unlabelled_gap_is_unknown_not_break(self):
        payload = vars(synthetic_calendar()).copy()
        payload["explicit_breaks"] = []
        result = calendar_port.week_for("2026-09-23", payload)
        self.assertEqual(result["reason"], "unknown")

    def test_revision_changes_are_consumed_without_cached_old_week(self):
        payload = copy.deepcopy(vars(synthetic_calendar()))
        self.assertEqual(calendar_port.week_for("2026-10-03", payload)["week"], 9)
        payload["revision"] = "fixture-r2"
        payload["weeks"][1]["week"] = 42
        result = calendar_port.week_for("2026-10-03", payload)
        self.assertEqual(result, {"week": 42, "reason": "teaching", "calendar_revision": "fixture-r2"})

    def test_supplied_nonweekly_range_is_not_extrapolated(self):
        payload = vars(synthetic_calendar()).copy()
        payload["weeks"] = [{"week": 42, "start_date": "2026-10-01", "end_date": "2026-10-02"}]
        self.assertEqual(calendar_port.week_for("2026-10-02", payload)["week"], 42)
        self.assertEqual(calendar_port.week_for("2026-10-03", payload)["reason"], "unknown")

    def test_mapping_snapshot_is_not_mutated(self):
        payload = copy.deepcopy(vars(synthetic_calendar()))
        before = copy.deepcopy(payload)
        result = calendar_port.week_for(date(2026, 10, 5), payload)
        self.assertEqual(payload, before)
        json.dumps(result)
        self.assertEqual(result["calendar_revision"], payload["revision"])

    def test_empty_calendar_has_unknown_coverage(self):
        payload = vars(synthetic_calendar()).copy()
        payload.update(weeks=[], explicit_breaks=[])
        self.assertEqual(calendar_port.week_for("2026-10-05", payload)["reason"], "unknown")

    def test_missing_revision_or_required_fields_is_rejected(self):
        for field in ("period", "timezone", "revision", "weeks", "explicit_breaks", "evidence_refs"):
            payload = vars(synthetic_calendar()).copy()
            del payload[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                calendar_port.week_for("2026-10-05", payload)
        for revision in (None, "", " "):
            payload = vars(synthetic_calendar()).copy()
            payload["revision"] = revision
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                calendar_port.week_for("2026-10-05", payload)

    def test_invalid_or_overlapping_ranges_are_rejected(self):
        bad_weeks = [
            [{"week": 0, "start_date": "2026-10-01", "end_date": "2026-10-02"}],
            [{"week": True, "start_date": "2026-10-01", "end_date": "2026-10-02"}],
            [{"week": 8, "start_date": "2026-10-03", "end_date": "2026-10-02"}],
            [{"week": 8, "start_date": "2026-02-30", "end_date": "2026-10-02"}],
            [{"week": 8, "start_date": "2026-10-01", "end_date": "2026-10-03"},
             {"week": 9, "start_date": "2026-10-03", "end_date": "2026-10-04"}],
            [{"week": 8, "start_date": "2026-09-20", "end_date": "2026-09-21"}]]
        for weeks in bad_weeks:
            payload = vars(synthetic_calendar()).copy()
            payload["weeks"] = weeks
            with self.subTest(weeks=weeks), self.assertRaises(ValueError):
                calendar_port.week_for("2026-10-05", payload)

    def test_legacy_start_end_shape_is_rejected(self):
        for fields in (("weeks",), ("explicit_breaks",), ("weeks", "explicit_breaks")):
            payload = copy.deepcopy(vars(synthetic_calendar()))
            for field in fields:
                for entry in payload[field]:
                    entry["start"] = entry.pop("start_date")
                    entry["end"] = entry.pop("end_date")
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                calendar_port.week_for("2026-10-03", payload)

    def test_invalid_g0_calendar_is_rejected_before_lookup(self):
        # Query outside coverage: invalid snapshots must still be refused.
        payloads = []
        for evidence in ([], ["synthetic:invalid-evidence"]):
            payload = copy.deepcopy(vars(synthetic_calendar()))
            payload["explicit_breaks"][0]["evidence_refs"] = evidence
            payloads.append(payload)
        payload = copy.deepcopy(vars(synthetic_calendar()))
        payload["weeks"][1]["week"] = 8
        payloads.append(payload)
        payload = copy.deepcopy(vars(synthetic_calendar()))
        payload["evidence_refs"] = ["synthetic:invalid-evidence"]
        payloads.append(payload)
        payload = copy.deepcopy(vars(synthetic_calendar()))
        payload["timezone"] = "Synthetic/Invalid"
        payloads.append(payload)
        payload = copy.deepcopy(vars(synthetic_calendar()))
        payload["extra_field"] = "invalid"
        payloads.append(payload)
        payload = copy.deepcopy(vars(synthetic_calendar()))
        payload["weeks"][0]["start"] = payload["weeks"][0]["start_date"]
        payloads.append(payload)
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                calendar_port.week_for("2027-01-01", payload)

    def test_datetime_is_not_silently_converted_to_calendar_date(self):
        for value in (datetime(2026, 10, 5), "2026-10-05T00:00:00+08:00", "20261005"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                calendar_port.week_for(value, synthetic_calendar())

    def test_identical_week_and_break_range_is_rejected_as_conflict(self):
        payload = vars(synthetic_calendar()).copy()
        payload["explicit_breaks"] = [{"start_date": "2026-09-14", "end_date": "2026-09-20",
                                       "evidence_refs": [synthetic_evidence()]}]
        with self.assertRaisesRegex(ValueError, "overlapping"):
            calendar_port.week_for("2026-09-20", payload)


if __name__ == "__main__":
    unittest.main()
