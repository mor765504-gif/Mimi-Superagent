import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from assisthub_core import contracts as c
from assisthub_core import core_protocol as p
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

    def test_tools_list_exposes_only_implemented_tools(self):
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, FakeDispatcher({}))
        names = {t["name"] for t in resp["result"]["tools"]}
        self.assertEqual(names, {"approve_action", "cancel_action", "cancel_event", "complete_task", "confirm_event", "execute_approved_action",
             "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_inbox", "get_schedule", "get_source_health",
             "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event", "record_task",
             "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events", "sync_source_tasks", "sync_timetable", "update_task", "update_waiting", "get_context", "upsert_context", "close_context", "get_email_thread", "get_moodle_assignments", "get_subscriptions"})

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

    def test_tool_call_failed_becomes_error_result_with_tool_response_payload(self):
        """ToolCallFailed (Core unreachable/erroring) must come back as isError=true, but the
        text payload is still a valid, parseable NAMED_TOOLS envelope -- never a bare string."""
        response = c.make_tool_response("get_attendance", "unavailable", NOW, error="core_unreachable")
        dispatcher = FakeDispatcher({"get_attendance": srv.ToolCallFailed(response)})
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                  "params": {"name": "get_attendance", "arguments": {}}}, dispatcher)
        self.assertTrue(resp["result"]["isError"])
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload, response)


class MalformedBoundaryTest(unittest.TestCase):
    def test_bad_shapes_never_dispatch_or_echo_input(self):
        secret = "synthetic-secret-marker"
        dispatcher = FakeDispatcher({})
        messages = [[], None, 1, secret, True]
        messages += [
            {"id": 1, "method": "tools/call", "params": value}
            for value in ([], None, 1, secret, True)
        ]
        messages += [
            {"id": 1, "method": "tools/call", "params": {
                "name": "record_task", "arguments": value}}
            for value in ([], None, 1, secret, True)
        ]
        messages += [{"id": 1, "method": "tools/call", "params": {"name": [secret]}},
                     {"id": {"secret": secret}, "method": "tools/list"},
                     {"id": 1, "method": [secret]}]
        for message in messages:
            with self.subTest(message=message):
                result = srv.handle_message(message, dispatcher)
                self.assertIn(result["error"]["code"], (-32600, -32602))
                self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(dispatcher.calls, [])

    def test_valid_nested_arrays_are_passed_intact(self):
        dispatcher = FakeDispatcher({"sync_timetable": {"ok": True}})
        arguments = {"my_classes": [{"course_code": "C", "groups": [1, 2]}]}
        result = srv.handle_message({"id": 1, "method": "tools/call", "params": {
            "name": "sync_timetable", "arguments": arguments}}, dispatcher)
        self.assertFalse(result["result"]["isError"])
        self.assertEqual(dispatcher.calls, [("sync_timetable", arguments)])

    def test_stdio_invalid_then_valid_survives(self):
        # Use a fresh actual interpreter and stdin/stdout, with synthetic fixtures.
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = Path(tmp) / "fixtures.json"
            fixtures.write_text("{}")
            env = dict(os.environ, ASSISTHUB_MCP_FIXTURES=str(fixtures),
                       PYTHONDONTWRITEBYTECODE="1")
            invalid = [(json.dumps(value), -32600)
                       for value in ([], None, 1, "synthetic-secret-marker", True)]
            invalid.append(('{"synthetic-secret-marker":', -32700))
            for value in ([], None, 1, "synthetic-secret-marker", True):
                invalid.append((json.dumps({"id": 1, "method": "tools/call", "params": value}), -32602))
                invalid.append((json.dumps({"id": 1, "method": "tools/call", "params": {
                    "name": "record_task", "arguments": value}}), -32602))
            lines = []
            for item, _ in invalid:
                lines.extend([item, json.dumps({"id": 9, "method": "initialize"})])
            proc = subprocess.run([sys.executable, "-m", "assisthub_core.tools.mcp_server"],
                                  input="\n".join(lines) + "\n", text=True,
                                  capture_output=True, env=env, cwd=str(CORE_DIR), timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("synthetic-secret-marker", proc.stdout + proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies), len(lines))
        for index, (_, expected_code) in enumerate(invalid):
            self.assertEqual(replies[index * 2]["error"]["code"], expected_code)
            self.assertEqual(replies[index * 2 + 1]["result"]["protocolVersion"], srv.PROTOCOL_VERSION)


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

    def test_fixture_marked_and_empty_downgraded(self):
        fx = {"get_attendance": c.make_tool_response("get_attendance", "empty", NOW, data=[])}
        r = srv.FixtureDispatcher(fx).call("get_attendance", {})
        self.assertEqual(r["status"], "unknown")
        self.assertIn(srv.FIXTURE_GAP, r["coverage_gaps"])


class BuildDispatcherTest(unittest.TestCase):
    def test_no_socket_no_fixtures_raises(self):
        env = {k: v for k, v in os.environ.items() if k not in ("ASSISTHUB_MCP_FIXTURES", "ASSISTHUB_CORE_SOCKET")}
        old = dict(os.environ)
        os.environ.clear()
        os.environ.update(env)
        try:
            self.assertRaises(RuntimeError, srv.build_dispatcher)
        finally:
            os.environ.clear()
            os.environ.update(old)

    def test_socket_set_builds_core_dispatcher(self):
        old = os.environ.get("ASSISTHUB_MCP_FIXTURES")
        os.environ.pop("ASSISTHUB_MCP_FIXTURES", None)
        os.environ["ASSISTHUB_CORE_SOCKET"] = "/tmp/does-not-exist.sock"
        try:
            d = srv.build_dispatcher()
            self.assertIsInstance(d, srv.CoreDispatcher)
        finally:
            os.environ.pop("ASSISTHUB_CORE_SOCKET", None)
            if old is not None:
                os.environ["ASSISTHUB_MCP_FIXTURES"] = old


class _FakeCoreServer:
    """A fake Core process: answers `tool` op requests over an AF_UNIX socket using
    core_protocol.encode/make_response, exactly like the real Core server would."""

    def __init__(self, path, handler):
        self.handler = handler
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(5)
        self.srv.settimeout(0.5)
        self._stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self._stop:
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    line = conn.makefile("rb").readline()
                    if not line:
                        continue
                    req = json.loads(line)
                    conn.sendall(p.encode(self.handler(req)))
                except Exception:
                    pass

    def close(self):
        self._stop = True
        self.thread.join(timeout=2)
        self.srv.close()


class CoreDispatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(dir="/tmp")
        self.sock_path = os.path.join(self.tmpdir, "core.sock")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_passthrough_on_success(self):
        envelope = c.make_tool_response("get_source_health", "ok", NOW, data={"sources": {}})
        server = _FakeCoreServer(self.sock_path, lambda req: p.make_response(req["id"], envelope))
        try:
            d = srv.CoreDispatcher(self.sock_path, timeout=2)
            got = d.call("get_source_health", {})
            self.assertEqual(got, envelope)
        finally:
            server.close()

    def test_no_core_raises_tool_call_failed_core_unreachable(self):
        d = srv.CoreDispatcher(self.sock_path, timeout=0.5)  # nothing listening
        with self.assertRaises(srv.ToolCallFailed) as cm:
            d.call("get_source_health", {})
        self.assertEqual(cm.exception.response["status"], "unavailable")
        self.assertEqual(cm.exception.response["error"], "core_unreachable")

    def test_core_error_raises_tool_call_failed_core_error(self):
        server = _FakeCoreServer(self.sock_path,
                                 lambda req: p.make_response(req["id"], error_code="INTERNAL", message="boom"))
        try:
            d = srv.CoreDispatcher(self.sock_path, timeout=2)
            with self.assertRaises(srv.ToolCallFailed) as cm:
                d.call("get_source_health", {})
            self.assertEqual(cm.exception.response["status"], "unavailable")
            self.assertIn("core_error: INTERNAL", cm.exception.response["error"])
        finally:
            server.close()


class SubprocessRoundTripFixtureTest(unittest.TestCase):
    """tools/list and tools/call against the real stdio server, fixtures standing in for Core."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(dir="/tmp")
        fixtures = {
            "get_attendance": c.make_tool_response("get_attendance", "ok", NOW,
                                                    data={"week": 4, "courses": [{"course_code": "FIT2004"}]}),
            "get_source_health": c.make_tool_response("get_source_health", "ok", NOW, data={"sources": {}}),
            "get_system_overview": c.make_tool_response("get_system_overview", "ok", NOW,
                                                         data={"parent_color": "green"}),
            "get_ai_cost": c.make_tool_response("get_ai_cost", "empty", NOW, data={"call_count": 0}),
        }
        self.fixtures_path = os.path.join(self.tmpdir, "fixtures.json")
        with open(self.fixtures_path, "w", encoding="utf-8") as fh:
            json.dump(fixtures, fh)
        self.fixtures = fixtures

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _run(self, requests):
        env = dict(os.environ, ASSISTHUB_MCP_FIXTURES=self.fixtures_path, PYTHONDONTWRITEBYTECODE="1")
        env.pop("ASSISTHUB_CORE_SOCKET", None)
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
        self.assertEqual(names, {"approve_action", "cancel_action", "cancel_event", "complete_task", "confirm_event", "execute_approved_action",
             "get_actions", "get_ai_cost", "get_attendance", "get_brief", "get_inbox", "get_schedule", "get_source_health",
             "get_system_overview", "get_tasks", "get_waiting", "move_day_plan", "plan_schedule", "record_event", "record_task",
             "record_waiting", "reschedule_task", "snooze", "stage_action", "sync_source_events", "sync_source_tasks", "sync_timetable", "update_task", "update_waiting", "get_context", "upsert_context", "close_context", "get_email_thread", "get_moodle_assignments", "get_subscriptions"})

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


class SubprocessRoundTripCoreTest(unittest.TestCase):
    """tools/call against the real stdio server, talking to a real (fake) Core socket --
    the production path, not the fixture seam."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(dir="/tmp")
        self.sock_path = os.path.join(self.tmpdir, "core.sock")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _run(self, requests, env_extra=None):
        env = dict(os.environ, ASSISTHUB_MCP_BINDING_REF="synthetic-private-reference", ASSISTHUB_CORE_SOCKET=self.sock_path, PYTHONDONTWRITEBYTECODE="1")
        env.pop("ASSISTHUB_MCP_FIXTURES", None)
        env.update(env_extra or {})
        stdin_data = "".join(json.dumps(r) + "\n" for r in requests)
        proc = subprocess.run([sys.executable, "-m", "assisthub_core.tools.mcp_server"],
                              input=stdin_data, capture_output=True, text=True, cwd=str(CORE_DIR), env=env, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def test_tools_call_over_subprocess_against_fake_core_socket(self):
        envelope = c.make_tool_response("get_source_health", "ok", NOW, data={"sources": {}})
        server = _FakeCoreServer(self.sock_path, lambda req: p.make_response(req["id"], envelope))
        try:
            responses = self._run([
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "get_source_health", "arguments": {}}},
            ])
        finally:
            server.close()
        self.assertEqual(len(responses), 1)
        payload = json.loads(responses[0]["result"]["content"][0]["text"])
        self.assertEqual(payload, envelope)
        self.assertFalse(responses[0]["result"]["isError"])

    def test_invalid_arguments_never_reach_core_and_nested_arrays_survive(self):
        envelope = c.make_tool_response("get_source_health", "ok", NOW, data={"sources": {}})
        calls = []

        def handler(request):
            calls.append(request)
            return p.make_response(request["id"], envelope)

        server = _FakeCoreServer(self.sock_path, handler)
        arguments = {"nested": [{"values": [1, 2, None]}]}
        requests = [
            {"id": 1, "method": "tools/call", "params": {
                "name": "get_source_health", "arguments": value}}
            for value in ([], None, 1, True, "synthetic-secret-marker")
        ]
        requests.append({"id": 2, "method": "tools/call", "params": {
            "name": "get_source_health", "arguments": arguments}})
        try:
            responses = self._run(requests)
        finally:
            server.close()
        self.assertEqual([r["error"]["code"] for r in responses[:-1]], [-32602] * 5)
        self.assertFalse(responses[-1]["result"]["isError"])
        self.assertNotIn("synthetic-secret-marker", json.dumps(responses))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["args"]["args"], arguments)

    def test_tools_call_over_subprocess_with_no_core_is_unavailable(self):
        # no server bound to self.sock_path at all
        responses = self._run([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "get_source_health", "arguments": {}}},
        ])
        self.assertEqual(len(responses), 1)
        result = responses[0]["result"]
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        c.validate_tool_response(payload)
        self.assertEqual(payload["status"], "unavailable")
        self.assertEqual(payload["error"], "core_unreachable")

    def test_tools_list_over_subprocess_with_no_core_returns_jsonrpc_error_not_empty(self):
        # Core unreachable during tools/list must return JSON-RPC error, never result.tools=[]
        responses = self._run([{"jsonrpc": "2.0", "id": 11, "method": "tools/list"}])
        self.assertEqual(len(responses), 1)
        self.assertIn("error", responses[0])
        self.assertNotIn("result", responses[0])
        self.assertEqual(responses[0]["error"]["message"], "core_unreachable")

    def test_tools_list_distinguishes_core_error_from_healthy_empty_catalog(self):
        # 1) CoreError on tool_discovery -> JSON-RPC error
        err_server = _FakeCoreServer(
            self.sock_path,
            lambda req: p.make_response(req["id"], error_code="INTERNAL", message="boom"),
        )
        try:
            d = srv.CoreDispatcher(self.sock_path, timeout=2)
            resp = srv.handle_message({"jsonrpc": "2.0", "id": 12, "method": "tools/list"}, d)
        finally:
            err_server.close()
        self.assertIn("error", resp)
        self.assertNotIn("result", resp)
        self.assertIn("core_error: INTERNAL", resp["error"]["message"])

        # 2) Healthy empty tool_discovery -> result.tools == []
        empty_sock = os.path.join(self.tmpdir, "core-empty.sock")
        empty_server = _FakeCoreServer(
            empty_sock,
            lambda req: p.make_response(req["id"], []),
        )
        try:
            d_empty = srv.CoreDispatcher(empty_sock, timeout=2)
            resp_empty = srv.handle_message({"jsonrpc": "2.0", "id": 13, "method": "tools/list"}, d_empty)
        finally:
            empty_server.close()
        self.assertNotIn("error", resp_empty)
        self.assertEqual(resp_empty["result"], {"tools": []})

    def test_four_inventory_descriptions_distinguish_tasks_schedule_managed_and_todo(self):
        by_name = {s["name"]: s["description"] for s in srv.TOOL_SPECS}
        self.assertIn("get_schedule", by_name["get_tasks"])
        self.assertIn("mimi_list_tasks", by_name["get_tasks"])
        self.assertIn("todo_list", by_name["get_tasks"])
        self.assertIn("get_tasks", by_name["get_schedule"])
        self.assertIn("mimi_list_tasks", by_name["get_schedule"])
        self.assertIn("todo_list", by_name["get_schedule"])


if __name__ == "__main__":
    unittest.main()
