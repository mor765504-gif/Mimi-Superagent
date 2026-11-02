"""The upkeep tick: order, summary shape, and honest failure."""
import io
import json
import unittest
from contextlib import redirect_stdout

from adapters.secretary_tick import cli
from assisthub_core import contracts as c

NOW = "2026-09-23T01:00:00+00:00"


class FakeCore:
    def __init__(self, sync_status="ok", plan_status="ok", classes_status="ok", timetable_status="ok"):
        self.calls = []
        self.sync_status, self.plan_status = sync_status, plan_status
        self.classes_status, self.timetable_status = classes_status, timetable_status

    def tool(self, name, args=None):
        self.calls.append((name, args))
        if name == "sync_source_tasks":
            if self.sync_status == "unavailable":
                return c.make_tool_response(name, "unavailable", NOW, error="core_busy")
            return c.make_tool_response(name, "ok", NOW, data={"applied": True, "reason": None, "created": 2,
                                                               "rescheduled": 1, "completed": 1, "unchanged": 7})
        if name == "get_attendance":
            return c.make_tool_response(name, "ok", NOW, data={"week": 9, "courses": [
                {"course_code": "MGW3681", "my_class": {"activity_type": "Tutorial", "tutorial_group": "3"}},
                {"course_code": "MKW1120", "my_class": None}]})
        if name == "sync_timetable":
            if self.timetable_status == "unavailable":
                return c.make_tool_response(name, "unavailable", NOW, error="core_busy")
            return c.make_tool_response(name, "ok", NOW, data={"applied": True, "reason": None, "created": 4,
                                                               "unchanged": 2, "patterns": 4})
        if name == "sync_source_events":
            if self.classes_status == "unavailable":
                return c.make_tool_response(name, "unavailable", NOW, error="core_busy")
            return c.make_tool_response(name, "ok", NOW, data={"applied": True, "reason": None,
                                                               "created": 3, "unchanged": 11})
        if name == "reconcile_mail":
            return c.make_tool_response(name, "ok", NOW, data={"applied": True, "reason": None,
                                                               "completed": [{"task_id": "t1", "evidence": "x"}],
                                                               "received": [], "skipped": [], "maybe": []})
        if name == "sync_email_items":
            return c.make_tool_response(name, "ok", NOW, data={"applied": True, "reason": None, "created": 1,
                                                               "events_created": 2, "covered": 1})
        if self.plan_status == "unavailable":
            return c.make_tool_response(name, "unavailable", NOW, error="planner_error")
        return c.make_tool_response(name, "ok", NOW, data={
            "applied": True, "reason": None, "plan_run_id": "p1", "day_plans_made": 3, "superseded_blocks": 2, "superseded_day_plans": 4, "changed_locked_days": ["2026-09-24"],
            "unplaced": [{"task_id": "t1", "title": "复习", "missing_minutes": 90, "reason": "no_capacity_before_due"}],
            "horizon_end": NOW})


class TickTest(unittest.TestCase):
    def test_syncs_then_plans_and_summarises(self):
        core = FakeCore()
        summary = cli.run_tick(core)
        self.assertEqual([name for name, _ in core.calls],
                         ["sync_source_tasks", "sync_source_events", "get_attendance", "sync_timetable",
                          "sync_email_items", "reconcile_mail", "plan_schedule"])
        timetable_args = dict(core.calls)["sync_timetable"]
        self.assertEqual([c["course_code"] for c in timetable_args["my_classes"]], ["MGW3681"])
        self.assertEqual((summary["sync"]["created"], summary["classes"]["created"],
                          summary["timetable"]["created"]), (2, 3, 4))
        self.assertEqual(summary["plan"]["day_plans_made"], 3)
        self.assertEqual(summary["plan"]["changed_locked_days"], ["2026-09-24"])
        self.assertEqual(summary["mail"], {"created": 1, "events_created": 2, "covered": 1})
        self.assertEqual(summary["plan"]["unplaced"], [{"title": "复习", "missing_minutes": 90}])

    def test_a_failed_sync_does_not_plan(self):
        core = FakeCore(sync_status="unavailable")
        summary = cli.run_tick(core)
        self.assertEqual([name for name, _ in core.calls], ["sync_source_tasks"])
        self.assertEqual(summary["sync"], "unavailable")

    def test_a_failed_class_sync_does_not_plan(self):
        core = FakeCore(classes_status="unavailable")
        summary = cli.run_tick(core)
        self.assertEqual([name for name, _ in core.calls], ["sync_source_tasks", "sync_source_events"])
        self.assertEqual(summary["classes"], "unavailable")

    def test_exit_codes(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([], env={}, core=FakeCore()), 0)
        self.assertIn("day_plans_made", out.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main([], env={}, core=FakeCore(plan_status="unavailable")), 2)
        self.assertEqual(cli.main([], env={}), 2)  # no socket configured


class ReconcileOrderTest(unittest.TestCase):
    def test_reconcile_runs_before_planning_and_is_summarised(self):
        core = FakeCore()
        summary = cli.run_tick(core)
        names = [n for n, _ in core.calls]
        self.assertLess(names.index("reconcile_mail"), names.index("plan_schedule"))
        self.assertEqual(summary["reconcile"], {"completed": 1, "received": 0, "skipped": 0, "maybe": 0})
        self.assertIn("subscriptions", summary)  # best effort; a fake without the port reports, never raises


if __name__ == "__main__":
    unittest.main()
