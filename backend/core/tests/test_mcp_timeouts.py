"""Synthetic socket transport tests: no real Core or Moodle connection."""
import json
import socket
import unittest
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core import core_protocol
from assisthub_core.tools import mcp_server


NOW = "2026-10-04T00:00:00+00:00"
MOODLE_TOOLS = (
    "search_moodle", "read_moodle", "get_moodle_assignment_bundle",
    "get_moodle_changes", "export_moodle_materials",
)


class SyntheticSocket:
    def __init__(self, *, timeout_at=None, response_delay=0, core_error=False):
        self.timeout_at = timeout_at
        self.response_delay = response_delay
        self.core_error = core_error
        self.timeout = None
        self.path = None
        self.request = None
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, path):
        self.path = path
        if self.timeout_at == "connect":
            raise socket.timeout("synthetic connect timeout")

    def sendall(self, payload):
        self.request = json.loads(payload)
        if self.timeout_at == "sendall":
            raise socket.timeout("synthetic send timeout")

    def recv(self, size):
        if self.timeout_at == "recv" or self.response_delay > self.timeout:
            raise socket.timeout("synthetic response timeout")
        if self.core_error:
            return core_protocol.encode(core_protocol.make_response(
                self.request["id"], error_code="INTERNAL", message="synthetic failure"))
        name = self.request["args"]["name"]
        response = contracts.make_tool_response(
            name, "ok", NOW, data={"capabilities": {"moodle_gateway": True}})
        return core_protocol.encode(core_protocol.make_response(self.request["id"], response))


class CoreDispatcherTimeoutTest(unittest.TestCase):
    def setUp(self):
        self.sockets = []
        self.socket_options = {}
        self.socket_path = "/synthetic/core.sock"
        self.socket_factory = self.enterContext(patch.object(
            core_protocol.socket, "socket", side_effect=self.new_socket))
        self.dispatcher = mcp_server.CoreDispatcher(self.socket_path)

    def new_socket(self, family, kind):
        self.assertEqual((family, kind), (socket.AF_UNIX, socket.SOCK_STREAM))
        sock = SyntheticSocket(**self.socket_options)
        self.sockets.append(sock)
        return sock

    def test_all_five_moodle_tools_use_240_seconds(self):
        for name in MOODLE_TOOLS:
            with self.subTest(tool=name):
                arguments = {"freshness": "current"}
                response = self.dispatcher.call(name, arguments)
                self.assertEqual(response["tool"], name)
                sock = self.sockets[-1]
                self.assertEqual(sock.timeout, 240.0)
                self.assertEqual(sock.path, self.socket_path)
                self.assertEqual(sock.request["args"], {"name": name, "args": arguments})
                self.assertTrue(sock.closed)

    def test_every_other_exposed_tool_keeps_ten_seconds(self):
        names = set(mcp_server.EXPOSED_TOOLS) - set(MOODLE_TOOLS)
        self.assertIn("get_moodle_assignments", names)
        self.assertIn("get_attendance", names)
        for name in sorted(names):
            with self.subTest(tool=name):
                self.dispatcher.call(name, None)
                self.assertEqual(self.sockets[-1].timeout, 10.0)
                self.assertEqual(self.sockets[-1].request["args"]["args"], {})

    def test_moodle_does_not_change_next_call_or_capability_probe(self):
        self.dispatcher.call("read_moodle", {})
        self.dispatcher.call("get_moodle_assignments", {})
        self.assertTrue(self.dispatcher.moodle_gateway_enabled())
        self.assertEqual([sock.timeout for sock in self.sockets], [240.0, 10.0, 10.0])
        self.assertEqual(self.dispatcher.client.timeout, 10.0)

    def test_custom_default_still_applies_only_to_ordinary_calls(self):
        dispatcher = mcp_server.CoreDispatcher(self.socket_path, timeout=0.5)
        dispatcher.call("search_moodle", {})
        dispatcher.call("get_tasks", {})
        self.assertEqual([sock.timeout for sock in self.sockets], [240.0, 0.5])
        self.assertEqual(dispatcher.client.timeout, 0.5)

    def test_moodle_response_after_120_seconds_is_not_cut_off(self):
        # Simulate elapsed gateway work without sleeping or using a live service.
        self.socket_options = {"response_delay": 121.0}
        response = self.dispatcher.call("get_moodle_assignment_bundle", {"freshness": "current"})
        self.assertEqual(response["status"], "ok")

    def assert_timeout_unreachable(self, phase):
        self.socket_options = {"timeout_at": phase}
        for name in MOODLE_TOOLS + ("get_tasks",):
            with self.subTest(tool=name):
                with self.assertRaises(mcp_server.ToolCallFailed) as caught:
                    self.dispatcher.call(name, {})
                response = contracts.validate_tool_response(caught.exception.response)
                self.assertEqual(response["tool"], name)
                self.assertEqual(response["status"], "unavailable")
                self.assertEqual(response["error"], "core_unreachable")
                self.assertTrue(self.sockets[-1].closed)

    def test_connect_timeouts_remain_core_unreachable(self):
        self.assert_timeout_unreachable("connect")

    def test_send_timeouts_remain_core_unreachable(self):
        self.assert_timeout_unreachable("sendall")

    def test_receive_timeouts_remain_core_unreachable(self):
        self.assert_timeout_unreachable("recv")

    def test_timeout_is_an_mcp_tool_error_with_structured_envelope(self):
        self.socket_options = {"timeout_at": "recv"}
        # Discovery is healthy; the subsequent tool request times out.
        original_factory = self.new_socket

        def factory(family, kind):
            sock = original_factory(family, kind)
            if len(self.sockets) % 2 == 1:
                sock.timeout_at = None
            return sock

        self.socket_factory.side_effect = factory
        for name in MOODLE_TOOLS:
            with self.subTest(tool=name):
                response = mcp_server.handle_message(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": name, "arguments": {}}}, self.dispatcher)
                self.assertTrue(response["result"]["isError"])
                envelope = contracts.validate_tool_response(
                    json.loads(response["result"]["content"][0]["text"]))
                self.assertEqual(envelope["tool"], name)
                self.assertEqual(envelope["error"], "core_unreachable")

    def test_core_errors_keep_existing_mapping(self):
        self.socket_options = {"core_error": True}
        for name in MOODLE_TOOLS + ("get_tasks",):
            with self.subTest(tool=name):
                with self.assertRaises(mcp_server.ToolCallFailed) as caught:
                    self.dispatcher.call(name, {})
                self.assertEqual(caught.exception.response["error"], "core_error: INTERNAL")
