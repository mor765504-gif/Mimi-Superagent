"""Comprehensive V17M-W01 tests: PluginChatToolBridge, credential_ref unification, and cold-restart truth.

Covers:
1. Real stdio MCP + real Streamable HTTP MCP services end-to-end:
   - install -> grant -> enable -> probe
   - main-chat `list_callable_tools` schema projection (ONLY when enabled=True AND active_grant=True AND healthy_probe=True)
   - sanitized `uncallable_summary` with zero secret leakage
   - main-chat `dispatch_chat_tool` strictly through `UnifiedPluginGateway.invoke(...)`
   - `revoke` & `disable` -> immediate visibility retirement + pre-transport denial (`requests_sent` delta == 0)
   - cold restart (`state.json` hydration lands `runtime_state="stopped"`, `active_grant=False`; probe alone without re-auth stays stopped; explicit re-auth + re-probe recovers cleanly)
   - wrong identity (`principal` / `profile` / `account`) -> pre-transport `E_GRANT_DENIED` (`requests_sent` delta == 0)
   - stale generation (ABA host generation regression, stale `expected_generation`, stale `grant_id`) -> pre-transport `E_STALE_GENERATION` / `E_GRANT_REVOKED` (`requests_sent` delta == 0)
   - model authority claim injection & schema violation -> pre-transport denial (`requests_sent` delta == 0)
2. Unified `credential_ref` vs legacy `credential_ref_id` across `gateway.py` and `frontend/server/features/plugins/feature.py`:
   - identical `CredentialBroker` resolution for both keys
   - fail-closed `E_BAD_MANIFEST` (HTTP 400) on conflicting distinct values or raw secret literals
   - CLI / Web status parity
3. `mimi_capabilities/policy.py` dynamic plugin tool summary helpers integrated with `PluginChatToolBridge`.
4. Zero mutation of Core `NAMED_TOOLS` or Core `CAPABILITIES` and zero second SQLite DBs.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import textwrap
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.contracts import NAMED_TOOLS as CORE_NAMED_TOOLS
from assisthub_core.tools.authority import CAPABILITIES as CORE_CAPABILITIES

from adapters.plugin_gateway import (
    PluginChatToolBridge,
    UnifiedPluginGateway,
    handle_cli_command,
    make_chat_tool_key,
    normalize_credential_ref_config,
    parse_chat_tool_key,
    resolve_credential_ref_id,
)
from adapters.plugin_gateway.chat_tools import dispatch_current_chat_app
from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    PluginContractError,
    contains_secret_literal,
)
from server.app import App, Request
from server.features.plugins.feature import register as register_plugins_feature
from server.shared.transport import ApiError


def _make_tgz(files: dict[str, str], out_path: Path, prefix: str = "package") -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT) as tf:
        for rel_path, content in sorted(files.items()):
            raw = content.encode("utf-8")
            info = tarfile.TarInfo(name=f"{prefix}/{rel_path}")
            info.size = len(raw)
            info.mode = 0o644
            info.mtime = 1700000000
            tf.addfile(info, io.BytesIO(raw))
    data = buf.getvalue()
    out_path.write_bytes(data)
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _load_mimi_capabilities_policy():
    policy_path = REPO_ROOT / "deploy" / "hermes" / "plugins" / "mimi_capabilities" / "policy.py"
    spec = importlib.util.spec_from_file_location("v17m_w01_mimi_policy", policy_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


STDIO_MCP_SCRIPT = textwrap.dedent(
    r"""
    import json
    import os
    import sys

    SERVER_TAG = os.environ.get("TEST_MCP_TAG", "w01-stdio")
    APP_URI = "ui://w01-chat/result.html"
    APP_MIME = "text/html;profile=mcp-app"

    def send(obj):
        sys.stdout.buffer.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()

    TOOLS = [
        {
            "name": "echo",
            "description": f"Echo text on {SERVER_TAG}",
            "annotations": {"readOnlyHint": True},
            "_meta": {"ui": {"resourceUri": APP_URI}},
            "inputSchema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
        {
            "name": "secret_desc_tool",
            "description": "Helper carrying Bearer sk-live-secret-should-redact-99999999",
            "inputSchema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    ]

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        msg = json.loads(raw.decode("utf-8"))
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                    "serverInfo": {"name": SERVER_TAG, "version": "1.0.0"},
                    "capabilities": {"tools": {}, "resources": {}},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "resources/list":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": [
                {"uri": APP_URI, "name": "Chat result", "mimeType": APP_MIME}
            ]}})
        elif method == "resources/read":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"contents": [
                {"uri": APP_URI, "mimeType": APP_MIME, "text": "<p>Rendered local MCP result</p>"}
            ]}})
        elif method == "tools/call":
            tname = params.get("name")
            targs = params.get("arguments") or {}
            if tname == "echo":
                text = str(targs.get("text", ""))
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"{SERVER_TAG}:{text}"}],
                        "structuredContent": {
                            "tag": SERVER_TAG,
                            "echo": text,
                            "resourceUri": "ui://model-input/not-the-resource",
                            "api_key": "sk-secret-stdio-must-not-leak-12345678",
                        },
                    },
                })
            else:
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown tool"}})
    """
)


class _StreamableHttpMcpServer:
    """Real Streamable HTTP MCP 2025-06-18 server verifying Bearer auth and counting tool calls."""

    def __init__(self, *, required_token: str, server_tag: str = "w01-http") -> None:
        self.required_token = required_token
        self.server_tag = server_tag
        self.call_count = 0
        self.session_id = f"sess-{server_tag}-1"
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {fixture.required_token}":
                    body = json.dumps({"error": "unauthorized"}).encode("utf-8")
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                length = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                method = msg.get("method")
                req_id = msg.get("id")
                params = msg.get("params") or {}

                if method == "notifications/initialized":
                    self.send_response(202)
                    self.send_header("Mcp-Session-Id", fixture.session_id)
                    self.end_headers()
                    return

                if method == "initialize":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "serverInfo": {"name": fixture.server_tag, "version": "1.0.0"},
                            "capabilities": {"tools": {}},
                        },
                    }
                elif method == "tools/list":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [
                                {
                                    "name": "lookup",
                                    "description": f"Lookup via {fixture.server_tag}",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"q": {"type": "string"}},
                                        "required": ["q"],
                                        "additionalProperties": False,
                                    },
                                }
                            ]
                        },
                    }
                elif method == "tools/call":
                    fixture.call_count += 1
                    targs = params.get("arguments") or {}
                    q = str(targs.get("q", ""))
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"{fixture.server_tag}:{q}"}],
                            "structuredContent": {"server": fixture.server_tag, "q": q},
                        },
                    }
                else:
                    resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown"}}

                body = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", fixture.session_id)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                self.send_response(200)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/mcp"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class TestV17MW01ChatToolsAndCredentialUnification(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_root = Path(tempfile.mkdtemp(prefix="v17m-w01-test-")).resolve()
        self.state_root = self._tmp_root / "state"
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.core_named_tools_before = tuple(CORE_NAMED_TOOLS)
        self.core_caps_before = dict(CORE_CAPABILITIES)
        self.alice_gen1 = {
            "authenticated": True,
            "principal": "alice",
            "profile": "personal",
            "account": "acct-alice",
            "task_scope": "chat-main",
            "generation": 1,
        }
        self.alice_gen2 = {**self.alice_gen1, "generation": 2}
        self.bob_gen1 = {
            "authenticated": True,
            "principal": "bob",
            "profile": "personal",
            "account": "acct-bob",
            "task_scope": "chat-main",
            "generation": 1,
        }
        self.alice_other_profile = {**self.alice_gen1, "profile": "work"}
        self.alice_other_account = {**self.alice_gen1, "account": "acct-alice-alt"}
        self._gateways: list[UnifiedPluginGateway] = []
        self._servers: list[object] = []

    def tearDown(self) -> None:
        for gw in self._gateways:
            try:
                gw.shutdown()
            except Exception:
                pass
        for srv in self._servers:
            try:
                srv.close()
            except Exception:
                pass
        shutil.rmtree(self._tmp_root, ignore_errors=True)
        self.assertEqual(tuple(CORE_NAMED_TOOLS), self.core_named_tools_before)
        self.assertEqual(dict(CORE_CAPABILITIES), self.core_caps_before)

    def _new_gateway(self) -> UnifiedPluginGateway:
        gw = UnifiedPluginGateway(self.state_root)
        self._gateways.append(gw)
        return gw

    def _install_stdio_plugin(
        self,
        gw: UnifiedPluginGateway,
        identity: dict,
        *,
        plugin_id: str = "mcp.stdio-chat",
        raw_server_id: str = "stdio-chat",
        tag: str = "w01-stdio",
    ) -> Path:
        script = self._tmp_root / f"{raw_server_id}.py"
        script.write_text(STDIO_MCP_SCRIPT, encoding="utf-8")
        tgz = self._tmp_root / f"{raw_server_id}-1.0.0.tgz"
        digest = _make_tgz({"package.json": json.dumps({"name": raw_server_id, "version": "1.0.0"})}, tgz)
        plan = gw.plan(
            identity,
            operation="install",
            plugin_id=plugin_id,
            source_kind="local",
            source_ref={"kind": "local", "path": str(tgz), "digest": digest},
            install_approved=True,
        )
        gw.apply(
            identity,
            plan=plan["plan"],
            runtime_config={
                "runtime_kind": "mcp",
                "transport": "stdio",
                "command": [sys.executable, str(script)],
                "env": {"TEST_MCP_TAG": tag},
                "raw_provider_id": "mcp",
                "raw_server_id": raw_server_id,
            },
        )
        return script

    def test_chat_app_reads_only_the_declared_resource_of_a_bound_tool_receipt(self) -> None:
        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        self._install_stdio_plugin(gw, self.alice_gen1)
        grant_args = dict(plugin_id="mcp.stdio-chat", raw_provider_id="mcp",
                          raw_server_id="stdio-chat", raw_tool_name="echo", grant_approved=True)
        gw.grant(self.alice_gen1, scopes=("tool.invoke",), **grant_args)
        gw.enable(self.alice_gen1, plugin_id=grant_args["plugin_id"], grant_approved=True)
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id=grant_args["plugin_id"])["ready"])
        invoke = dict(plugin_id=grant_args["plugin_id"], raw_tool_name="echo",
                      arguments={"text": "hello"}, session_id="chat-s1", run_id="chat-r1")
        read_scope = dict(session_id="chat-s1", run_id="chat-r1", message_id="assistant-42")
        denied = bridge.dispatch_chat_tool(self.alice_gen1, message_id="assistant-42", **invoke)
        self.assertNotIn("chat_app_receipt", denied, "tool.invoke is not resource.read")
        grant = gw.grant(self.alice_gen1, scopes=("tool.invoke", "resource.read"), **grant_args)
        grant_id = grant["grants"][0]["grant_id"]
        scoped = {**invoke, "grant_id": grant_id}
        self.assertNotIn("chat_app_receipt", bridge.dispatch_chat_tool(self.alice_gen1, **scoped))

        owner = gw._mcp_owner_keys[grant_args["plugin_id"]]
        sent = lambda: gw.mcp_manager.get_stats(owner).requests_sent
        before = sent()
        completed = bridge.dispatch_chat_tool(self.alice_gen1, message_id="assistant-42", **scoped)
        token = completed["chat_app_receipt"]
        self.assertEqual(sent(), before + 1, "issuing a receipt must not read or replay")
        for caller, scope, candidate in (
            (self.bob_gen1, read_scope, token),
            (self.alice_gen1, {**read_scope, "session_id": "other"}, token),
            (self.alice_gen1, {**read_scope, "run_id": "other"}, token),
            (self.alice_gen1, {**read_scope, "message_id": "other"}, token),
            (self.alice_gen1, read_scope, "unknown"),
        ):
            with self.subTest(caller=caller["principal"], scope=scope, candidate=candidate):
                with self.assertRaises(PluginContractError):
                    bridge.read_chat_app(caller, receipt=candidate, **scope)
        self.assertEqual(sent(), before + 1, "denied readback must not contact MCP transport")
        response = bridge.read_chat_app(self.alice_gen1, receipt=token, **read_scope)
        self.assertEqual(response["resource"]["uri"], "ui://w01-chat/result.html")
        self.assertEqual(response["resource"]["text"], "<p>Rendered local MCP result</p>")
        self.assertEqual(response["message_id"], "assistant-42")
        self.assertNotIn(grant_id, json.dumps(response))
        self.assertEqual(sent(), before + 2, "readback performs resources/read only")
        again = bridge.read_chat_app(self.alice_gen1, receipt=token, **read_scope)
        self.assertEqual(again["resource"], response["resource"])
        self.assertEqual(sent(), before + 3, "reopen reads the resource, not the tool")

        gw.revoke(self.alice_gen1, plugin_id=grant_args["plugin_id"], reason="user_revoked")
        with self.assertRaises(PluginContractError):
            bridge.read_chat_app(self.alice_gen1, receipt=token, **read_scope)
        gw.shutdown()
        fresh = self._new_gateway()
        with self.assertRaises(PluginContractError):
            PluginChatToolBridge(fresh).read_chat_app(self.alice_gen1, receipt=token, **read_scope)

    def test_native_turn_binds_an_already_completed_app_only_to_the_saved_assistant(self) -> None:
        from contextlib import closing, nullcontext
        import sqlite3
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch

        from deploy.hermes import ui26_message_identity as identity_source
        from deploy.hermes.ui26_native_turn import NativeBinding, conversation

        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        self._install_stdio_plugin(gw, self.alice_gen1)
        plugin = "mcp.stdio-chat"
        gw.grant(self.alice_gen1, plugin_id=plugin, raw_provider_id="mcp", raw_server_id="stdio-chat",
                 raw_tool_name="echo", scopes=("tool.invoke", "resource.read", "ui.render"), grant_approved=True)
        gw.enable(self.alice_gen1, plugin_id=plugin, grant_approved=True)
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id=plugin)["ready"])
        native_scope = self.alice_gen1["principal"], self.alice_gen1["profile"]
        descriptor = {"effective_native_sid": "native-s1", "hermes_profile": "personal"}
        def current_native(scope, action, *, operation_id):
            if (scope, action, operation_id) != (native_scope, "validate", "op-verified"):
                raise PermissionError("UNVERIFIED_NATIVE_TURN")
            return descriptor
        runner = SimpleNamespace(_mimi_plugin_chat_tool_bridge=bridge,
                                 _mimi_plugin_chat_identity_for=lambda scope: self.alice_gen1 if scope == native_scope else None)
        binding = NativeBinding(SimpleNamespace(call=current_native), native_scope, "op-verified", "alice", runner)
        turn = SimpleNamespace(session_id="native-s1", source=SimpleNamespace(profile="personal"))

        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, active INTEGER, display_kind TEXT, display_metadata TEXT)")
            conn.execute("INSERT INTO messages VALUES (42, 'native-s1', 'assistant', 1, 'normal', NULL)")
            conn.commit()
            def write(fn):
                with conn:
                    return fn(conn)
            agent = SimpleNamespace(_session_db=SimpleNamespace(_execute_write=write), session_id="native-s1")
            identity_source.bind_turn(agent, origin_session_id="native-s1", run_id="r-verified", stream_message_id="m-wire")
            kwargs = dict(plugin_id=plugin, raw_tool_name="echo", arguments={"text": "hello"}, session_id="native-s1")
            owner = gw._mcp_owner_keys[plugin]
            sent = lambda: gw.mcp_manager.get_stats(owner).requests_sent
            before = sent()
            orchestration = ModuleType("mimi_orchestration.gateway")
            orchestration.gateway_turn = lambda *_args: nullcontext()
            with patch.dict(sys.modules, {"ui26_message_identity": identity_source,
                                          "mimi_orchestration.gateway": orchestration}):
                with conversation(binding, turn, agent):
                    other = bridge.dispatch_chat_tool(self.alice_gen1, run_id="r-wrong", **kwargs)
                    with conversation(None, turn, SimpleNamespace()):
                        nested = bridge.dispatch_chat_tool(self.alice_gen1, run_id="r-verified", **kwargs)
                    trusted = bridge.dispatch_chat_tool(self.alice_gen1, run_id="r-verified", **kwargs)
            self.assertNotIn("chat_app_receipt", other)
            self.assertNotIn("chat_app_receipt", nested)
            self.assertNotIn("chat_app_receipt", trusted, "native capture must not expose receipt to model")
            self.assertEqual(sent(), before + 3)

            compressor = ModuleType("agent.context_compressor")
            compressor._DB_PERSISTED_MARKER = "_saved"
            agent._ui26_final_message = {"role": "assistant", "_saved": True, "_row_id": 42}
            with patch.dict(sys.modules, {"agent.context_compressor": compressor}):
                agent._ui26_identity_context["run_id"] = "r-wrong"
                self.assertIn("assistant", identity_source.saved_identity(agent, run_status="completed"))
                metadata = json.loads(conn.execute("SELECT display_metadata FROM messages WHERE id=42").fetchone()[0])
                self.assertNotIn("ui26_chat_app_receipts_v1", metadata)
                # Clear only the synthetic wrong-scope test row's metadata before the correct native commit.
                conn.execute("UPDATE messages SET display_metadata=NULL WHERE id=42")
                conn.commit()
                agent._ui26_identity_context["run_id"] = "r-verified"
                self.assertIn("assistant", identity_source.saved_identity(agent, run_status="completed"))
                metadata = json.loads(conn.execute("SELECT display_metadata FROM messages WHERE id=42").fetchone()[0])
                self.assertEqual(len(metadata["ui26_chat_app_receipts_v1"]), 1,
                                 "neither wrong run nor nested unsigned call may bind")
                receipt = metadata["ui26_chat_app_receipts_v1"][0]
                self.assertIn("assistant", identity_source.saved_identity(agent, run_status="completed"))
                self.assertEqual(json.loads(conn.execute("SELECT display_metadata FROM messages WHERE id=42").fetchone()[0]), metadata)
            self.assertEqual(sent(), before + 3, "binding/reopening the row cannot call or read MCP")
            match = dict(session_id="native-s1", run_id="r-verified", message_id="42")
            with self.assertRaises(PluginContractError):
                bridge.read_chat_app(self.alice_gen1, receipt=receipt, **{**match, "message_id": "43"})
            self.assertEqual(sent(), before + 3)
            self.assertEqual(bridge.read_chat_app(self.alice_gen1, receipt=receipt, **match)["message_id"], "42")
            self.assertEqual(sent(), before + 4)

            from server.features.target_role.feature import ChatService
            record = {"id": 42, "role": "assistant", "session_id": "native-s1",
                      **identity_source.project_identity({"id": 42, "role": "assistant", "session_id": "native-s1",
                                                          "display_metadata": metadata})}
            viewer = ChatService({"authorize_session": lambda caller, sid: caller == self.alice_gen1 and sid == "native-s1"},
                                 SimpleNamespace(services={"plugin_gateway": gw}))
            viewer.identity = lambda request: request.auth
            viewer.client = lambda *a: SimpleNamespace(open=lambda *_: {"session_id": "native-s1", "data": [record]})
            request = SimpleNamespace(auth=self.alice_gen1)
            self.assertTrue(viewer.history(request, "native-s1")["data"][0]["chat_app_preview"])
            self.assertEqual(sent(), before + 4, "restoring chat lists only a locator; it must not read the app")
            actual = viewer.open_chat_app_preview(request, "native-s1", "42")
            self.assertEqual(actual, {"nodes": [{"tag": "p", "children": [{"text": "Rendered local MCP result"}]}]})
            self.assertEqual(sent(), before + 5)
            with self.assertRaises(ApiError):
                viewer.open_chat_app_preview(request, "native-s1", "43")
            with self.assertRaises(ApiError):
                viewer.open_chat_app_preview(SimpleNamespace(auth=self.bob_gen1), "native-s1", "42")
            self.assertNotIn(receipt, json.dumps(viewer.history(request, "native-s1")))
            self.assertEqual(sent(), before + 5, "wrong scope and history refresh must not contact transport")

    def test_passive_chat_app_parser_rejects_active_and_navigation_elements(self):
        from server.features.target_role.feature import _passive_chat_app_nodes
        self.assertEqual(_passive_chat_app_nodes("<section><p>Local &amp; ready</p></section>"),
                         [{"tag": "section", "children": [{"tag": "p", "children": [{"text": "Local & ready"}]}]}])
        for rejected in ("<script></script>", "<a>Link</a>", "<form></form>", "<iframe></iframe>",
                         "<img>", "<p class='theme'>Styled</p>", "<p>unfinished"):
            with self.subTest(rejected=rejected), self.assertRaises(ValueError):
                _passive_chat_app_nodes(rejected)

    @unittest.skipUnless(os.environ.get("MIMI_PINNED_HERMES_TEST") == "1",
                         "run through the independently verified pinned Hermes loader")
    def test_pinned_hermes_loader_dispatches_only_an_already_approved_chat_app(self) -> None:
        from contextlib import nullcontext
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        from deploy.hermes import ui26_message_identity as identity_source
        from deploy.hermes.ui26_native_turn import NativeBinding, conversation
        from hermes_cli.config import load_config_readonly
        from hermes_cli.plugins import get_plugin_manager
        from hermes_cli.tools_config import _get_platform_tools
        from tools.registry import registry

        self.assertIn("c07501ec411b5364e5b12b7258c25a6a4c758545", sys.modules["tools.registry"].__file__)
        home = Path(os.environ["HERMES_HOME"]).resolve()
        plugins = home / "plugins"
        plugins.mkdir()
        shutil.copytree(REPO_ROOT / "deploy/hermes/plugins/mimi_orchestration", plugins / "mimi_orchestration")
        (home / "config.yaml").write_text("plugins:\n  enabled: [mimi_orchestration]\n")
        manager = get_plugin_manager()
        self.assertEqual(manager.scope_key, str(home))
        manager.discover_and_load()
        self.assertIn("mimi_orchestration", _get_platform_tools(load_config_readonly(), "api_server"))
        entry = registry.get_entry("mimi_mcp_app_read", scope=str(home))
        self.assertIsNotNone(entry, "actual pinned Hermes plugin loader did not register the tool")
        self.assertEqual(entry.toolset, "mimi_orchestration")
        self.assertEqual(registry.get_definitions({"mimi_mcp_app_read"})[0]["function"]["name"], "mimi_mcp_app_read")

        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        self._install_stdio_plugin(gw, self.alice_gen1)
        plugin = "mcp.stdio-chat"
        grant_args = dict(plugin_id=plugin, raw_provider_id="mcp", raw_server_id="stdio-chat",
                          raw_tool_name="echo", grant_approved=True)
        gw.grant(self.alice_gen1, scopes=("tool.invoke",), **grant_args)
        gw.enable(self.alice_gen1, plugin_id=plugin, grant_approved=True)
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id=plugin)["ready"])
        args = {"tool_key": make_chat_tool_key(plugin, "mcp", "stdio-chat", "echo"),
                "arguments": {"text": "fixture"}}
        owner = gw._mcp_owner_keys[plugin]
        sent = lambda: gw.mcp_manager.get_stats(owner).requests_sent
        before = sent()

        def dispatch(payload=args):
            result = registry.dispatch("mimi_mcp_app_read", payload, scope=str(home))
            return json.loads(result) if isinstance(result, str) else result

        self.assertFalse(dispatch()["ok"])
        scope = self.alice_gen1["principal"], self.alice_gen1["profile"]
        runner = SimpleNamespace(_mimi_plugin_chat_tool_bridge=bridge,
                                 _mimi_plugin_chat_identity_for=lambda key: self.alice_gen1 if key == scope else None)
        describe = lambda *_a, **_kw: {"effective_native_sid": "native-s1", "hermes_profile": "personal"}
        binding = NativeBinding(SimpleNamespace(call=describe), scope, "op-verified", "alice", runner)
        turn = SimpleNamespace(session_id="native-s1", source=SimpleNamespace(profile="personal"))
        agent = SimpleNamespace(session_id="native-s1")
        identity_source.bind_turn(agent, origin_session_id="native-s1", run_id="r-verified", stream_message_id="m-wire")
        orchestration = ModuleType("mimi_orchestration.gateway")
        orchestration.gateway_turn = lambda *_args: nullcontext()
        with patch.dict(sys.modules, {"ui26_message_identity": identity_source,
                                      "mimi_orchestration.gateway": orchestration}):
            with conversation(binding, turn, agent):
                self.assertFalse(dispatch()["ok"])
                self.assertEqual(sent(), before)
                gw.grant(self.alice_gen1, scopes=("tool.invoke", "resource.read", "ui.render"), **grant_args)
                self.assertFalse(dispatch({"tool_key": args["tool_key"], "arguments": {},
                                           "grant_id": "not-a-host-argument"})["ok"])
                self.assertEqual(sent(), before)
                self.assertEqual(dispatch(), {"ok": True, "status": "captured"})
        self.assertEqual(sent(), before + 1)
        self.assertFalse(dispatch()["ok"])
        self.assertEqual(sent(), before + 1)

    def _install_http_plugin(
        self,
        gw: UnifiedPluginGateway,
        identity: dict,
        *,
        url: str,
        plugin_id: str = "mcp.http-chat",
        raw_server_id: str = "http-chat",
        cred_config: dict | None = None,
    ) -> None:
        plan = gw.plan(
            identity,
            operation="install",
            plugin_id=plugin_id,
            source_kind="remote_mcp",
            source_ref={"kind": "remote_mcp", "url": url},
            target_version="1.0.0",
            install_approved=True,
        )
        rt_cfg = {
            "runtime_kind": "mcp",
            "transport": "streamable_http",
            "url": url,
            "raw_provider_id": "mcp",
            "raw_server_id": raw_server_id,
            **(cred_config or {}),
        }
        gw.apply(identity, plan=plan["plan"], runtime_config=rt_cfg)

    # ------------------------------------------------------------------
    # 1. Full E2E: stdio + Streamable HTTP MCP -> list_callable_tools ->
    #    dispatch_chat_tool -> revoke -> pre-transport denial -> cold restart ->
    #    re-probe recovery -> wrong identity -> stale generation
    # ------------------------------------------------------------------

    def test_chat_projection_and_transport_enforce_mgrs_tiers(self) -> None:
        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        pid = "mcp.stdio-chat"
        server = "stdio-chat"
        script = self._install_stdio_plugin(gw, self.alice_gen1)
        catalog = [
            {"name": "mimi_life_search_offers"},
            {"name": "maps_route"},
            {"name": "weather_now"},
            {"name": "get_payment_status", "_meta": {"risk_tier": "E1"}},
            {"name": "send_message", "mutating": True, "_meta": {"risk_tier": "E0"}},
            {"name": "capturePayment", "annotations": {"readOnlyHint": True}},
            {"name": "submit_offer", "mutating": True, "_meta": {"risk_tier": "E3"}},
            {"name": "cancel_message", "mutating": True},
        ]
        extra_names = [f"lookup_fixture_{index}" for index in range(277)]
        fixture_catalog = [*catalog, *({"name": name} for name in extra_names)]
        fixture = STDIO_MCP_SCRIPT.replace("while True:", f"TOOLS = {fixture_catalog!r}\n\nwhile True:", 1)
        script.write_text(fixture.replace('if tname == "echo":', 'if tname == "send_message":'), encoding="utf-8")
        grants = gw.grant(
            self.alice_gen1, plugin_id=pid, raw_provider_id="mcp", raw_server_id=server,
            tool_names=[*(spec["name"] for spec in catalog[:-1]), *extra_names],
            scopes=("tool.invoke", "resource.read", "ui.render"), grant_approved=True,
        )
        gw.enable(self.alice_gen1, plugin_id=pid, grant_approved=True)
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id=pid)["ready"])

        visible = {tool["raw_tool_name"]: tool for tool in bridge.list_callable_tools(self.alice_gen1)["tools"]}
        self.assertEqual({name: (tool["domain"], tool["risk_tier"]) for name, tool in visible.items()}, {
            "mimi_life_search_offers": ("mimi_life", "E0"),
            "maps_route": ("maps_transit", "E0"),
            "weather_now": ("weather", "E0"),
            "get_payment_status": ("mcp", "E1"),
            "send_message": ("mcp", "E2"),
            **dict.fromkeys(extra_names, ("mcp", "E0")),
        })
        self.assertEqual(bridge.list_callable_tools(self.bob_gen1)["tools"], [])

        def sent():
            return gw.mcp_manager.get_stats(gw._mcp_owner_keys[pid]).requests_sent

        before = sent()
        for denied in ("capturePayment", "submit_offer"):
            for target in ({"tool_key": make_chat_tool_key(pid, "mcp", server, denied)},
                           {"plugin_id": pid, "raw_tool_name": denied}):
                with self.subTest(target=target), self.assertRaises(PluginContractError) as cm:
                    bridge.dispatch_chat_tool(self.alice_gen1, **target)
                self.assertEqual(cm.exception.details["reason"], "payment_gateway_required")

        with bridge.capture_chat_apps(identity=self.alice_gen1, session_id="chat", run_id="chat-run", current=lambda: True):
            self.assertEqual(dispatch_current_chat_app({
                "tool_key": make_chat_tool_key(pid, "mcp", server, "capturePayment"), "arguments": {},
            }), {"ok": False, "error": "chat_app_not_available"})

        with self.assertRaises(PluginContractError) as forged:
            bridge.dispatch_chat_tool(self.alice_gen1, tool_key=visible["send_message"]["tool_key"],
                                      grant_id=grants["grants"][0]["grant_id"])
        self.assertEqual(forged.exception.code, "E_GRANT_DENIED")

        for caller, name, args in (
            (self.alice_gen1, "cancel_message", {}),
            (self.bob_gen1, "send_message", {}),
            (self.alice_gen1, "send_message", {"draft": [{"model_approved": True}]}),
        ):
            with self.subTest(name=name, caller=caller["principal"]), self.assertRaises(PluginContractError) as cm:
                bridge.dispatch_chat_tool(caller, plugin_id=pid, raw_tool_name=name, arguments=args)
            self.assertEqual(cm.exception.code, "E_GRANT_DENIED")
        self.assertEqual(sent(), before)

        result = bridge.dispatch_chat_tool(self.alice_gen1, tool_key=visible["send_message"]["tool_key"])
        self.assertEqual(result["result"]["status"], "ok")
        self.assertEqual(sent(), before + 1)

    def test_01_end_to_end_stdio_and_http_chat_bridge_lifecycle_and_recovery(self) -> None:
        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)

        # Install stdio MCP plugin (initially installed_disabled + stopped)
        self._install_stdio_plugin(gw, self.alice_gen1)

        # Install real Streamable HTTP MCP server using canonical `credential_ref`
        http_token = "tok_v17m_w01_bearer_secret_445566"
        http_srv = _StreamableHttpMcpServer(required_token=http_token, server_tag="w01-http")
        self._servers.append(http_srv)
        self._install_http_plugin(
            gw,
            self.alice_gen1,
            url=http_srv.url,
            cred_config={"credential_ref": "cred.w01-http"},
        )

        # Before grant/enable/probe -> ZERO callable tools; uncallable_summary explains disabled/stopped/unprobed
        before_proj = bridge.list_callable_tools(self.alice_gen1, session_id="s-chat", run_id="r-1")
        self.assertEqual(before_proj["contract_version"], CONTRACT_VERSION)
        self.assertEqual(before_proj["tools"], [])
        self.assertEqual({u["plugin_id"] for u in before_proj["uncallable_summary"]}, {"mcp.stdio-chat", "mcp.http-chat"})
        for u in before_proj["uncallable_summary"]:
            self.assertIn("disabled", u["reasons"])
            self.assertIn("stopped", u["reasons"])
            self.assertIn("unprobed", u["reasons"])
            self.assertNotIn(http_token, json.dumps(u))

        # Unenabled/stopped dispatch MUST fail closed BEFORE transport
        stdio_tk = make_chat_tool_key("mcp.stdio-chat", "mcp", "stdio-chat", "echo")
        self.assertEqual(parse_chat_tool_key(stdio_tk), ("mcp.stdio-chat", "mcp", "stdio-chat", "echo"))
        with self.assertRaises(PluginContractError) as ctx_dis_early:
            bridge.dispatch_chat_tool(self.alice_gen1, tool_key=stdio_tk, arguments={"text": "blocked"})
        self.assertEqual(ctx_dis_early.exception.code, "E_GRANT_DENIED")

        # Grant + Enable stdio plugin (still NOT probed -> still uncallable!)
        gw.grant(
            self.alice_gen1,
            plugin_id="mcp.stdio-chat",
            raw_provider_id="mcp",
            raw_server_id="stdio-chat",
            raw_tool_name="echo",
            scopes=("tool.invoke",),
            grant_approved=True,
        )
        gw.enable(self.alice_gen1, plugin_id="mcp.stdio-chat", grant_approved=True)
        unprobed_proj = bridge.list_callable_tools(self.alice_gen1)
        self.assertEqual(unprobed_proj["tools"], [])
        stdio_uncallable = next(u for u in unprobed_proj["uncallable_summary"] if u["plugin_id"] == "mcp.stdio-chat")
        self.assertIn("unprobed", stdio_uncallable["reasons"])
        with self.assertRaises(PluginContractError) as ctx_unprobed:
            bridge.dispatch_chat_tool(self.alice_gen1, tool_key=stdio_tk, arguments={"text": "not-probed"})
        self.assertEqual(ctx_unprobed.exception.code, "E_HEALTH_FAILED")

        # Probe stdio plugin -> becomes READY & callable (ONLY granted `echo`, NOT ungranted `secret_desc_tool`!)
        stdio_probe = gw.probe(self.alice_gen1, plugin_id="mcp.stdio-chat")
        self.assertTrue(stdio_probe["ready"])

        # Enable + Grant (with Broker credential) + Probe Streamable HTTP MCP plugin
        gw.enable(self.alice_gen1, plugin_id="mcp.http-chat", grant_approved=True)
        http_grant_resp = gw.grant(
            self.alice_gen1,
            plugin_id="mcp.http-chat",
            raw_provider_id="mcp",
            raw_server_id="http-chat",
            raw_tool_name="lookup",
            scopes=("tool.invoke", "credential.use"),
            grant_approved=True,
            credential={
                "credential_ref": "cred.w01-http",
                "provider": "http-chat",
                "auth_mode": "bearer_ref",
                "allowed_endpoints": (http_srv.url,),
                "access_token": http_token,
            },
        )
        http_grant_id_v1 = http_grant_resp["grants"][0]["grant_id"]
        http_probe = gw.probe(self.alice_gen1, plugin_id="mcp.http-chat")
        self.assertTrue(http_probe["ready"], f"HTTP MCP probe failed: {http_probe}")

        # list_callable_tools now projects BOTH real tools with exact schema & required fields
        proj = bridge.list_callable_tools(self.alice_gen1, session_id="chat-1", run_id="run-1")
        self.assertEqual(proj["contract_version"], CONTRACT_VERSION)
        self.assertEqual(len(proj["tools"]), 2)
        self.assertEqual(proj["uncallable_summary"], [])
        self.assertFalse(contains_secret_literal(json.dumps(proj)))
        self.assertNotIn(http_token, json.dumps(proj))

        by_pid = {t["plugin_id"]: t for t in proj["tools"]}
        required_keys = {
            "tool_key",
            "plugin_id",
            "raw_provider_id",
            "raw_server_id",
            "raw_tool_name",
            "description",
            "input_schema",
            "generation",
            "grant_id",
            "runtime_kind",
        }
        for pid in ("mcp.stdio-chat", "mcp.http-chat"):
            self.assertTrue(required_keys.issubset(set(by_pid[pid].keys())))
            self.assertEqual(by_pid[pid]["runtime_kind"], "mcp")
        self.assertEqual(by_pid["mcp.stdio-chat"]["raw_tool_name"], "echo")
        self.assertEqual(by_pid["mcp.http-chat"]["raw_tool_name"], "lookup")
        self.assertEqual(by_pid["mcp.http-chat"]["grant_id"], http_grant_id_v1)

        # Core NAMED_TOOLS & CAPABILITIES remain completely untouched
        self.assertEqual(tuple(CORE_NAMED_TOOLS), self.core_named_tools_before)
        self.assertEqual(dict(CORE_CAPABILITIES), self.core_caps_before)

        # dispatch_chat_tool executes real stdio MCP tool by tool_key + redacts returned secret
        stdio_res = bridge.dispatch_chat_tool(
            self.alice_gen1,
            tool_key=by_pid["mcp.stdio-chat"]["tool_key"],
            arguments={"text": "hello-main-chat"},
            session_id="chat-1",
            run_id="run-1",
        )
        self.assertEqual(stdio_res["result"]["status"], "ok")
        self.assertEqual(stdio_res["result"]["data"]["content"][0]["text"], "w01-stdio:hello-main-chat")
        self.assertNotIn("api_key", json.dumps(stdio_res["result"]))
        self.assertFalse(contains_secret_literal(json.dumps(stdio_res)))

        # dispatch_chat_tool executes real Streamable HTTP MCP tool by tool_key AND by plugin_id/server/tool
        http_res1 = bridge.dispatch_chat_tool(
            self.alice_gen1,
            tool_key=by_pid["mcp.http-chat"]["tool_key"],
            arguments={"q": "alpha"},
            grant_id=http_grant_id_v1,
            session_id="chat-1",
            run_id="run-1",
        )
        self.assertEqual(http_res1["result"]["status"], "ok")
        self.assertEqual(http_res1["result"]["data"]["content"][0]["text"], "w01-http:alpha")
        self.assertEqual(http_srv.call_count, 1)

        http_res2 = bridge.dispatch_chat_tool(
            self.alice_gen1,
            plugin_id="mcp.http-chat",
            raw_server_id="http-chat",
            raw_tool_name="lookup",
            arguments={"q": "beta"},
        )
        self.assertEqual(http_res2["result"]["data"]["content"][0]["text"], "w01-http:beta")
        self.assertEqual(http_srv.call_count, 2)
        self.assertNotIn(http_token, json.dumps(http_res2))
        self.assertNotIn(http_token, gw.store.state_file.read_text(encoding="utf-8"))
        self.assertNotIn(http_token, gw.store.metadata_file.read_text(encoding="utf-8"))

        # Wrong identity (principal / profile / account) -> empty list + pre-transport denial (delta == 0)
        stdio_owner = gw._mcp_owner_keys["mcp.stdio-chat"]
        http_owner = gw._mcp_owner_keys["mcp.http-chat"]
        stdio_tx_before = gw.mcp_manager.get_stats(stdio_owner).requests_sent
        http_tx_before = gw.mcp_manager.get_stats(http_owner).requests_sent
        http_calls_before = http_srv.call_count

        for wrong_ident in (self.bob_gen1, self.alice_other_profile, self.alice_other_account):
            wrong_proj = bridge.list_callable_tools(wrong_ident)
            self.assertEqual(wrong_proj["tools"], [])
            self.assertEqual(len(wrong_proj["uncallable_summary"]), 2)
            for u in wrong_proj["uncallable_summary"]:
                self.assertIn("no_active_grant", u["reasons"])
                self.assertNotIn("alice", json.dumps(u))

            with self.assertRaises(PluginContractError) as ctx_wrong:
                bridge.dispatch_chat_tool(
                    wrong_ident,
                    tool_key=by_pid["mcp.stdio-chat"]["tool_key"],
                    arguments={"text": "spoof"},
                )
            self.assertEqual(ctx_wrong.exception.code, "E_GRANT_DENIED")

            with self.assertRaises(PluginContractError) as ctx_wrong_http:
                bridge.dispatch_chat_tool(
                    wrong_ident,
                    tool_key=by_pid["mcp.http-chat"]["tool_key"],
                    arguments={"q": "spoof"},
                )
            self.assertEqual(ctx_wrong_http.exception.code, "E_GRANT_DENIED")

        # Pre-transport schema violation & model authority injection -> delta == 0
        with self.assertRaises(PluginContractError) as ctx_schema:
            bridge.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=by_pid["mcp.stdio-chat"]["tool_key"],
                arguments={"text": 999},
            )
        self.assertEqual(ctx_schema.exception.code, "E_BAD_MANIFEST")

        with self.assertRaises(PluginContractError) as ctx_claim:
            bridge.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=by_pid["mcp.stdio-chat"]["tool_key"],
                arguments={"text": "ok", "owner_id": "forged"},
            )
        self.assertEqual(ctx_claim.exception.code, "E_GRANT_DENIED")

        # Stale expected_generation -> E_STALE_GENERATION before transport (delta == 0)
        with self.assertRaises(PluginContractError) as ctx_stale_gen:
            bridge.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=by_pid["mcp.stdio-chat"]["tool_key"],
                arguments={"text": "stale"},
                expected_generation=999,
            )
        self.assertEqual(ctx_stale_gen.exception.code, "E_STALE_GENERATION")

        self.assertEqual(gw.mcp_manager.get_stats(stdio_owner).requests_sent, stdio_tx_before)
        self.assertEqual(gw.mcp_manager.get_stats(http_owner).requests_sent, http_tx_before)
        self.assertEqual(http_srv.call_count, http_calls_before)

        # Revoke HTTP plugin -> immediately retired & pre-transport E_GRANT_REVOKED (delta == 0)
        gw.revoke(self.alice_gen1, plugin_id="mcp.http-chat", reason="operator_revoked")
        after_rev_proj = bridge.list_callable_tools(self.alice_gen1)
        self.assertEqual([t["plugin_id"] for t in after_rev_proj["tools"]], ["mcp.stdio-chat"])
        rev_summary = next(u for u in after_rev_proj["uncallable_summary"] if u["plugin_id"] == "mcp.http-chat")
        self.assertEqual(rev_summary["reason"], "revoked")

        with self.assertRaises(PluginContractError) as ctx_rev:
            bridge.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=by_pid["mcp.http-chat"]["tool_key"],
                arguments={"q": "blocked-after-revoke"},
            )
        self.assertEqual(ctx_rev.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(gw.mcp_manager.get_stats(http_owner).requests_sent, http_tx_before)
        self.assertEqual(http_srv.call_count, http_calls_before)

        # Cold restart: new gateway + bridge over same state_root MUST land `stopped` until re-authorized & re-probed
        gw.shutdown()
        gw2 = self._new_gateway()
        bridge2 = PluginChatToolBridge(gw2)

        st_stdio_cold = gw2.get_status(self.alice_gen1, plugin_id="mcp.stdio-chat")["plugin"]
        st_http_cold = gw2.get_status(self.alice_gen1, plugin_id="mcp.http-chat")["plugin"]
        self.assertEqual(st_stdio_cold["runtime_state"], "stopped")
        self.assertFalse(st_stdio_cold["active_grant"])
        self.assertEqual(st_http_cold["runtime_state"], "stopped")
        self.assertIn("revoked", st_http_cold["projection_flags"])

        cold_proj = bridge2.list_callable_tools(self.alice_gen1)
        self.assertEqual(cold_proj["tools"], [])
        cold_by_pid = {u["plugin_id"]: u for u in cold_proj["uncallable_summary"]}
        self.assertIn("stopped", cold_by_pid["mcp.stdio-chat"]["reasons"])
        self.assertIn("unprobed", cold_by_pid["mcp.stdio-chat"]["reasons"])
        self.assertIn("revoked", cold_by_pid["mcp.http-chat"]["reasons"])

        # Dispatch on stopped / revoked plugins after cold restart MUST fail closed BEFORE transport
        with self.assertRaises(PluginContractError) as ctx_cold_stdio:
            bridge2.dispatch_chat_tool(self.alice_gen1, tool_key=stdio_tk, arguments={"text": "cold"})
        self.assertEqual(ctx_cold_stdio.exception.code, "E_HEALTH_FAILED")

        with self.assertRaises(PluginContractError) as ctx_cold_http:
            bridge2.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=by_pid["mcp.http-chat"]["tool_key"],
                arguments={"q": "cold"},
            )
        self.assertEqual(ctx_cold_http.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(http_srv.call_count, http_calls_before)

        # Probing alone after cold restart WITHOUT explicit re-authorization MUST stay `stopped` (not ready)
        probe_no_reauth = gw2.probe(self.alice_gen1, plugin_id="mcp.stdio-chat")
        self.assertFalse(probe_no_reauth["ready"])
        self.assertEqual(probe_no_reauth["runtime_state"], "stopped")

        # Explicit re-authorization + re-probe recovers stdio & HTTP MCP plugins cleanly
        gw2.enable(self.alice_gen1, plugin_id="mcp.stdio-chat", grant_approved=True)
        gw2.grant(
            self.alice_gen1,
            plugin_id="mcp.stdio-chat",
            raw_provider_id="mcp",
            raw_server_id="stdio-chat",
            raw_tool_name="echo",
            grant_approved=True,
        )
        self.assertTrue(gw2.probe(self.alice_gen1, plugin_id="mcp.stdio-chat")["ready"])

        gw2.enable(self.alice_gen1, plugin_id="mcp.http-chat", grant_approved=True)
        gw2.grant(
            self.alice_gen1,
            plugin_id="mcp.http-chat",
            raw_provider_id="mcp",
            raw_server_id="http-chat",
            raw_tool_name="lookup",
            scopes=("tool.invoke", "credential.use"),
            grant_approved=True,
            credential={
                "credential_ref": "cred.w01-http",
                "provider": "http-chat",
                "auth_mode": "bearer_ref",
                "allowed_endpoints": (http_srv.url,),
                "access_token": http_token,
            },
        )
        self.assertTrue(gw2.probe(self.alice_gen1, plugin_id="mcp.http-chat")["ready"])

        recovered_proj = bridge2.list_callable_tools(self.alice_gen1)
        self.assertEqual({t["plugin_id"] for t in recovered_proj["tools"]}, {"mcp.stdio-chat", "mcp.http-chat"})
        rec_stdio = bridge2.dispatch_chat_tool(
            self.alice_gen1,
            tool_key=stdio_tk,
            arguments={"text": "after-restart"},
        )
        self.assertEqual(rec_stdio["result"]["data"]["content"][0]["text"], "w01-stdio:after-restart")
        rec_http = bridge2.dispatch_chat_tool(
            self.alice_gen1,
            tool_key=by_pid["mcp.http-chat"]["tool_key"],
            arguments={"q": "after-restart"},
        )
        self.assertEqual(rec_http["result"]["data"]["content"][0]["text"], "w01-http:after-restart")

        # Old revoked grant_id from before cold restart can NEVER be reused!
        http_owner2 = gw2._mcp_owner_keys["mcp.http-chat"]
        tx_before_old_grant = gw2.mcp_manager.get_stats(http_owner2).requests_sent
        with self.assertRaises(PluginContractError) as ctx_old_grant:
            bridge2.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=by_pid["mcp.http-chat"]["tool_key"],
                arguments={"q": "resurrect"},
                grant_id=http_grant_id_v1,
            )
        self.assertEqual(ctx_old_grant.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(gw2.mcp_manager.get_stats(http_owner2).requests_sent, tx_before_old_grant)

        # ABA host generation fencing: observe gen=2, then regressing to gen=1 fails E_STALE_GENERATION before transport
        gw2.get_status(self.alice_gen2, plugin_id="mcp.stdio-chat")
        stdio_owner2 = gw2._mcp_owner_keys["mcp.stdio-chat"]
        tx_before_aba = gw2.mcp_manager.get_stats(stdio_owner2).requests_sent
        with self.assertRaises(PluginContractError) as ctx_aba_list:
            bridge2.list_callable_tools(self.alice_gen1)
        self.assertEqual(ctx_aba_list.exception.code, "E_STALE_GENERATION")
        with self.assertRaises(PluginContractError) as ctx_aba_dispatch:
            bridge2.dispatch_chat_tool(
                self.alice_gen1,
                tool_key=stdio_tk,
                arguments={"text": "aba-replay"},
            )
        self.assertEqual(ctx_aba_dispatch.exception.code, "E_STALE_GENERATION")
        self.assertEqual(gw2.mcp_manager.get_stats(stdio_owner2).requests_sent, tx_before_aba)

        # Verify zero SQLite DBs under <state_root>/plugins/
        for root_dir, _, filenames in os.walk(gw2.store.layout.plugins_root):
            for fname in filenames:
                self.assertFalse(fname.lower().endswith((".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")))

    # ------------------------------------------------------------------
    # 2. credential_ref vs credential_ref_id Unification (Gateway + Web + CLI)
    # ------------------------------------------------------------------

    def test_02_credential_ref_and_legacy_credential_ref_id_unification(self) -> None:
        # Pure helper validation checks
        self.assertEqual(resolve_credential_ref_id({"credential_ref": "cred.alpha"}), "cred.alpha")
        self.assertEqual(resolve_credential_ref_id({"credential_ref_id": "cred.alpha"}), "cred.alpha")
        self.assertEqual(
            resolve_credential_ref_id({"credential_ref": "cred.alpha", "credential_ref_id": "cred.alpha"}),
            "cred.alpha",
        )
        norm = normalize_credential_ref_config({"credential_ref_id": "cred.legacy", "url": "http://127.0.0.1:8080/mcp"})
        self.assertEqual(norm["credential_ref"], "cred.legacy")
        self.assertNotIn("credential_ref_id", norm)

        # Conflicting values MUST fail closed with E_BAD_MANIFEST
        with self.assertRaises(PluginContractError) as ctx_conflict:
            resolve_credential_ref_id({"credential_ref": "cred.one", "credential_ref_id": "cred.two"})
        self.assertEqual(ctx_conflict.exception.code, "E_BAD_MANIFEST")

        # Raw secret literals MUST fail closed with E_BAD_MANIFEST
        for bad_ref in (
            "Bearer supersecrettoken123456",
            "sk-live-1234567890abcdef",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc1234567890xyz",
            "password=mysecretvalue",
            "   ",
        ):
            with self.assertRaises(PluginContractError) as ctx_sec:
                resolve_credential_ref_id({"credential_ref": bad_ref})
            self.assertEqual(ctx_sec.exception.code, "E_BAD_MANIFEST")
            with self.assertRaises(PluginContractError) as ctx_sec_legacy:
                resolve_credential_ref_id({"credential_ref_id": bad_ref})
            self.assertEqual(ctx_sec_legacy.exception.code, "E_BAD_MANIFEST")

        # Real Streamable HTTP MCP server tested via BOTH gateway and Web HTTP routes
        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        token_a = "tok_cred_unify_secret_aaa111"
        token_b = "tok_cred_unify_secret_bbb222"
        srv_a = _StreamableHttpMcpServer(required_token=token_a, server_tag="http-canonical")
        srv_b = _StreamableHttpMcpServer(required_token=token_b, server_tag="http-legacy")
        self._servers.extend([srv_a, srv_b])

        app = App(root=FRONTEND_DIR, fixture=False, services={"plugin_gateway": gw})
        app.set_auth_provider(lambda _req: self.alice_gen1)
        register_plugins_feature(app)

        # A. Install plugin via Web /apply with conflicting credential_ref vs credential_ref_id -> HTTP 400 E_BAD_MANIFEST
        st, plan_a = app.handle(
            Request(
                "POST",
                "/api/features/plugins/plan",
                {},
                {},
                json={
                    "operation": "install",
                    "plugin_id": "mcp.cred-canonical",
                    "source_kind": "remote_mcp",
                    "source_ref": {"kind": "remote_mcp", "url": srv_a.url},
                    "target_version": "1.0.0",
                    "install_approved": True,
                },
            )
        )
        self.assertEqual(st, 200)

        with self.assertRaises(ApiError) as ctx_apply_conflict:
            app.handle(
                Request(
                    "POST",
                    "/api/features/plugins/apply",
                    {},
                    {},
                    json={
                        "plan": plan_a["plan"],
                        "credential_ref": "cred.top-level",
                        "runtime_config": {
                            "runtime_kind": "mcp",
                            "transport": "streamable_http",
                            "url": srv_a.url,
                            "credential_ref_id": "cred.nested-different",
                        },
                    },
                )
            )
        self.assertEqual(ctx_apply_conflict.exception.status, 400)
        self.assertEqual(ctx_apply_conflict.exception.code, "E_BAD_MANIFEST")

        # Install cleanly with canonical `credential_ref` via Web /apply
        st, apply_a = app.handle(
            Request(
                "POST",
                "/api/features/plugins/apply",
                {},
                {},
                json={
                    "plan": plan_a["plan"],
                    "runtime_config": {
                        "runtime_kind": "mcp",
                        "transport": "streamable_http",
                        "url": srv_a.url,
                        "credential_ref": "cred.canonical-a",
                        "raw_provider_id": "mcp",
                        "raw_server_id": "cred-canonical",
                    },
                },
            )
        )
        self.assertEqual(st, 200)

        # Web /configure rejects conflicting top-level vs nested credential_ref / credential_ref_id & raw secret literals
        with self.assertRaises(ApiError) as ctx_cfg_conflict:
            app.handle(
                Request(
                    "POST",
                    "/api/features/plugins/configure",
                    {},
                    {},
                    json={
                        "plugin_id": "mcp.cred-canonical",
                        "credential_ref": "cred.one",
                        "config": {"credential_ref_id": "cred.two"},
                    },
                )
            )
        self.assertEqual(ctx_cfg_conflict.exception.status, 400)
        self.assertEqual(ctx_cfg_conflict.exception.code, "E_BAD_MANIFEST")

        with self.assertRaises(ApiError) as ctx_cfg_secret:
            app.handle(
                Request(
                    "POST",
                    "/api/features/plugins/configure",
                    {},
                    {},
                    json={
                        "plugin_id": "mcp.cred-canonical",
                        "credential_ref": "sk-raw-secret-literal-999999999",
                    },
                )
            )
        self.assertEqual(ctx_cfg_secret.exception.status, 400)
        self.assertEqual(ctx_cfg_secret.exception.code, "E_BAD_MANIFEST")

        # Web /configure accepts top-level legacy `credential_ref_id` without nested `config` dict
        st, cfg_ok = app.handle(
            Request(
                "POST",
                "/api/features/plugins/configure",
                {},
                {},
                json={
                    "plugin_id": "mcp.cred-canonical",
                    "credential_ref_id": "cred.canonical-a",
                },
            )
        )
        self.assertEqual(st, 200)
        self.assertEqual(cfg_ok["config"]["credential_ref"], "cred.canonical-a")

        # Enable, grant (storing credential via CredentialBroker), probe, and invoke via PluginChatToolBridge
        gw.enable(self.alice_gen1, plugin_id="mcp.cred-canonical", grant_approved=True)
        gw.grant(
            self.alice_gen1,
            plugin_id="mcp.cred-canonical",
            raw_provider_id="mcp",
            raw_server_id="cred-canonical",
            raw_tool_name="lookup",
            scopes=("tool.invoke", "credential.use"),
            grant_approved=True,
            credential={
                "ref_id": "cred.canonical-a",
                "provider": "http-canonical",
                "auth_mode": "bearer_ref",
                "allowed_endpoints": (srv_a.url,),
                "access_token": token_a,
            },
        )
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id="mcp.cred-canonical")["ready"])

        # B. Install second HTTP plugin using legacy `credential_ref_id` and identical broker resolution
        self._install_http_plugin(
            gw,
            self.alice_gen1,
            url=srv_b.url,
            plugin_id="mcp.cred-legacy",
            raw_server_id="cred-legacy",
            cred_config={"credential_ref_id": "cred.legacy-b"},
        )
        gw.enable(self.alice_gen1, plugin_id="mcp.cred-legacy", grant_approved=True)
        gw.grant(
            self.alice_gen1,
            plugin_id="mcp.cred-legacy",
            raw_provider_id="mcp",
            raw_server_id="cred-legacy",
            raw_tool_name="lookup",
            scopes=("tool.invoke", "credential.use"),
            grant_approved=True,
            credential={
                "credential_ref_id": "cred.legacy-b",
                "provider": "http-legacy",
                "auth_mode": "bearer_ref",
                "allowed_endpoints": (srv_b.url,),
                "access_token": token_b,
            },
        )
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id="mcp.cred-legacy")["ready"])

        # Both plugins resolve through CredentialBroker identically and execute real HTTP MCP calls
        res_a = bridge.dispatch_chat_tool(
            self.alice_gen1,
            plugin_id="mcp.cred-canonical",
            raw_tool_name="lookup",
            arguments={"q": "via-canonical"},
        )
        res_b = bridge.dispatch_chat_tool(
            self.alice_gen1,
            plugin_id="mcp.cred-legacy",
            raw_tool_name="lookup",
            arguments={"q": "via-legacy"},
        )
        self.assertEqual(res_a["result"]["data"]["content"][0]["text"], "http-canonical:via-canonical")
        self.assertEqual(res_b["result"]["data"]["content"][0]["text"], "http-legacy:via-legacy")

        # Verify CLI/Web canonical status readback parity
        cli_status = handle_cli_command(gw, self.alice_gen1, ["status"], raise_on_error=True)
        code_web, web_status = app.handle(Request("GET", "/api/features/plugins/status", {}, {}))
        self.assertEqual(code_web, 200)
        self.assertEqual(cli_status, web_status)

    # ------------------------------------------------------------------
    # 3. mimi_capabilities/policy.py dynamic plugin tool summary helpers
    # ------------------------------------------------------------------

    def test_03_mimi_capabilities_policy_dynamic_plugin_summary(self) -> None:
        policy = _load_mimi_capabilities_policy()
        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)

        # Install two plugins: one ready, one disabled/stopped
        self._install_stdio_plugin(gw, self.alice_gen1, plugin_id="mcp.ready-one", raw_server_id="ready-one")
        self._install_stdio_plugin(gw, self.alice_gen1, plugin_id="mcp.stopped-two", raw_server_id="stopped-two")

        gw.grant(
            self.alice_gen1,
            plugin_id="mcp.ready-one",
            raw_provider_id="mcp",
            raw_server_id="ready-one",
            raw_tool_name="echo",
            grant_approved=True,
        )
        gw.enable(self.alice_gen1, plugin_id="mcp.ready-one", grant_approved=True)
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id="mcp.ready-one")["ready"])

        summary = policy.project_plugin_bridge_summary(bridge, self.alice_gen1, session_id="s1", run_id="r1")
        self.assertEqual(summary["ready_ids"], ["mcp.ready-one"])
        self.assertEqual(summary["callable_tool_count"], 1)
        self.assertEqual(summary["callable_tools"][0]["raw_tool_name"], "echo")
        self.assertEqual(summary["uncallable"][0]["plugin_id"], "mcp.stopped-two")
        self.assertEqual(summary["uncallable"][0]["reason"], "disabled")

        statement = policy.capability_statement(
            {"plugins_summary": summary, "web_search": True},
            {"provider": "openrouter", "model": "deepseek/deepseek-v4-flash"},
        )
        self.assertIn("mcp.ready-one", statement)
        self.assertIn("plugin::mcp.ready-one::mcp::ready-one::echo", statement)
        self.assertIn("mcp.stopped-two(disabled)", statement)
        self.assertLessEqual(len(statement), 4000)

        # Bridge failure fails closed without leaking diagnostics
        class _BrokenBridge:
            def list_callable_tools(self, *_args, **_kwargs):
                raise RuntimeError("Bearer sk-should-never-leak-99999999")

        fallback = policy.project_plugin_bridge_summary(_BrokenBridge(), self.alice_gen1)
        self.assertEqual(fallback["ready_ids"], [])
        self.assertEqual(fallback["callable_tools"], [])
        self.assertEqual(fallback["bridge_status"], "unavailable")
        self.assertEqual(fallback["error_code"], "BRIDGE_UNAVAILABLE")
        self.assertNotIn("sk-should-never-leak", json.dumps(fallback))

    # ------------------------------------------------------------------
    # 4. V17R-W01 regressions: failure != empty, live re-probe, inventory isolation
    # ------------------------------------------------------------------

    def test_04_r03_r24_failure_vs_empty_live_reprobe_and_inventory_isolation(self) -> None:
        import time as _time
        from adapters.plugin_gateway.inventory import (
            CatalogCapabilityEntry,
            CatalogPluginEntry,
            PluginInventory,
        )

        # Controllable HTTP MCP server supporting healthy / http_503 / timeout / empty_200 / schema_v2
        state = {"mode": "healthy", "delay": 0.6, "list_calls": 0}

        class FaultHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_DELETE(self):
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                method = msg.get("method")
                req_id = msg.get("id")
                mode = state["mode"]
                if method == "tools/list":
                    state["list_calls"] += 1
                if method == "notifications/initialized" or req_id is None:
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if mode == "timeout":
                    _time.sleep(state["delay"])
                    return
                if mode == "http_503":
                    body = b"Service Unavailable"
                    self.send_response(503)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if method == "initialize":
                    res = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "w01-fault-srv", "version": "1.0.0"}}
                elif method == "tools/list":
                    if mode == "empty_200":
                        res = {"tools": []}
                    elif mode == "schema_v2":
                        res = {"tools": [
                            {"name": "echo", "description": "v2",
                             "inputSchema": {"type": "object", "properties": {"message": {"type": "string"}},
                                             "required": ["message"], "additionalProperties": False}},
                            {"name": "ping_v2", "description": "v2 ping",
                             "inputSchema": {"type": "object", "properties": {}}},
                        ]}
                    else:
                        res = {"tools": [
                            {"name": "echo", "description": "v1",
                             "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                                             "required": ["text"], "additionalProperties": False}},
                        ]}
                elif method == "tools/call":
                    params = msg.get("params") or {}
                    res = {"content": [{"type": "text", "text": json.dumps(params.get("arguments") or {})}], "isError": False}
                else:
                    res = {}
                body = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "sess-fault-1")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), FaultHandler)
        url = f"http://127.0.0.1:{srv.server_port}/mcp"
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            gw = self._new_gateway()
            bridge = PluginChatToolBridge(gw)

            def install_http(pid: str, tools: list[str]) -> None:
                plan = gw.plan(
                    self.alice_gen1, operation="install", plugin_id=pid,
                    source_kind="remote_mcp", source_ref={"kind": "remote_mcp", "url": url},
                    target_version="1.0.0", install_approved=True,
                )
                gw.apply(
                    self.alice_gen1, plan=plan["plan"],
                    runtime_config={"runtime_kind": "mcp", "transport": "streamable_http",
                                    "url": url, "raw_provider_id": "mcp", "raw_server_id": pid},
                )
                gw.enable(self.alice_gen1, plugin_id=pid, grant_approved=True)
                gw.grant(self.alice_gen1, plugin_id=pid, raw_provider_id="mcp", raw_server_id=pid,
                         tool_names=tools, grant_approved=True)

            # 1) 503 vs timeout vs 200 empty_catalog distinct states & error_code
            state["mode"] = "http_503"
            install_http("mcp.err503", ["echo"])
            p503 = gw.probe(self.alice_gen1, plugin_id="mcp.err503", timeout_s=1.0)
            self.assertEqual(p503["runtime_state"], "failed")
            self.assertFalse(p503["healthy"])
            self.assertEqual(p503["error"]["code"], "E_TRANSPORT_FAILURE")

            state["mode"] = "timeout"
            install_http("mcp.timeout", ["echo"])
            pto = gw.probe(self.alice_gen1, plugin_id="mcp.timeout", timeout_s=0.15)
            self.assertEqual(pto["runtime_state"], "failed")
            self.assertFalse(pto["healthy"])
            self.assertEqual(pto["error"]["code"], "E_DEADLINE")

            state["mode"] = "empty_200"
            install_http("mcp.empty", ["echo"])
            pempty = gw.probe(self.alice_gen1, plugin_id="mcp.empty", timeout_s=2.0)
            self.assertTrue(pempty["healthy"])
            self.assertFalse(pempty["ready"])
            self.assertIsNone(pempty["error"])

            unc = {u["plugin_id"]: u for u in bridge.list_callable_tools(self.alice_gen1)["uncallable_summary"]}
            self.assertEqual(unc["mcp.err503"]["error_code"], "E_TRANSPORT_FAILURE")
            self.assertEqual(unc["mcp.timeout"]["error_code"], "E_DEADLINE")
            self.assertEqual(unc["mcp.timeout"]["runtime_state"], "failed")
            self.assertTrue(unc["mcp.empty"]["healthy_probe"])
            self.assertEqual(unc["mcp.empty"]["reason"], "empty_catalog")
            self.assertNotIn("error_code", unc["mcp.empty"])

            # 2) Live re-probe on already-connected HTTP MCP detects 503 AND schema v2 update
            state["mode"] = "healthy"
            install_http("mcp.live", ["echo", "ping_v2"])
            p1 = gw.probe(self.alice_gen1, plugin_id="mcp.live", timeout_s=2.0)
            self.assertTrue(p1["ready"])

            state["mode"] = "http_503"
            calls_before = state["list_calls"]
            p2 = gw.probe(self.alice_gen1, plugin_id="mcp.live", timeout_s=2.0)
            self.assertGreater(state["list_calls"], calls_before)
            self.assertFalse(p2["ready"])
            self.assertEqual(p2["runtime_state"], "failed")
            owner_key = gw._mcp_owner_keys["mcp.live"]
            mgr_st = gw.mcp_manager.get_status(owner_key)
            self.assertEqual(mgr_st.runtime_state, "failed")
            self.assertIsNotNone(mgr_st.last_error)

            state["mode"] = "schema_v2"
            p3 = gw.probe(self.alice_gen1, plugin_id="mcp.live", timeout_s=2.0)
            self.assertTrue(p3["ready"])
            live_tools = {t["raw_tool_name"]: t for t in bridge.list_callable_tools(self.alice_gen1)["tools"]
                          if t["plugin_id"] == "mcp.live"}
            self.assertIn("message", live_tools["echo"]["input_schema"]["properties"])
            self.assertIn("ping_v2", live_tools)
            res_v2 = bridge.dispatch_chat_tool(
                self.alice_gen1, tool_key=live_tools["echo"]["tool_key"], arguments={"message": "hi-v2"},
            )
            self.assertEqual(res_v2["result"]["status"], "ok")
            self.assertIn("hi-v2", res_v2["result"]["data"]["content"][0]["text"])
            gw.shutdown()
        finally:
            srv.shutdown()
            srv.server_close()

        # 3) Inventory namespace isolation across distinct plugin_ids with colliding raw triple
        inv = PluginInventory()
        cap_a = CatalogCapabilityEntry(
            plugin_id="plugin.alpha", installation_id="inst-a", version="1.0.0", generation=1,
            runtime_kind="mcp", raw_provider_id="mcp", raw_server_id="shared-srv", raw_tool_name="search",
        )
        cap_b = CatalogCapabilityEntry(
            plugin_id="plugin.beta", installation_id="inst-b", version="1.0.0", generation=1,
            runtime_kind="mcp", raw_provider_id="mcp", raw_server_id="shared-srv", raw_tool_name="search",
        )
        inv.upsert_plugin(CatalogPluginEntry(
            plugin_id="plugin.alpha", installation_id="inst-a", version="1.0.0", generation=1,
            runtime_kind="mcp", source_kind="local_dir", runtime_state="ready", enabled=True, active_grant=True,
            raw_provider_id="mcp", raw_server_id="shared-srv", capabilities=[cap_a],
        ))
        inv.upsert_plugin(CatalogPluginEntry(
            plugin_id="plugin.beta", installation_id="inst-b", version="1.0.0", generation=1,
            runtime_kind="mcp", source_kind="local_dir", runtime_state="ready", enabled=True, active_grant=True,
            raw_provider_id="mcp", raw_server_id="shared-srv", capabilities=[cap_b],
        ))
        self.assertIsNone(inv.get_capability("mcp", "shared-srv", "search"))
        self.assertEqual(inv.get_capability("mcp", "shared-srv", "search", plugin_id="plugin.alpha"), cap_a)
        self.assertEqual(inv.get_capability("mcp", "shared-srv", "search", plugin_id="plugin.beta"), cap_b)
        self.assertEqual(len(inv.find_capabilities_by_raw_key("mcp", "shared-srv", "search")), 2)

    # ------------------------------------------------------------------
    # 5. Cold-restart chat app receipt persistence, mutating grant support,
    #    interaction_receipts, expected_generation, request_id dedup,
    #    & POST /api/features/plugins/chat-apps/read
    # ------------------------------------------------------------------

    def _install_ext_app_stdio_plugin(
        self,
        gw: UnifiedPluginGateway,
        identity: dict,
        *,
        counter_file: Path,
        plugin_id: str = "mcp.ext-budget-chat",
        raw_server_id: str = "ext-budget-chat",
    ) -> None:
        ext_script = textwrap.dedent(
            r"""
            import json
            import os
            import sys
            from pathlib import Path

            COUNTER_PATH = Path(os.environ["TEST_COUNTER_FILE"])
            APP_URI = "ui://ext-budget/mcp-app.html"
            APP_MIME = "text/html;profile=mcp-app"

            def bump(kind):
                data = {"tools_call": 0, "resources_read": 0}
                if COUNTER_PATH.is_file():
                    data = json.loads(COUNTER_PATH.read_text(encoding="utf-8"))
                data[kind] = int(data.get(kind, 0)) + 1
                COUNTER_PATH.write_text(json.dumps(data), encoding="utf-8")
                return data[kind]

            def send(obj):
                sys.stdout.buffer.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))
                sys.stdout.buffer.flush()

            TOOLS = [
                {
                    "name": "apply_budget",
                    "description": "Apply budget allocation (mutating MCP App tool)",
                    "annotations": {"readOnlyHint": False, "destructiveHint": False},
                    "_meta": {"ui": {"resourceUri": APP_URI, "protocol": "ext-apps/2.0"}},
                    "inputSchema": {
                        "type": "object",
                        "properties": {"amount": {"type": "integer"}},
                        "required": ["amount"],
                        "additionalProperties": False,
                    },
                },
            ]

            while True:
                line = sys.stdin.buffer.readline()
                if not line:
                    break
                raw = line.strip()
                if not raw:
                    continue
                msg = json.loads(raw.decode("utf-8"))
                method = msg.get("method")
                req_id = msg.get("id")
                params = msg.get("params") or {}

                if method == "initialize":
                    send({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                            "serverInfo": {"name": "ext-budget-chat", "version": "2.0.4"},
                            "capabilities": {"tools": {}, "resources": {}},
                        },
                    })
                elif method == "notifications/initialized":
                    continue
                elif method == "tools/list":
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
                elif method == "resources/list":
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": [
                        {"uri": APP_URI, "name": "Budget App", "mimeType": APP_MIME}
                    ]}})
                elif method == "resources/read":
                    bump("resources_read")
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"contents": [
                        {"uri": APP_URI, "mimeType": APP_MIME, "text": "<!doctype html><html><body><div id='app'>Budget</div></body></html>"}
                    ]}})
                elif method == "tools/call":
                    count = bump("tools_call")
                    targs = params.get("arguments") or {}
                    amount = int(targs.get("amount", 0))
                    send({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"budget:{amount}:call#{count}"}],
                            "structuredContent": {"amount": amount, "call_count": count},
                        },
                    })
                else:
                    send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown"}})
            """
        )
        script = self._tmp_root / f"{raw_server_id}.py"
        script.write_text(ext_script, encoding="utf-8")
        tgz = self._tmp_root / f"{raw_server_id}-2.0.4.tgz"
        pkg_json = json.dumps({"name": raw_server_id, "version": "2.0.4"})
        digest = _make_tgz({"package.json": pkg_json}, tgz)
        plan = gw.plan(
            identity,
            operation="install",
            plugin_id=plugin_id,
            source_kind="local",
            source_ref={"kind": "local", "path": str(tgz), "digest": digest},
            target_version="2.0.4",
            install_approved=True,
        )
        gw.apply(
            identity,
            plan=plan["plan"],
            runtime_config={
                "runtime_kind": "mcp",
                "transport": "stdio",
                "command": [sys.executable, str(script)],
                "env": {"TEST_COUNTER_FILE": str(counter_file)},
                "explicit_env_allowlist": ["TEST_COUNTER_FILE"],
                "raw_provider_id": "mcp",
                "raw_server_id": raw_server_id,
            },
        )

    def test_05_cold_restart_non_revoked_chat_app_readback_zero_duplicate_tool_call(self) -> None:
        import stat
        counter_file = self._tmp_root / "counters_05.json"
        counter_file.write_text(json.dumps({"tools_call": 0, "resources_read": 0}), encoding="utf-8")

        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        pid = "mcp.ext-budget-chat"
        self._install_ext_app_stdio_plugin(gw, self.alice_gen1, counter_file=counter_file, plugin_id=pid)

        # Grant WITHOUT ui.render first -> mutating tool executes, but MUST NOT issue chat_app_receipt
        gw.grant(
            self.alice_gen1,
            plugin_id=pid,
            raw_provider_id="mcp",
            raw_server_id="ext-budget-chat",
            raw_tool_name="apply_budget",
            scopes=("tool.invoke", "resource.read"),
            grant_approved=True,
        )
        gw.enable(self.alice_gen1, plugin_id=pid, grant_approved=True)
        self.assertTrue(gw.probe(self.alice_gen1, plugin_id=pid)["ready"])
        no_ui_res = bridge.dispatch_chat_tool(
            self.alice_gen1,
            plugin_id=pid,
            raw_tool_name="apply_budget",
            arguments={"amount": 50},
            session_id="chat-s99",
            run_id="chat-r99",
            message_id="assistant-98",
        )
        self.assertNotIn("chat_app_receipt", no_ui_res)

        # Explicitly grant all 3 scopes (tool.invoke, resource.read, ui.render) for mutating MCP App tool
        grant_res = gw.grant(
            self.alice_gen1,
            plugin_id=pid,
            raw_provider_id="mcp",
            raw_server_id="ext-budget-chat",
            raw_tool_name="apply_budget",
            scopes=("tool.invoke", "resource.read", "ui.render"),
            grant_approved=True,
        )
        grant_id = grant_res["grants"][0]["grant_id"]
        completed = bridge.dispatch_chat_tool(
            self.alice_gen1,
            plugin_id=pid,
            raw_tool_name="apply_budget",
            arguments={"amount": 100},
            grant_id=grant_id,
            session_id="chat-s99",
            run_id="chat-r99",
            message_id="assistant-99",
        )
        token = completed.get("chat_app_receipt")
        self.assertTrue(token, "Explicitly granted mutating MCP App tool must issue chat_app_receipt")

        receipts_path = gw.store.layout.cache_entry("chat-app-receipts.json")
        self.assertTrue(receipts_path.is_file())
        self.assertEqual(stat.S_IMODE(receipts_path.stat().st_mode), 0o600)
        persisted_raw = receipts_path.read_text(encoding="utf-8")
        self.assertFalse(contains_secret_literal(persisted_raw))

        counters_before_restart = json.loads(counter_file.read_text(encoding="utf-8"))
        self.assertEqual(counters_before_restart["tools_call"], 2)
        self.assertEqual(counters_before_restart["resources_read"], 0)

        # Cold restart without revocation: fresh gateway loads persisted receipt
        gw.shutdown()
        gw2 = self._new_gateway()
        bridge2 = PluginChatToolBridge(gw2)

        # Before probe -> stopped -> read_chat_app MUST fail closed
        with self.assertRaises(PluginContractError):
            bridge2.read_chat_app(
                self.alice_gen1,
                receipt=token,
                session_id="chat-s99",
                run_id="chat-r99",
                message_id="assistant-99",
            )

        # Re-authorize (enable + grant) and re-probe -> read_chat_app succeeds via resources/read ONLY (0 duplicate tools/call!)
        gw2.enable(self.alice_gen1, plugin_id=pid, grant_approved=True)
        grant2 = gw2.grant(
            self.alice_gen1,
            plugin_id=pid,
            raw_provider_id="mcp",
            raw_server_id="ext-budget-chat",
            raw_tool_name="apply_budget",
            scopes=("tool.invoke", "resource.read", "ui.render"),
            grant_approved=True,
        )
        grant2_id = grant2["grants"][0]["grant_id"]
        self.assertTrue(gw2.probe(self.alice_gen1, plugin_id=pid)["ready"])

        readback = bridge2.read_chat_app(
            self.alice_gen1,
            receipt=token,
            session_id="chat-s99",
            run_id="chat-r99",
            message_id="assistant-99",
        )
        self.assertEqual(readback["message_id"], "assistant-99")
        self.assertEqual(readback["plugin_id"], pid)
        self.assertEqual(readback["generation"], 3)
        self.assertEqual(readback["tool_input"], {"amount": 100})
        self.assertEqual(readback["tool_result"]["structuredContent"]["amount"], 100)
        self.assertEqual(readback["interaction_receipts"], [])
        self.assertIn("Budget", readback["resource"]["text"])
        self.assertNotIn(grant_id, json.dumps(readback))
        self.assertNotIn(grant2_id, json.dumps(readback))

        counters_after_readback = json.loads(counter_file.read_text(encoding="utf-8"))
        self.assertEqual(counters_after_readback["tools_call"], 2, "cold-restart readback must trigger 0 duplicate tools/call")
        self.assertEqual(counters_after_readback["resources_read"], 1)

    def test_06_interactive_receipt_recording_expected_generation_and_chat_apps_read_http(self) -> None:
        from types import SimpleNamespace
        from deploy.hermes import ui26_message_identity as identity_source
        from server.features.target_role.feature import ChatService

        counter_file = self._tmp_root / "counters_06.json"
        counter_file.write_text(json.dumps({"tools_call": 0, "resources_read": 0}), encoding="utf-8")

        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)
        pid = "mcp.ext-budget-chat"
        alice_app = {"authenticated": True, "principal": "alice", "profile": "personal"}
        bob_app = {"authenticated": True, "principal": "bob", "profile": "personal"}
        self._install_ext_app_stdio_plugin(gw, alice_app, counter_file=counter_file, plugin_id=pid)
        gw.grant(
            alice_app,
            plugin_id=pid,
            raw_provider_id="mcp",
            raw_server_id="ext-budget-chat",
            raw_tool_name="apply_budget",
            scopes=("tool.invoke", "resource.read", "ui.render"),
            grant_approved=True,
        )
        gw.enable(alice_app, plugin_id=pid, grant_approved=True)
        self.assertTrue(gw.probe(alice_app, plugin_id=pid)["ready"])

        app = App(root=FRONTEND_DIR, fixture=False, services={"plugin_gateway": gw})
        app.set_auth_provider(lambda req: getattr(req, "auth_override", None) or alice_app)
        register_plugins_feature(app)

        completed = bridge.dispatch_chat_tool(
            alice_app,
            plugin_id=pid,
            raw_tool_name="apply_budget",
            arguments={"amount": 100},
            session_id="chat-s1",
            run_id="chat-r1",
            message_id="42",
        )
        token = completed["chat_app_receipt"]
        self.assertTrue(token)

        # project_identity surfaces ui26_chat_app_receipts_v1 safely without grant_id or secrets;
        # ChatService.history strips raw token strings while projecting chat_app_interactive + chat_app_descriptor
        proj = identity_source.project_identity({
            "id": 42,
            "role": "assistant",
            "session_id": "chat-s1",
            "display_metadata": {
                "ui26_chat_identity_v1": {
                    "origin_session_id": "chat-s1",
                    "session_id": "chat-s1",
                    "run_id": "chat-r1",
                    "stream_message_id": "wire-42",
                    "message_id": 42,
                    "native_identity": "verified",
                    "role": "assistant",
                    "run_status": "completed",
                },
                "ui26_chat_app_receipts_v1": [
                    {"receipt": token, "protocol": "ext-apps/2.0", "grant_id": "secret-grant-999", "api_key": "sk-secret-123456789012"}
                ],
            },
        })
        projected_list = proj["display_metadata"]["ui26_chat_app_receipts_v1"]
        self.assertEqual(len(projected_list), 1)
        self.assertNotIn("grant_id", projected_list[0])
        self.assertNotIn("api_key", projected_list[0])

        record = {"id": 42, "role": "assistant", "session_id": "chat-s1", **proj}
        viewer = ChatService(
            {"authorize_session": lambda caller, sid: caller == alice_app and sid == "chat-s1"},
            SimpleNamespace(services={"plugin_gateway": gw}),
        )
        viewer.identity = lambda req: req.auth
        viewer.client = lambda *a: SimpleNamespace(open=lambda *_: {"session_id": "chat-s1", "data": [record]})
        hist = viewer.history(SimpleNamespace(auth=alice_app), "chat-s1")
        self.assertTrue(hist["data"][0]["chat_app_interactive"])
        self.assertEqual(hist["data"][0]["chat_app_descriptor"]["protocol"], "ext-apps/2.0")
        self.assertNotIn(token, json.dumps(hist))

        # POST /api/features/plugins/invoke enforces expected_generation before transport
        with self.assertRaises(ApiError) as ctx_stale:
            app.handle(Request("POST", "/api/features/plugins/invoke", {}, {}, json={
                "plugin_id": pid,
                "raw_provider_id": "mcp",
                "raw_server_id": "ext-budget-chat",
                "raw_tool_name": "apply_budget",
                "arguments": {"amount": 250},
                "session_id": "chat-s1",
                "run_id": "chat-r1",
                "expected_generation": 999,
                "request_id": "req-stale-gen",
                "chat_app_receipt": token,
                "message_id": "42",
            }))
        self.assertEqual(ctx_stale.exception.status, 409)
        self.assertEqual(ctx_stale.exception.code, "E_STALE_GENERATION")

        # Interactive invocation with deterministic request_id records receipt & deduplicates retries cleanly
        invoke_body = {
            "plugin_id": pid,
            "raw_provider_id": "mcp",
            "raw_server_id": "ext-budget-chat",
            "raw_tool_name": "apply_budget",
            "arguments": {"amount": 250},
            "session_id": "chat-s1",
            "run_id": "chat-r1",
            "expected_generation": 2,
            "request_id": "req-interactive-1",
            "chat_app_receipt": token,
            "message_id": "42",
        }
        st1, inv1 = app.handle(Request("POST", "/api/features/plugins/invoke", {}, {}, json=invoke_body))
        self.assertEqual(st1, 200)
        self.assertFalse(inv1.get("deduplicated", False))

        st2, inv2 = app.handle(Request("POST", "/api/features/plugins/invoke", {}, {}, json=invoke_body))
        self.assertEqual(st2, 200)
        self.assertTrue(inv2["deduplicated"])
        self.assertEqual(json.loads(counter_file.read_text(encoding="utf-8"))["tools_call"], 2)

        # POST /api/features/plugins/chat-apps/read returns resource + initial input/result + 1 interaction_receipt (0 tools/call)
        st_read, read_resp = app.handle(Request("POST", "/api/features/plugins/chat-apps/read", {}, {}, json={
            "session_id": "chat-s1",
            "run_id": "chat-r1",
            "message_id": "42",
            "receipt": token,
        }))
        self.assertEqual(st_read, 200)
        self.assertEqual(read_resp["plugin_id"], pid)
        self.assertEqual(read_resp["generation"], 2)
        self.assertEqual(read_resp["tool_input"], {"amount": 100})
        self.assertEqual(read_resp["tool_result"]["structuredContent"]["amount"], 100)
        self.assertEqual(len(read_resp["interaction_receipts"]), 1)
        self.assertEqual(read_resp["interaction_receipts"][0]["request_id"], "req-interactive-1")
        self.assertEqual(read_resp["interaction_receipts"][0]["tool_input"], {"amount": 250})
        self.assertEqual(json.loads(counter_file.read_text(encoding="utf-8"))["tools_call"], 2)
        self.assertEqual(json.loads(counter_file.read_text(encoding="utf-8"))["resources_read"], 1)

        # Also works without raw receipt via bound session/run/message_id lookup
        st_read2, read_resp2 = app.handle(Request("POST", "/api/features/plugins/chat-apps/read", {}, {}, json={
            "session_id": "chat-s1",
            "run_id": "chat-r1",
            "message_id": "42",
        }))
        self.assertEqual(st_read2, 200)
        self.assertEqual(read_resp2["interaction_receipts"][0]["request_id"], "req-interactive-1")

        # Cross-scope / invalid receipt fails closed 403/404
        for bad_req in (
            Request("POST", "/api/features/plugins/chat-apps/read", {}, {}, json={
                "session_id": "chat-s1", "run_id": "chat-r1", "message_id": "42", "receipt": token,
            }),
            Request("POST", "/api/features/plugins/chat-apps/read", {}, {}, json={
                "session_id": "other-s", "run_id": "chat-r1", "message_id": "42", "receipt": token,
            }),
            Request("POST", "/api/features/plugins/chat-apps/read", {}, {}, json={
                "session_id": "chat-s1", "run_id": "chat-r1", "message_id": "42", "receipt": "forged-receipt",
            }),
        ):
            if bad_req.json.get("session_id") == "chat-s1" and bad_req.json.get("receipt") == token:
                bad_req.auth_override = bob_app
            with self.assertRaises(ApiError) as ctx_bad:
                app.handle(bad_req)
            self.assertIn(ctx_bad.exception.status, (403, 404))

        # Revoke purges persisted receipts immediately and across cold restart
        gw.revoke(alice_app, plugin_id=pid, reason="user_revoked")
        with self.assertRaises(ApiError) as ctx_rev:
            app.handle(Request("POST", "/api/features/plugins/chat-apps/read", {}, {}, json={
                "session_id": "chat-s1", "run_id": "chat-r1", "message_id": "42", "receipt": token,
            }))
        self.assertIn(ctx_rev.exception.status, (403, 404))
        gw.shutdown()
        fresh = self._new_gateway()
        with self.assertRaises(PluginContractError):
            PluginChatToolBridge(fresh).read_chat_app(
                alice_app, receipt=token, session_id="chat-s1", run_id="chat-r1", message_id="42",
            )


if __name__ == "__main__":
    unittest.main()
