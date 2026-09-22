import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core.tools import mcp_server as srv

CORE_DIR = Path(__file__).resolve().parents[1]
NOW = "2026-09-22T08:00:00+00:00"


class FakeDispatcher:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        response = self.responses[name]
        if isinstance(response, Exception):
            raise response
        return response


class HandleMessageTest(unittest.TestCase):
    def test_initialize(self):
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, FakeDispatcher({}))
        self.assertEqual(resp["result"]["serverInfo"]["name"], "assisthub-core")
        self.assertIn("tools", resp["result"]["capabilities"])

    def test_notification_gets_no_response(self):
        resp = srv.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, FakeDispatcher({}))
        self.assertIsNone(resp)

    def test_tools_list_exposes_exactly_three_tools(self):
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, FakeDispatcher({}))
        names = {t["name"] for t in resp["result"]["tools"]}
        self.assertEqual(names, {"get_attendance", "get_source_health", "get_system_overview"})

    def test_tools_call_round_trip(self):
        envelope = c.make_tool_response("get_source_health", "ok", NOW, data={"sources": {}})
        dispatcher = FakeDispatcher({"get_source_health": envelope})
        resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_source_health", "arguments": {}}},
            dispatcher)
        self.assertFalse(resp["result"]["isError"])
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload, envelope)
        self.assertEqual(dispatcher.calls, [("get_source_health", {})])

    def test_unknown_tool_is_rejected(self):
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                  "params": {"name": "run_sql", "arguments": {}}}, FakeDispatcher({}))
        self.assertEqual(resp["error"]["code"], -32602)

    def test_dispatcher_exception_becomes_tool_error_not_crash(self):
        dispatcher = FakeDispatcher({"get_attendance": RuntimeError("boom")})
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                  "params": {"name": "get_attendance", "arguments": {}}}, dispatcher)
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("boom", resp["result"]["content"][0]["text"])

    def test_unknown_method_is_method_not_found(self):
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 6, "method": "nope"}, FakeDispatcher({}))
        self.assertEqual(resp["error"]["code"], -32601)


class FixtureDispatcherTest(unittest.TestCase):
    def test_returns_validated_fixture(self):
        envelope = c.make_tool_response("get_attendance", "empty", NOW, data={"week": 4, "courses": []})
        d = srv.FixtureDispatcher({"get_attendance": envelope})
        got = d.call("get_attendance", {})
        self.assertEqual(got["data"], envelope["data"])
        self.assertIn(srv.FIXTURE_GAP, got["coverage_gaps"])

    def test_unknown_tool_raises(self):
        d = srv.FixtureDispatcher({})
        self.assertRaises(KeyError, d.call, "get_attendance", {})


class SubprocessRoundTripTest(unittest.TestCase):
    """tools/list and tools/call against the real stdio server, fixtures standing in for backends."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        fixtures = {
            "get_attendance": c.make_tool_response("get_attendance", "ok", NOW,
                                                    data={"week": 4, "courses": [{"course_code": "FIT2004"}]}),
            "get_source_health": c.make_tool_response("get_source_health", "ok", NOW, data={"sources": {}}),
            "get_system_overview": c.make_tool_response("get_system_overview", "ok", NOW,
                                                         data={"parent_color": "green"}),
        }
        self.fixtures_path = os.path.join(self.tmpdir.name, "fixtures.json")
        with open(self.fixtures_path, "w", encoding="utf-8") as fh:
            json.dump(fixtures, fh)
        self.fixtures = fixtures

    def tearDown(self):
        self.tmpdir.cleanup()

    def _run(self, requests):
        env = dict(os.environ, ASSISTHUB_MCP_FIXTURES=self.fixtures_path, PYTHONDONTWRITEBYTECODE="1")
        stdin_data = "".join(json.dumps(r) + "\n" for r in requests)
        proc = subprocess.run([sys.executable, "-m", "assisthub_core.tools.mcp_server"],
                              input=stdin_data, capture_output=True, text=True, cwd=str(CORE_DIR), env=env, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        return lines

    def test_tools_list_over_subprocess(self):
        responses = self._run([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}])
        self.assertEqual(len(responses), 1)
        names = {t["name"] for t in responses[0]["result"]["tools"]}
        self.assertEqual(names, {"get_attendance", "get_source_health", "get_system_overview"})

    def test_tools_call_over_subprocess_with_fixture_backend(self):
        responses = self._run([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "get_attendance", "arguments": {"week": 4}}},
        ])
        # the notification produced no line, so exactly two responses come back
        self.assertEqual(len(responses), 2)
        call_response = responses[1]
        payload = json.loads(call_response["result"]["content"][0]["text"])
        self.assertEqual(payload["data"], self.fixtures["get_attendance"]["data"])
        self.assertIn(srv.FIXTURE_GAP, payload["coverage_gaps"])
        self.assertFalse(call_response["result"]["isError"])


if __name__ == "__main__":
    unittest.main()


class FixtureNeverLooksLiveTest(unittest.TestCase):
    def test_fixture_marked_and_empty_downgraded(self):
        from assisthub_core.contracts import make_tool_response
        from assisthub_core.tools.mcp_server import FIXTURE_GAP, FixtureDispatcher
        fx = {"get_attendance": make_tool_response("get_attendance", "empty", "2026-09-22T08:00:00+00:00", data=[])}
        r = FixtureDispatcher(fx).call("get_attendance", {})
        self.assertEqual(r["status"], "unknown")
        self.assertIn(FIXTURE_GAP, r["coverage_gaps"])
