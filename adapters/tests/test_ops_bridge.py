"""Tests for adapters.ops_bridge: legacy ops probe rows -> contracts health
observations, and the `--once` CLI wiring against a fake Core socket (same
FakeCoreServer pattern as test_drain.py -- never a shared DB, never
assisthub_core's real store)."""
import json
import os
import socket
import tempfile
import threading
import unittest
from datetime import datetime, timezone

from adapters.ops_bridge import cli, mapping
from assisthub_core import contracts
from assisthub_core import core_protocol as p
from assisthub_core.core_protocol import CoreClient

from .test_drain import FakeCoreServer  # reuse the AF_UNIX fake server

NOW = "2026-09-22T08:00:00+00:00"


class MapRowTest(unittest.TestCase):
    def test_known_component_maps_source_and_passes_through_health(self):
        row = {"component_id": "whatsapp-collector", "health": "healthy",
               "reason_code": "connected", "summary": "ok",
               "observed_at": datetime(2026, 9, 22, 8, 0, 0, tzinfo=timezone.utc)}
        obs = mapping.map_row(row)
        self.assertEqual(obs["component_id"], "whatsapp-collector")
        self.assertEqual(obs["source"], "whatsapp")
        self.assertEqual(obs["health"], "healthy")
        self.assertEqual(obs["observed_at"], "2026-09-22T08:00:00+00:00")
        contracts.validate_health_observation(obs)

    def test_moodle_and_attendance_components(self):
        self.assertEqual(mapping.source_for_component("moodle-full-sync"), "moodle")
        self.assertEqual(mapping.source_for_component("attendance-watcher"), "attendance")
        self.assertEqual(mapping.source_for_component("attendance-extractor"), "attendance")

    def test_infra_component_has_no_source(self):
        row = {"component_id": "host", "health": "healthy", "reason_code": "ok",
               "summary": "disk fine", "observed_at": "2026-09-22T08:00:00+00:00"}
        obs = mapping.map_row(row)
        self.assertIsNone(obs["source"])
        contracts.validate_health_observation(obs)

    def test_naive_datetime_coerced_to_utc_iso(self):
        row = {"component_id": "host", "health": "healthy", "reason_code": "ok",
               "summary": "s", "observed_at": datetime(2026, 9, 22, 8, 0, 0)}
        obs = mapping.map_row(row)
        self.assertEqual(obs["observed_at"], "2026-09-22T08:00:00+00:00")

    def test_unknown_health_value_becomes_unknown(self):
        row = {"component_id": "host", "health": "reconnecting", "reason_code": "x",
               "summary": "s", "observed_at": NOW}
        obs = mapping.map_row(row)
        self.assertEqual(obs["health"], "unknown")

    def test_missing_observed_at_returns_none(self):
        row = {"component_id": "host", "health": "healthy", "reason_code": "ok",
               "summary": "s", "observed_at": None}
        self.assertIsNone(mapping.map_row(row))

    def test_no_observed_at_key_returns_none(self):
        row = {"component_id": "host", "health": "healthy", "reason_code": "ok", "summary": "s"}
        self.assertIsNone(mapping.map_row(row))

    def test_extra_columns_ignored(self):
        row = {"component_id": "host", "health": "healthy", "reason_code": "ok",
               "summary": "s", "observed_at": NOW, "open_incident_id": 7, "since": NOW}
        obs = mapping.map_row(row)
        contracts.validate_health_observation(obs)


class MapRowsTest(unittest.TestCase):
    def test_counts_mapped_and_skipped(self):
        rows = [
            {"component_id": "whatsapp-collector", "health": "healthy", "reason_code": "ok",
             "summary": "s", "observed_at": NOW},
            {"component_id": "host", "health": "healthy", "reason_code": "ok",
             "summary": "s", "observed_at": None},
        ]
        observations, skipped = mapping.map_rows(rows)
        self.assertEqual(len(observations), 1)
        self.assertEqual(skipped, 1)


class RunOnceTest(unittest.TestCase):
    def test_maps_and_reports(self):
        rows = [{"component_id": "moodle-full-sync", "health": "healthy", "reason_code": "ok",
                 "summary": "s", "observed_at": NOW}]
        reported = []

        def handler(req):
            if req["op"] == "ping":
                return p.make_response(req["id"], {"schema_version": 1})
            if req["op"] == "report_health":
                reported.append(req["args"]["observations"])
                return p.make_response(req["id"], {"updated": len(req["args"]["observations"])})
            raise AssertionError("unexpected op %r" % req["op"])

        srv = FakeCoreServer(handler)
        try:
            client = CoreClient(srv.path)
            result = cli.run_once(lambda: rows, client)
            self.assertEqual(result["rows"], 1)
            self.assertEqual(result["mapped"], 1)
            self.assertEqual(result["skipped_missing_observed_at"], 0)
            self.assertEqual(result["updated"], 1)
            self.assertEqual(len(reported), 1)
        finally:
            srv.close()


class CliOnceExitCodeTest(unittest.TestCase):
    def test_exits_2_when_core_unreachable(self):
        dead_dir = tempfile.mkdtemp(dir="/tmp")
        dead_socket = os.path.join(dead_dir, "core.sock")
        env = dict(os.environ)
        env["ASSISTHUB_CORE_SOCKET"] = dead_socket
        rows = [{"component_id": "host", "health": "healthy", "reason_code": "ok",
                 "summary": "s", "observed_at": NOW}]
        old_socket = os.environ.get("ASSISTHUB_CORE_SOCKET")
        os.environ["ASSISTHUB_CORE_SOCKET"] = dead_socket
        try:
            code = cli.main(["--once"], row_reader=lambda: rows)
        finally:
            if old_socket is None:
                os.environ.pop("ASSISTHUB_CORE_SOCKET", None)
            else:
                os.environ["ASSISTHUB_CORE_SOCKET"] = old_socket
        self.assertEqual(code, 2)

    def test_exits_1_without_core_socket_env(self):
        old_socket = os.environ.pop("ASSISTHUB_CORE_SOCKET", None)
        try:
            code = cli.main(["--once"], row_reader=lambda: [])
        finally:
            if old_socket is not None:
                os.environ["ASSISTHUB_CORE_SOCKET"] = old_socket
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
