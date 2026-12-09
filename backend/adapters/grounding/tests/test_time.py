import json
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from adapters.capability_contracts import CapabilityResult
from adapters.grounding import time_tools


class TimeTests(unittest.TestCase):
    def test_october_fifth_is_monday(self):
        result = time_tools.weekday("2026-10-05")
        self.assertIsInstance(result, CapabilityResult)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["iso"], "2026-10-05")
        self.assertEqual(result.data["weekday"], 1)
        self.assertEqual(result.data["weekday_name"], "Monday")
        self.assertIsNone(result.data["utc_offset"])
        self.assertIsNone(result.data["is_dst"])
        self.assertFalse(result.data["crosses_day"])

    def test_now_uses_injected_aware_clock(self):
        clock = Mock(return_value=datetime(2026, 10, 4, 23, 30, tzinfo=timezone.utc))
        result = time_tools.now("Asia/Kuala_Lumpur", clock=clock)
        clock.assert_called_once_with()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["iso"], "2026-10-05T07:30:00+08:00")
        self.assertEqual(result.data["utc_offset"], "+08:00")
        self.assertFalse(result.data["is_dst"])

    def test_now_refuses_naive_clock(self):
        with self.assertRaises(ValueError):
            time_tools.now("Europe/London", clock=lambda: datetime(2026, 10, 5))

    def test_now_tracks_dst_and_fold_from_actual_instant(self):
        result = time_tools.now("Europe/London", clock=lambda: datetime(
            2026, 10, 25, 1, 30, tzinfo=timezone.utc))
        self.assertEqual(result.data["iso"], "2026-10-25T01:30:00+00:00")
        self.assertEqual(result.data["fold"], 1)
        self.assertFalse(result.data["is_dst"])

    def test_explicit_timezone_required_without_clock_read(self):
        for tz in (None, "", " ", "Moon/Unknown", "../UTC", "+08:00"):
            with self.subTest(tz=tz):
                clock = Mock()
                result = time_tools.now(tz, clock=clock)
                self.assertEqual(result.status, "unknown")
                self.assertIn("timezone_unspecified", result.gaps)
                self.assertEqual(result.data["reason"], "needs_clarification")
                clock.assert_not_called()

    def test_conversion_rejects_unknown_source_and_target_timezone(self):
        for source, target in (("", "Europe/London"), ("Europe/London", "Nowhere/Unknown")):
            with self.subTest(source=source, target=target):
                result = time_tools.convert("2026-10-05T10:00", source, target)
                self.assertEqual(result.status, "unknown")
                self.assertIn("timezone_unspecified", result.gaps)

    def test_london_to_kuala_lumpur_crosses_forward(self):
        result = time_tools.convert("2026-10-04T23:30", "Europe/London", "Asia/Kuala_Lumpur")
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["source"]["iso"], "2026-10-04T23:30:00+01:00")
        self.assertTrue(result.data["source"]["is_dst"])
        self.assertEqual(result.data["target"]["iso"], "2026-10-05T06:30:00+08:00")
        self.assertEqual(result.data["target"]["utc_offset"], "+08:00")
        self.assertFalse(result.data["target"]["is_dst"])
        self.assertEqual(result.data["day_delta"], 1)
        self.assertTrue(result.data["crosses_day"])

    def test_kuala_lumpur_to_london_crosses_backward(self):
        result = time_tools.convert("2026-10-05T00:30", "Asia/Kuala_Lumpur", "Europe/London")
        self.assertEqual(result.data["target"]["iso"], "2026-10-04T17:30:00+01:00")
        self.assertEqual(result.data["day_delta"], -1)
        self.assertTrue(result.data["crosses_day"])

    def test_same_day_is_explicit(self):
        result = time_tools.convert("2026-10-05T10:00", "Europe/London", "Asia/Kuala_Lumpur")
        self.assertEqual(result.data["day_delta"], 0)
        self.assertFalse(result.data["crosses_day"])

    def test_london_fold_returns_two_candidates(self):
        result = time_tools.convert("2026-10-25T01:30", "Europe/London", "Asia/Kuala_Lumpur")
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.data["reason"], "ambiguous")
        self.assertIn("ambiguous_local_time", result.gaps)
        candidates = result.data["candidates"]
        self.assertEqual(len(candidates), 2)
        self.assertEqual([c["source"]["utc_offset"] for c in candidates], ["+01:00", "+00:00"])
        self.assertEqual([c["source"]["fold"] for c in candidates], [0, 1])
        self.assertEqual([c["source"]["is_dst"] for c in candidates], [True, False])
        self.assertEqual([c["target"]["iso"] for c in candidates],
                         ["2026-10-25T08:30:00+08:00", "2026-10-25T09:30:00+08:00"])

    def test_london_gap_is_nonexistent_without_shift(self):
        result = time_tools.convert("2026-03-29T01:30", "Europe/London", "Asia/Kuala_Lumpur")
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.data["reason"], "nonexistent")
        self.assertEqual(result.data["input"], "2026-03-29T01:30")
        self.assertIn("nonexistent_local_time", result.gaps)
        self.assertEqual(result.data["candidates"], ())
        self.assertNotIn("target", result.data)

    def test_target_fold_is_known_from_instant(self):
        result = time_tools.convert("2026-10-25T09:30", "Asia/Kuala_Lumpur", "Europe/London")
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["target"]["fold"], 1)
        self.assertEqual(result.data["target"]["utc_offset"], "+00:00")

    def test_offset_can_select_fold_but_must_match_source_zone(self):
        for offset, fold in (("+01:00", 0), ("+00:00", 1)):
            with self.subTest(offset=offset):
                result = time_tools.convert("2026-10-25T01:30" + offset,
                                            "Europe/London", "Asia/Kuala_Lumpur")
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.data["source"]["fold"], fold)
        with self.assertRaises(ValueError):
            time_tools.convert("2026-10-25T01:30+02:00", "Europe/London", "Asia/Kuala_Lumpur")

    def test_explicit_offset_does_not_make_gap_valid(self):
        result = time_tools.convert("2026-03-29T01:30+00:00", "Europe/London", "Asia/Kuala_Lumpur")
        self.assertEqual(result.data["reason"], "nonexistent")

    def test_utc_z_and_fractional_seconds(self):
        result = time_tools.convert("2026-10-04T23:30:00.123456Z", "UTC", "Asia/Kuala_Lumpur")
        self.assertEqual(result.data["target"]["iso"], "2026-10-05T07:30:00.123456+08:00")
        self.assertEqual(result.data["day_delta"], 1)

    def test_date_only_preserves_date_in_both_directions(self):
        for source, target in (("Asia/Kuala_Lumpur", "Europe/London"),
                               ("Europe/London", "Asia/Kuala_Lumpur")):
            with self.subTest(source=source):
                result = time_tools.convert("2026-10-05", source, target)
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.data["kind"], "date")
                self.assertEqual(result.data["source"]["iso"], "2026-10-05")
                self.assertEqual(result.data["target"]["iso"], "2026-10-05")
                self.assertIsNone(result.data["source"]["utc_offset"])
                self.assertIsNone(result.data["target"]["is_dst"])
                self.assertEqual(result.data["day_delta"], 0)
                self.assertFalse(result.data["crosses_day"])

    def test_date_only_on_dst_gap_date_stays_date(self):
        result = time_tools.convert("2026-03-29", "Europe/London", "Asia/Kuala_Lumpur")
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["target"]["iso"], "2026-03-29")

    def test_invalid_dates_and_non_iso_input_are_rejected(self):
        for value in ("2026-02-30", "20261005", "2026-W41-1", "next Monday", "2026-10-05T00:00", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                time_tools.weekday(value)
        for value in ("2026-02-30", "2026-10-05T25:00", "20261005", "tomorrow", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                time_tools.convert(value, "UTC", "Europe/London")

    def test_tool_schemas_are_json_and_only_expose_public_arguments(self):
        schemas = time_tools.TOOL_SCHEMAS
        json.dumps(schemas)
        self.assertEqual({s["name"] for s in schemas}, {"now", "weekday", "convert"})
        expected = {"now": {"tz"}, "weekday": {"date_str"},
                    "convert": {"datetime_str", "from_tz", "to_tz"}}
        for schema in schemas:
            self.assertEqual(set(schema), {"name", "description", "inputSchema"})
            self.assertTrue(schema["description"])
            body = schema["inputSchema"]
            self.assertEqual(body["type"], "object")
            self.assertFalse(body["additionalProperties"])
            self.assertEqual(set(body["properties"]), expected[schema["name"]])
            self.assertEqual(set(body["required"]), expected[schema["name"]])

    def test_results_round_trip_through_f0_contract(self):
        results = [time_tools.weekday("2026-10-05"), time_tools.now(""),
                   time_tools.convert("2026-10-05", "UTC", "Europe/London"),
                   time_tools.convert("2026-10-25T01:30", "Europe/London", "UTC"),
                   time_tools.convert("2026-03-29T01:30", "Europe/London", "UTC")]
        for result in results:
            payload = json.loads(json.dumps(result.to_dict()))
            self.assertEqual(CapabilityResult.from_dict(payload), result)


if __name__ == "__main__":
    unittest.main()
