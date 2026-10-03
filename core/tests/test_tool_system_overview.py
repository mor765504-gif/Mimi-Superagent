import unittest
from datetime import datetime, timezone

from assisthub_core import contracts as c
from assisthub_core.tools.system_overview import get_system_overview

NOW = datetime(2026, 9, 22, 8, 0, 0, tzinfo=timezone.utc)


def row(component_id, health, observed_at=NOW, reason_code="ok"):
    return {"component_id": component_id, "health": health, "reason_code": reason_code,
            "summary": "fine", "observed_at": observed_at}


ALL_HEALTHY = [row("whatsapp-collector", "healthy"), row("moodle-full-sync", "healthy"),
              row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]

# WIRE-I0b: the all-available fixture includes the five reviewed gateway candidates.
ALL_TOOLS = tuple(sorted({"approve_action", "cancel_action", "cancel_event", "complete_task", "confirm_event", "execute_approved_action",
             "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_inbox", "get_schedule", "get_source_health",
             "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event", "record_task",
             "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events", "sync_source_tasks", "sync_timetable", "update_task", "update_waiting", "get_context", "upsert_context", "close_context", "get_email_thread", "get_moodle_assignments", "get_subscriptions", "record_subscription", "record_subscription_observation", "manage_subscription_reminder",
             "search_moodle", "read_moodle", "get_moodle_assignment_bundle", "get_moodle_changes", "export_moodle_materials"}))


class GetSystemOverviewTest(unittest.TestCase):
    def test_all_green_parent_is_green_and_ok(self):
        r = get_system_overview(lambda: ALL_HEALTHY, ALL_TOOLS, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["data"]["parent_color"], "green")
        for name in ("whatsapp", "moodle", "attendance"):
            self.assertIn("last_verified", r["data"]["sources"][name])
            self.assertIsNotNone(r["data"]["sources"][name]["last_verified"])

    def test_core_source_red_makes_parent_red(self):
        rows = [row("whatsapp-collector", "healthy"), row("moodle-full-sync", "failed"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = get_system_overview(lambda: rows, ALL_TOOLS, now=NOW)
        self.assertEqual(r["data"]["parent_color"], "red")

    def test_important_source_red_caps_parent_at_yellow(self):
        rows = [row("whatsapp-collector", "failed"), row("moodle-full-sync", "healthy"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = get_system_overview(lambda: rows, ALL_TOOLS, now=NOW)
        self.assertEqual(r["data"]["parent_color"], "yellow")

    def test_missing_p0_tool_forces_unknown_status(self):
        r = get_system_overview(lambda: ALL_HEALTHY, ("get_attendance", "get_source_health"), now=NOW)
        self.assertEqual(r["status"], "unknown")
        self.assertIn("get_system_overview", " ".join(r["coverage_gaps"]))

    def test_pending_counts_are_summed(self):
        r = get_system_overview(lambda: ALL_HEALTHY, ALL_TOOLS, pending_counts={"attendance": 2, "moodle": 1}, now=NOW)
        self.assertEqual(r["pending_count"], 3)

    def test_data_updated_at_is_separate_from_check_time(self):
        data_times = {"moodle": "2026-09-21T10:00:00+00:00"}
        r = get_system_overview(lambda: ALL_HEALTHY, ALL_TOOLS, now=NOW, data_times=data_times)
        moodle = r["data"]["sources"]["moodle"]
        self.assertEqual(moodle["data_updated_at"], "2026-09-21T10:00:00+00:00")
        self.assertNotEqual(moodle["data_updated_at"], moodle["last_verified"])
        # a source with no stored events has no data time: null, never the check time
        self.assertIsNone(r["data"]["sources"]["attendance"]["data_updated_at"])

    def test_reader_failure_is_unavailable(self):
        def boom():
            raise RuntimeError("db down")
        r = get_system_overview(boom, ALL_TOOLS, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unavailable")
        self.assertIsNone(r["data"])


if __name__ == "__main__":
    unittest.main()
