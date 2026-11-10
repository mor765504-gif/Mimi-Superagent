"""Malformed frames must not terminate credential-free Workspace stdio."""
import io
import json
import unittest

from adapters.google_workspace_mcp import mcp_server


class WorkspaceStdioTest(unittest.TestCase):
    def test_invalid_frames_then_initialize(self):
        invalid = [([], -32600), (None, -32600), (1, -32600), (True, -32600),
                   ("frame", -32600), ({}, -32600),
                   ({"method": [], "id": 1}, -32600),
                   ({"method": "initialize", "id": {}}, -32600),
                   ({"jsonrpc": "1.0", "method": "initialize", "id": 1}, -32600)]
        for params in ([], [1], "params", 1, False, None):
            invalid.append(({"id": 1, "method": "tools/call", "params": params}, -32602))
        for arguments in ([], [["message_id", "m"]], "args", 1, False, None):
            invalid.append(({"id": 1, "method": "tools/call", "params": {
                "name": "gmail_get", "arguments": arguments}}, -32602))
        for name in ([], {}, None, 1):
            invalid.append(({"id": 1, "method": "tools/call", "params": {"name": name}}, -32602))
        for frame, code in invalid:
            with self.subTest(frame=frame):
                output = io.StringIO()
                initialize = {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}}
                # Any accidental skill access fails immediately, without a provider.
                mcp_server.serve(object(), io.StringIO(json.dumps(frame) + "\n" +
                                     json.dumps(initialize) + "\n"), output)
                responses = [json.loads(line) for line in output.getvalue().splitlines()]
                self.assertEqual(len(responses), 2)
                self.assertEqual(responses[0]["error"]["code"], code)
                self.assertEqual(responses[1]["id"], 2)
                self.assertEqual(responses[1]["result"]["protocolVersion"], mcp_server.PROTOCOL_VERSION)

    def test_parse_error_then_initialize(self):
        output = io.StringIO()
        mcp_server.serve(object(), io.StringIO('{\n{"id": 2, "method": "initialize"}\n'), output)
        responses = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(responses[0]["error"]["code"], -32700)
        self.assertEqual(responses[1]["id"], 2)
