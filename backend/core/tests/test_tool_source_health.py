import unittest
from datetime import datetime, timedelta, timezone

from assisthub_core import contracts as c
from assisthub_core.tools.source_health import build_source_health

NOW = datetime(2026, 9, 22, 8, 0, 0, tzinfo=timezone.utc)


def row(component_id, health, observed_at=NOW, reason_code="ok", summary="fine"):
    return {"component_id": component_id, "health": health, "reason_code": reason_code,
            "summary": summary, "observed_at": observed_at}


class BuildSourceHealthTest(unittest.TestCase):
    def test_all_healthy_is_ok_and_green(self):
        rows = [row("whatsapp-collector", "healthy"), row("moodle-full-sync", "healthy"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "green")
        self.assertEqual(r["data"]["sources"]["attendance"]["color"], "green")
        self.assertIsNotNone(r["data"]["sources"]["whatsapp"]["last_verified"])

    def test_degraded_maps_to_yellow_and_unknown_status(self):
        rows = [row("whatsapp-collector", "degraded"), row("moodle-full-sync", "healthy"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["status"], "unknown")
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "yellow")
        self.assertTrue(r["coverage_gaps"])

    def test_failed_maps_to_red_but_status_stays_ok(self):
        """A confirmed failure is known, not uncertain -- unlike a stale/missing probe."""
        rows = [row("whatsapp-collector", "failed"), row("moodle-full-sync", "healthy"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "red")
        self.assertEqual(r["status"], "ok")

    def test_ops_unknown_health_maps_to_yellow_never_green(self):
        rows = [row("whatsapp-collector", "unknown"), row("moodle-full-sync", "healthy"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "yellow")

    def test_stale_observation_downgrades_green_to_yellow(self):
        old = NOW - timedelta(seconds=600)
        rows = [row("whatsapp-collector", "healthy", observed_at=old), row("moodle-full-sync", "healthy"),
                row("attendance-watcher", "healthy"), row("attendance-extractor", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "yellow")
        self.assertNotEqual(r["data"]["sources"]["whatsapp"]["color"], "green")

    def test_missing_component_is_grey_coverage_gap(self):
        rows = [row("moodle-full-sync", "healthy"), row("attendance-watcher", "healthy"),
                row("attendance-extractor", "healthy")]  # whatsapp-collector never observed
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "grey")
        self.assertEqual(r["status"], "unknown")

    def test_not_applicable_maps_to_grey(self):
        rows = [row("whatsapp-collector", "not_applicable", reason_code="desired_maintenance"),
                row("moodle-full-sync", "healthy"), row("attendance-watcher", "healthy"),
                row("attendance-extractor", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["data"]["sources"]["whatsapp"]["color"], "grey")

    def test_two_components_worst_wins_for_shared_source(self):
        rows = [row("attendance-watcher", "healthy"), row("attendance-extractor", "failed"),
                row("whatsapp-collector", "healthy"), row("moodle-full-sync", "healthy")]
        r = build_source_health(lambda: rows, now=NOW)
        self.assertEqual(r["data"]["sources"]["attendance"]["color"], "red")

    def test_reader_exception_is_unavailable(self):
        def boom():
            raise RuntimeError("db down")
        r = build_source_health(boom, now=NOW)
        c.validate_tool_response(r)
        self.assertEqual(r["status"], "unavailable")
        self.assertIsNone(r["data"])
        self.assertTrue(r["error"])


if __name__ == "__main__":
    unittest.main()
