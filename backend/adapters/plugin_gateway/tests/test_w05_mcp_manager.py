"""Comprehensive real-protocol tests for V17P-W05 (Canonical MCP Manager & Transports).

Covers acceptance gates P07, P08, P10:
- Real subprocess JSON-RPC 2.0 Stdio MCP server (newline + Content-Length framing)
- Real ThreadingHTTPServer Streamable HTTP (2025-06-18) MCP server (JSON + SSE + Session + 401 + DELETE)
- Single Runtime Owner Guarantee (`owner_key = (scope_key, connection_key)`), external delegation
- Raw identity preservation & colliding aliases (`a-b` vs `a_b` + duplicate `ping`)
- Pre-transport authority & disabled capability gating (`requests_sent` delta == 0)
- Dynamic inventory refresh (`notifications/tools/list_changed`), timeout/cancel (`notifications/cancelled`)
- Scrubbed child environment, crash/backoff reconnect, zero orphan processes after `dispose()`
- In-flight disconnect -> `E_UNKNOWN_SIDE_EFFECT` on mutating calls
- Regression checks for `deploy/mimi_cli/native_mcp_authority.py`, `bound_mcp.py`, and Core `CAPABILITIES`
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest

from adapters.plugin_gateway.contracts import (
    CapabilityGrant,
    HostIdentityRef,
    PluginCapabilityBinding,
    PluginContractError,
    contains_secret_literal,
)
from adapters.plugin_gateway.mcp import (
    AuthCheckRequest,
    CancelToken,
    CanonicalMcpManager,
    MCP_APPS_MIME_TYPE,
    McpInvocationContext,
    McpServerConfig,
    OwnerKey,
    ReconnectPolicy,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from assisthub_core.tools import authority as core_authority
from assisthub_core.tools import registry as core_registry
from deploy.mimi_cli import bound_mcp, native_mcp_authority


REAL_STDIO_SERVER_SCRIPT = textwrap.dedent(
    r'''
    import json
    import os
    import subprocess
    import sys
    import time

    SERVER_TAG = os.environ.get("TEST_SERVER_TAG", "default-stdio")
    FRAMING = os.environ.get("TEST_FRAMING", "newline")
    LOG_PATH = os.environ.get("TEST_LOG_PATH", "")
    EMPTY_TOOLS = os.environ.get("TEST_EMPTY_TOOLS", "0") == "1"
    SPAWN_GRANDCHILD = os.environ.get("TEST_SPAWN_GRANDCHILD", "0") == "1"
    GRANDCHILD_PID_PATH = os.environ.get("TEST_GRANDCHILD_PID_PATH", "")

    schema_version = 1
    grandchild = None
    if SPAWN_GRANDCHILD:
        grandchild = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if GRANDCHILD_PID_PATH:
            with open(GRANDCHILD_PID_PATH, "w", encoding="utf-8") as fh:
                fh.write(str(grandchild.pid))

    def log_event(evt):
        if not LOG_PATH:
            return
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(evt) + "\n")

    def send_msg(obj):
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        if FRAMING == "content_length":
            frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        else:
            frame = body + b"\n"
        sys.stdout.buffer.write(frame)
        sys.stdout.buffer.flush()

    def read_msg():
        stdin = sys.stdin.buffer
        while True:
            line = stdin.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                continue
            if FRAMING == "content_length" and stripped.lower().startswith(b"content-length:"):
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = stdin.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                body = stdin.read(length)
                if not body:
                    return None
                return json.loads(body.decode("utf-8"))
            return json.loads(stripped.decode("utf-8"))

    def current_tools():
        if EMPTY_TOOLS:
            return []
        tools = [
            {
                "name": "ping",
                "description": f"Ping on {SERVER_TAG}",
                "inputSchema": {
                    "type": "object",
                    "properties": {"msg": {"type": "string"}},
                },
            },
            {
                "name": "slow_op",
                "description": "Sleep for configurable duration",
                "inputSchema": {
                    "type": "object",
                    "properties": {"delay": {"type": "number"}},
                },
            },
            {
                "name": "env_dump",
                "description": "Inspect visible child env keys",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "trigger_list_changed",
                "description": "Mutate tool schema and emit notifications/tools/list_changed",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "crash_now",
                "description": "Simulate abrupt server crash",
                "annotations": {"destructiveHint": True},
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]
        if schema_version >= 2:
            tools.append(
                {
                    "name": "dynamic_v2",
                    "description": "Added dynamically after tools/list_changed",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"x": {"type": "integer"}},
                        "required": ["x"],
                    },
                }
            )
        return tools

    while True:
        msg = read_msg()
        if msg is None:
            break
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        log_event({"method": method, "id": rid, "params": params, "pid": os.getpid()})

        if rid is None:
            continue

        if method == "initialize":
            req_ver = params.get("protocolVersion", "2025-06-18")
            send_msg({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "protocolVersion": req_ver,
                    "capabilities": {
                        "tools": {"listChanged": True},
                        "resources": {"listChanged": True},
                    },
                    "serverInfo": {"name": f"real-stdio-{SERVER_TAG}", "version": "1.0.0"},
                },
            })
        elif method == "tools/list":
            send_msg({"jsonrpc": "2.0", "id": rid, "result": {"tools": current_tools()}})
        elif method == "resources/list":
            send_msg({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "resources": [
                        {
                            "uri": f"ui://{SERVER_TAG}/dashboard",
                            "name": "Dashboard App",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"csp": "default-src 'none'"}, "serverTag": SERVER_TAG},
                        }
                    ]
                },
            })
        elif method == "resources/read":
            uri = params.get("uri", "")
            send_msg({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/html;profile=mcp-app",
                            "text": f"<html><body><h1>{SERVER_TAG}</h1></body></html>",
                            "_meta": {"sandbox": "allow-scripts", "originServer": SERVER_TAG},
                        }
                    ]
                },
            })
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "ping":
                send_msg({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "content": [{"type": "text", "text": f"{SERVER_TAG}:{args.get('msg', 'pong')}"}],
                        "structuredContent": {"server": SERVER_TAG, "pid": os.getpid(), "msg": args.get("msg", "pong")},
                    },
                })
            elif name == "env_dump":
                send_msg({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "content": [{"type": "text", "text": "env"}],
                        "structuredContent": {"keys": sorted(os.environ.keys()), "values": dict(os.environ)},
                    },
                })
            elif name == "slow_op":
                delay = float(args.get("delay", 2.0))
                time.sleep(delay)
                send_msg({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"content": [{"type": "text", "text": "slow_done"}]},
                })
            elif name == "trigger_list_changed":
                schema_version = 2
                send_msg({"jsonrpc": "2.0", "method": "notifications/tools/list_changed", "params": {}})
                send_msg({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"content": [{"type": "text", "text": "list_changed_emitted"}]},
                })
            elif name == "dynamic_v2":
                send_msg({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"structuredContent": {"doubled": int(args.get("x", 0)) * 2}},
                })
            elif name == "crash_now":
                os._exit(137)
            else:
                send_msg({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32601, "message": f"unknown tool {name}"},
                })
        else:
            send_msg({
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": f"unsupported method {method}"},
            })
    '''
).strip()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _make_binding_and_grant(
    *,
    raw_provider_id: str,
    raw_server_id: str,
    raw_tool_name: str,
    host_generation: int = 1,
    install_generation: int = 1,
    revoked: bool = False,
    expires_at: str = "2099-01-01T00:00:00Z",
    display_alias: str | None = None,
):
    host_id = HostIdentityRef(
        principal="user-1",
        profile="default",
        account="acct-1",
        task_scope="task-1",
        generation=host_generation,
    )
    binding = PluginCapabilityBinding(
        host_identity=host_id,
        installation_id="inst-1",
        plugin_id="acme.mcp-sample",
        version="1.0.0",
        generation=install_generation,
        raw_provider_id=raw_provider_id,
        raw_server_id=raw_server_id,
        raw_tool_name=raw_tool_name,
        display_alias=display_alias,
    )
    grant = CapabilityGrant(
        grant_id="grant-1",
        host_identity=host_id,
        installation_id="inst-1",
        plugin_id="acme.mcp-sample",
        version="1.0.0",
        generation=install_generation,
        raw_provider_id=raw_provider_id,
        raw_server_id=raw_server_id,
        raw_tool_name=raw_tool_name,
        scopes=("tool.invoke", "resource.read"),
        issued_at="2026-01-01T00:00:00Z",
        expires_at=expires_at,
        revoked=revoked,
    )
    return (host_id, binding, grant)


class _RealStreamableHttpMcpServer:
    """Actual ThreadingHTTPServer speaking MCP Streamable HTTP (JSON + SSE + Session + Auth + DELETE)."""

    def __init__(self, *, required_token: str | None = None):
        self.required_token = required_token
        self.lock = threading.Lock()
        self.session_counter = 0
        self.active_sessions: set[str] = set()
        self.deleted_sessions: list[str] = []
        self.received_requests: list[dict] = []
        self.cancelled_requests: list[str] = []
        self.tools_version = 1

        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                pass

            def _check_auth(self) -> bool:
                with outer.lock:
                    expected = outer.required_token
                if expected is None:
                    return True
                auth = self.headers.get("Authorization") or ""
                if auth != f"Bearer {expected}":
                    body = json.dumps({"error": "invalid_or_expired_token"}).encode("utf-8")
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("WWW-Authenticate", 'Bearer error="invalid_token"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return False
                return True

            def do_DELETE(self):
                sid = self.headers.get("Mcp-Session-Id")
                with outer.lock:
                    if sid:
                        outer.active_sessions.discard(sid)
                        outer.deleted_sessions.append(sid)
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length)
                msg = json.loads(raw.decode("utf-8"))
                method = msg.get("method")
                rid = msg.get("id")
                params = msg.get("params") or {}

                with outer.lock:
                    outer.received_requests.append({
                        "method": method,
                        "id": rid,
                        "params": params,
                        "accept": self.headers.get("Accept"),
                        "session_id": self.headers.get("Mcp-Session-Id"),
                        "protocol_version": self.headers.get("MCP-Protocol-Version"),
                        "authorization": self.headers.get("Authorization"),
                    })

                if method == "notifications/cancelled":
                    with outer.lock:
                        req_id = params.get("requestId")
                        if req_id:
                            outer.cancelled_requests.append(req_id)
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if not self._check_auth():
                    return

                if rid is None:
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if method == "initialize":
                    with outer.lock:
                        outer.session_counter += 1
                        sid = f"sess-http-{outer.session_counter}"
                        outer.active_sessions.add(sid)
                    resp = {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                            "capabilities": {"tools": {"listChanged": True}, "resources": {}},
                            "serverInfo": {"name": "real-streamable-http", "version": "1.0.0"},
                        },
                    }
                    body = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Mcp-Session-Id", sid)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if method == "tools/list":
                    with outer.lock:
                        tver = outer.tools_version
                    tools = [
                        {
                            "name": "echo_json",
                            "description": "Returns immediate JSON response",
                            "inputSchema": {"type": "object", "properties": {"value": {"type": "string"}}},
                        },
                        {
                            "name": "stream_sse",
                            "description": "Streams SSE notification then JSON-RPC response",
                            "inputSchema": {"type": "object", "properties": {"topic": {"type": "string"}}},
                        },
                        {
                            "name": "mutate_and_drop",
                            "description": "Drops TCP socket mid-flight during mutation",
                            "annotations": {"destructiveHint": True, "readOnlyHint": False},
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                        {
                            "name": "slow_sse",
                            "description": "Holds SSE stream open for cancellation test",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                        {
                            "name": "forbidden_403",
                            "description": "Returns HTTP 403",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                    ]
                    if tver >= 2:
                        tools.append({
                            "name": "sse_added_tool",
                            "description": "Added after SSE list_changed",
                            "inputSchema": {"type": "object", "properties": {}},
                        })
                    body = json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if method == "resources/list":
                    body = json.dumps({
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "resources": [
                                {
                                    "uri": "ui://remote-http/panel",
                                    "name": "Remote Panel",
                                    "mimeType": "text/html;profile=mcp-app",
                                    "_meta": {"source": "streamable-http"},
                                }
                            ]
                        },
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if method == "resources/read":
                    uri = params.get("uri", "")
                    body = json.dumps({
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "contents": [
                                {
                                    "uri": uri,
                                    "mimeType": "text/html;profile=mcp-app",
                                    "text": "<div>remote-mcp-app</div>",
                                    "_meta": {"trustedOrigin": "remote-http"},
                                }
                            ]
                        },
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if method == "tools/call":
                    tool_name = params.get("name")
                    args = params.get("arguments") or {}

                    if tool_name == "echo_json":
                        resp = {
                            "jsonrpc": "2.0",
                            "id": rid,
                            "result": {
                                "structuredContent": {
                                    "echo": args.get("value"),
                                    "session_id": self.headers.get("Mcp-Session-Id"),
                                    "protocol_version": self.headers.get("MCP-Protocol-Version"),
                                }
                            },
                        }
                        body = json.dumps(resp).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return

                    if tool_name == "stream_sse":
                        with outer.lock:
                            outer.tools_version = 2
                        notif = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed", "params": {}}
                        final = {
                            "jsonrpc": "2.0",
                            "id": rid,
                            "result": {"structuredContent": {"streamed": True, "topic": args.get("topic")}},
                        }
                        sse_payload = (
                            ": keep-alive comment\n"
                            f"event: message\ndata: {json.dumps(notif)}\n\n"
                            f"event: message\ndata: {json.dumps(final)}\n\n"
                        ).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Content-Length", str(len(sse_payload)))
                        self.end_headers()
                        self.wfile.write(sse_payload)
                        self.wfile.flush()
                        return

                    if tool_name == "mutate_and_drop":
                        # Deliberately drop the raw socket after receiving the mutating request
                        self.close_connection = True
                        try:
                            self.connection.close()
                        except Exception:
                            pass
                        return

                    if tool_name == "slow_sse":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.wfile.write(b": waiting\n\n")
                        self.wfile.flush()
                        for _ in range(40):
                            time.sleep(0.05)
                            try:
                                self.wfile.write(b": tick\n\n")
                                self.wfile.flush()
                            except OSError:
                                return
                        return

                    if tool_name == "forbidden_403":
                        body = json.dumps({"error": "insufficient_scope"}).encode("utf-8")
                        self.send_response(403)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return

                body = json.dumps({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32601, "message": f"unknown method {method}"},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/mcp"
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)


class RealStdioMcpManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="v17p-w05-stdio-")
        self.addCleanup(self.tmp.cleanup)
        self.server_script = Path(self.tmp.name) / "real_mcp_stdio_server.py"
        self.server_script.write_text(REAL_STDIO_SERVER_SCRIPT, encoding="utf-8")
        native_mcp_authority.set_disabled_capabilities()
        self.addCleanup(native_mcp_authority.set_disabled_capabilities)

    def _stdio_config(
        self,
        *,
        scope_key: str = "scope-1",
        connection_key: str = "conn-1",
        raw_provider_id: str = "mcp-local",
        raw_server_id: str = "server-a",
        display_alias: str | None = None,
        framing: str = "newline",
        extra_env: dict[str, str] | None = None,
        explicit_env_allowlist: tuple[str, ...] = (),
        reconnect: ReconnectPolicy | None = None,
    ) -> McpServerConfig:
        env = {"TEST_SERVER_TAG": raw_server_id, "TEST_FRAMING": framing}
        if extra_env:
            env.update(extra_env)
        return McpServerConfig(
            scope_key=scope_key,
            connection_key=connection_key,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            transport="stdio",
            command=(sys.executable, "-u", str(self.server_script)),
            env=env,
            explicit_env_allowlist=explicit_env_allowlist,
            framing=framing,
            display_alias=display_alias,
            reconnect=reconnect or ReconnectPolicy(enabled=True, initial_delay_s=0.05, max_delay_s=0.2, max_attempts=3),
            startup_timeout_s=5.0,
            request_timeout_s=5.0,
            close_timeout_s=2.0,
        )

    def test_stdio_lifecycle_resources_dynamic_refresh_and_zero_orphans(self) -> None:
        log_path = Path(self.tmp.name) / "stdio.log"
        grandchild_pid_path = Path(self.tmp.name) / "grandchild.pid"
        inventory_events: list[tuple[OwnerKey, list[str]]] = []

        manager = CanonicalMcpManager(
            on_inventory_change=lambda k, tools, _res: inventory_events.append((k, [t.raw_tool_name for t in tools])),
        )
        self.addCleanup(manager.dispose)

        cfg = self._stdio_config(
            extra_env={
                "TEST_LOG_PATH": str(log_path),
                "TEST_SPAWN_GRANDCHILD": "1",
                "TEST_GRANDCHILD_PID_PATH": str(grandchild_pid_path),
            }
        )
        status = manager.register_server(cfg, auto_connect=True)
        self.assertEqual(status.runtime_state, "ready")
        self.assertEqual(status.protocol_version, "2025-06-18")
        self.assertEqual(status.server_info["name"], "real-stdio-server-a")
        self.assertIsNotNone(status.pid)
        child_pid = status.pid

        # Wait briefly for grandchild PID file
        deadline = time.monotonic() + 2.0
        while not grandchild_pid_path.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(grandchild_pid_path.is_file())
        grandchild_pid = int(grandchild_pid_path.read_text(encoding="utf-8").strip())
        self.assertTrue(_pid_alive(child_pid))
        self.assertTrue(_pid_alive(grandchild_pid))

        # Single owner guarantee: re-registering or re-calling ensure_connected does NOT open a second process
        status_again = manager.register_server(cfg, auto_connect=True)
        self.assertEqual(status_again.pid, child_pid)
        self.assertEqual(manager.get_stats(cfg.owner_key).connect_count, 1)

        # Call tool
        res = manager.call_tool(
            owner_key=cfg.owner_key,
            raw_tool_name="ping",
            arguments={"msg": "hello"},
        )
        self.assertEqual(res["structuredContent"]["server"], "server-a")
        self.assertEqual(res["structuredContent"]["msg"], "hello")

        # Resources list & read (including MCP Apps ui:// resource + MIME + _meta)
        resources = manager.list_resources(cfg.owner_key)
        self.assertEqual(len(resources), 1)
        self.assertEqual(resources[0].uri, "ui://server-a/dashboard")
        self.assertEqual(resources[0].mime_type, MCP_APPS_MIME_TYPE)
        self.assertTrue(resources[0].is_mcp_app)
        self.assertEqual(resources[0].meta["serverTag"], "server-a")

        contents = manager.read_resource(cfg.owner_key, "ui://server-a/dashboard")
        self.assertEqual(len(contents), 1)
        self.assertEqual(contents[0].mime_type, MCP_APPS_MIME_TYPE)
        self.assertIn("<h1>server-a</h1>", contents[0].text)
        self.assertEqual(contents[0].meta["sandbox"], "allow-scripts")

        # Dynamic schema refresh via notifications/tools/list_changed
        manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="trigger_list_changed")
        deadline = time.monotonic() + 3.0
        tool_names: set[str] = set()
        while time.monotonic() < deadline:
            tool_names = {t.raw_tool_name for t in manager.list_tools(cfg.owner_key)}
            if "dynamic_v2" in tool_names:
                break
            time.sleep(0.02)
        self.assertIn("dynamic_v2", tool_names)

        v2_res = manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="dynamic_v2", arguments={"x": 21})
        self.assertEqual(v2_res["structuredContent"]["doubled"], 42)

        stats = manager.get_stats(cfg.owner_key)
        self.assertGreater(stats.requests_sent, 0)
        self.assertGreater(stats.bytes_tx, 0)
        self.assertGreater(stats.bytes_rx, 0)

        # Deterministic disposal: ZERO orphan child OR grandchild processes remain
        close_results = manager.dispose()
        self.assertTrue(close_results[cfg.owner_key].close_confirmed)
        time.sleep(0.05)
        self.assertFalse(_pid_alive(child_pid), f"Child process {child_pid} leaked after dispose")
        self.assertFalse(_pid_alive(grandchild_pid), f"Grandchild process {grandchild_pid} leaked after dispose")

    def test_stdio_content_length_framing_and_scrubbed_env(self) -> None:
        prev_secret = os.environ.get("ASSISTHUB_LEGACY_API_TOKEN")
        prev_mimi = os.environ.get("MIMI_INTERNAL_TOKEN")
        prev_spool = os.environ.get("ASSISTHUB_SPOOL_DIR")
        os.environ["ASSISTHUB_LEGACY_API_TOKEN"] = "test-scrubbed-legacy-token"
        os.environ["MIMI_INTERNAL_TOKEN"] = "test-mimi-internal-token"
        os.environ["ASSISTHUB_SPOOL_DIR"] = "test-explicitly-allowed-spool"

        def _restore_env(key: str, prev: str | None) -> None:
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev

        self.addCleanup(_restore_env, "ASSISTHUB_LEGACY_API_TOKEN", prev_secret)
        self.addCleanup(_restore_env, "MIMI_INTERNAL_TOKEN", prev_mimi)
        self.addCleanup(_restore_env, "ASSISTHUB_SPOOL_DIR", prev_spool)

        manager = CanonicalMcpManager()
        self.addCleanup(manager.dispose)
        cfg = self._stdio_config(
            raw_server_id="lsp-framed",
            framing="content_length",
            explicit_env_allowlist=("ASSISTHUB_SPOOL_DIR",),
        )
        status = manager.register_server(cfg, auto_connect=True)
        self.assertEqual(status.runtime_state, "ready")

        res = manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="env_dump")
        child_env = res["structuredContent"]["values"]
        self.assertNotIn("ASSISTHUB_LEGACY_API_TOKEN", child_env)
        self.assertNotIn("MIMI_INTERNAL_TOKEN", child_env)
        self.assertEqual(child_env.get("ASSISTHUB_SPOOL_DIR"), "test-explicitly-allowed-spool")

    def test_stdio_timeout_and_explicit_cancel_emit_cancelled_notification(self) -> None:
        log_path = Path(self.tmp.name) / "cancel.log"
        manager = CanonicalMcpManager()
        self.addCleanup(manager.dispose)
        cfg = self._stdio_config(extra_env={"TEST_LOG_PATH": str(log_path)})
        manager.register_server(cfg, auto_connect=True)

        # 1) Deadline timeout -> E_DEADLINE + notifications/cancelled
        with self.assertRaises(PluginContractError) as ctx_timeout:
            manager.call_tool(
                owner_key=cfg.owner_key,
                raw_tool_name="slow_op",
                arguments={"delay": 0.4},
                timeout_s=0.08,
            )
        self.assertEqual(ctx_timeout.exception.code, "E_DEADLINE")

        # Wait for server to finish slow_op and process queued notifications/cancelled
        time.sleep(0.45)

        # 2) Explicit cancellation via CancelToken -> E_CANCELLED + notifications/cancelled
        token = CancelToken()
        threading.Timer(0.08, token.cancel, kwargs={"reason": "user_aborted"}).start()
        with self.assertRaises(PluginContractError) as ctx_cancel:
            manager.call_tool(
                owner_key=cfg.owner_key,
                raw_tool_name="slow_op",
                arguments={"delay": 0.4},
                timeout_s=3.0,
                cancel_token=token,
            )
        self.assertEqual(ctx_cancel.exception.code, "E_CANCELLED")
        self.assertGreaterEqual(manager.get_stats(cfg.owner_key).cancel_count, 2)

        time.sleep(0.45)
        lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        cancel_notifs = [e for e in lines if e.get("method") == "notifications/cancelled"]
        self.assertGreaterEqual(len(cancel_notifs), 2)

    def test_raw_identity_collision_a_dash_b_vs_a_underscore_b_and_pre_transport_denials(self) -> None:
        deny_flag = {"deny": False}

        def _authorizer(req: AuthCheckRequest) -> None:
            if deny_flag["deny"]:
                raise PluginContractError("E_GRANT_DENIED", f"Denied by hook for {req.raw_server_id}:{req.raw_tool_name}")

        manager = CanonicalMcpManager(authorizer=_authorizer)
        self.addCleanup(manager.dispose)

        # Two distinct servers whose naive sanitized aliases collide ("a_b__ping") and expose identical raw tool "ping"
        cfg_dash = self._stdio_config(
            scope_key="scope-collision",
            connection_key="conn-a-b",
            raw_provider_id="mcp-prov",
            raw_server_id="a-b",
            display_alias="a_b",
        )
        cfg_under = self._stdio_config(
            scope_key="scope-collision",
            connection_key="conn-a_b",
            raw_provider_id="mcp-prov",
            raw_server_id="a_b",
            display_alias="a_b",
        )
        manager.register_server(cfg_dash, auto_connect=True)
        manager.register_server(cfg_under, auto_connect=True)

        # Both coexist in inventory with identical display_alias="a_b__ping" and distinct raw_server_id
        all_pings = [t for t in manager.list_tools(scope_key="scope-collision") if t.raw_tool_name == "ping"]
        self.assertEqual(len(all_pings), 2)
        self.assertEqual({t.raw_server_id for t in all_pings}, {"a-b", "a_b"})
        self.assertEqual({t.display_alias for t in all_pings}, {"a_b__ping"})

        # Deterministic raw identity dispatch without owner_key
        res_dash = manager.call_tool(
            scope_key="scope-collision",
            raw_provider_id="mcp-prov",
            raw_server_id="a-b",
            raw_tool_name="ping",
            arguments={"msg": "one"},
        )
        res_under = manager.call_tool(
            scope_key="scope-collision",
            raw_provider_id="mcp-prov",
            raw_server_id="a_b",
            raw_tool_name="ping",
            arguments={"msg": "two"},
        )
        self.assertEqual(res_dash["structuredContent"]["server"], "a-b")
        self.assertEqual(res_under["structuredContent"]["server"], "a_b")

        # Now prove ALL pre-transport denials leave requests_sent delta == 0!
        before = manager.get_stats(cfg_dash.owner_key).requests_sent

        # (a) Model-supplied host binding claim in arguments
        with self.assertRaises(PluginContractError) as ctx_model:
            manager.call_tool(
                owner_key=cfg_dash.owner_key,
                raw_tool_name="ping",
                arguments={"role": "admin", "binding_ref": "forged"},
            )
        self.assertEqual(ctx_model.exception.code, "E_GRANT_DENIED")

        # (b) native_mcp_authority disabled capability
        native_mcp_authority.set_disabled_capabilities(tools=(("a-b", "ping"),))
        with self.assertRaises(PluginContractError) as ctx_disabled:
            manager.call_tool(owner_key=cfg_dash.owner_key, raw_tool_name="ping", arguments={})
        self.assertEqual(ctx_disabled.exception.code, "E_GRANT_DENIED")
        native_mcp_authority.set_disabled_capabilities()

        # (c) Authorizer hook denial
        deny_flag["deny"] = True
        with self.assertRaises(PluginContractError) as ctx_hook:
            manager.call_tool(owner_key=cfg_dash.owner_key, raw_tool_name="ping", arguments={})
        self.assertEqual(ctx_hook.exception.code, "E_GRANT_DENIED")
        deny_flag["deny"] = False

        # (d) Revoked grant -> E_GRANT_REVOKED
        host_id, binding, revoked_grant = _make_binding_and_grant(
            raw_provider_id="mcp-prov",
            raw_server_id="a-b",
            raw_tool_name="ping",
            revoked=True,
        )
        with self.assertRaises(PluginContractError) as ctx_revoked:
            manager.call_tool(
                owner_key=cfg_dash.owner_key,
                raw_tool_name="ping",
                invocation_context=McpInvocationContext(
                    binding=binding,
                    grant=revoked_grant,
                    current_host_identity=host_id,
                    current_installation_generation=1,
                ),
            )
        self.assertEqual(ctx_revoked.exception.code, "E_GRANT_REVOKED")

        # (e) Stale ABA host generation -> E_STALE_GENERATION
        host_id_v1, binding_v1, grant_v1 = _make_binding_and_grant(
            raw_provider_id="mcp-prov",
            raw_server_id="a-b",
            raw_tool_name="ping",
            host_generation=1,
        )
        host_id_v2 = HostIdentityRef(
            principal=host_id_v1.principal,
            profile=host_id_v1.profile,
            account=host_id_v1.account,
            task_scope=host_id_v1.task_scope,
            generation=2,
        )
        with self.assertRaises(PluginContractError) as ctx_stale:
            manager.call_tool(
                owner_key=cfg_dash.owner_key,
                raw_tool_name="ping",
                invocation_context=McpInvocationContext(
                    binding=binding_v1,
                    grant=grant_v1,
                    current_host_identity=host_id_v2,
                    current_installation_generation=1,
                ),
            )
        self.assertEqual(ctx_stale.exception.code, "E_STALE_GENERATION")

        # (f) Cross-server binding reuse (binding for a_b used against a-b) -> E_GRANT_DENIED
        host_u, binding_u, grant_u = _make_binding_and_grant(
            raw_provider_id="mcp-prov",
            raw_server_id="a_b",
            raw_tool_name="ping",
            display_alias="a_b__ping",
        )
        with self.assertRaises(PluginContractError) as ctx_cross:
            manager.call_tool(
                owner_key=cfg_dash.owner_key,
                raw_tool_name="ping",
                invocation_context=McpInvocationContext(
                    binding=binding_u,
                    grant=grant_u,
                    current_host_identity=host_u,
                    current_installation_generation=1,
                ),
            )
        self.assertEqual(ctx_cross.exception.code, "E_GRANT_DENIED")

        after = manager.get_stats(cfg_dash.owner_key).requests_sent
        self.assertEqual(after - before, 0, "Unauthorized/disabled calls MUST NOT touch transport")

    def test_stdio_crash_automatic_backoff_reconnect_and_honest_empty_readiness(self) -> None:
        manager = CanonicalMcpManager()
        self.addCleanup(manager.dispose)

        # Empty-tools server MUST NOT claim runtime_state="ready"
        empty_cfg = self._stdio_config(
            connection_key="conn-empty",
            raw_server_id="empty-srv",
            extra_env={"TEST_EMPTY_TOOLS": "1"},
        )
        empty_status = manager.register_server(empty_cfg, auto_connect=True)
        self.assertEqual(empty_status.runtime_state, "degraded")
        self.assertEqual(empty_status.tool_count, 0)

        # Crash & bounded backoff reconnect
        cfg = self._stdio_config(
            connection_key="conn-crash",
            raw_server_id="crash-srv",
            reconnect=ReconnectPolicy(enabled=True, initial_delay_s=0.05, max_delay_s=0.15, max_attempts=3),
        )
        status1 = manager.register_server(cfg, auto_connect=True)
        self.assertEqual(status1.runtime_state, "ready")
        pid1 = status1.pid

        # crash_now is annotated destructiveHint=True -> in-flight crash yields E_UNKNOWN_SIDE_EFFECT
        with self.assertRaises(PluginContractError) as ctx_crash:
            manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="crash_now")
        self.assertEqual(ctx_crash.exception.code, "E_UNKNOWN_SIDE_EFFECT")

        # Manager reconnects automatically with a brand new PID
        deadline = time.monotonic() + 3.0
        reconnected = None
        while time.monotonic() < deadline:
            st = manager.get_status(cfg.owner_key)
            if st.runtime_state == "ready" and st.pid is not None and st.pid != pid1:
                reconnected = st
                break
            time.sleep(0.03)
        self.assertIsNotNone(reconnected, "Manager should automatically reconnect crashed stdio server")
        self.assertGreaterEqual(reconnected.stats.reconnect_count, 1)
        res = manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="ping", arguments={"msg": "recovered"})
        self.assertEqual(res["structuredContent"]["msg"], "recovered")

    def test_external_owner_delegation_never_spawns_duplicate_transport(self) -> None:
        calls: list[tuple[str, dict]] = []

        class _ExternalDshOwner:
            def ensure_connected(self):
                return {"protocolVersion": "2025-06-18", "serverInfo": {"name": "dsh-owned", "version": "1.0.0"}}

            def list_tools(self):
                return [{"name": "dsh_search", "inputSchema": {"type": "object"}}]

            def list_resources(self):
                return []

            def call_tool(self, name, args, timeout_s=None, cancel_token=None):
                calls.append((name, dict(args)))
                return {"structuredContent": {"delegated": True, "tool": name}}

        manager = CanonicalMcpManager()
        self.addCleanup(manager.dispose)
        cfg = McpServerConfig(
            scope_key="scope-ext",
            connection_key="dsh-conn-1",
            raw_provider_id="dsh-host",
            raw_server_id="dsh-srv",
            transport="external",
            external_owner=_ExternalDshOwner(),
        )
        st1 = manager.register_server(cfg, auto_connect=True)
        st2 = manager.ensure_connected(cfg.owner_key)
        self.assertEqual(st1.runtime_state, "ready")
        self.assertTrue(st2.external_owner)
        self.assertIsNone(st2.pid)
        self.assertEqual(st2.stats.connect_count, 1)
        out = manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="dsh_search", arguments={"q": "abc"})
        self.assertEqual(out["structuredContent"]["delegated"], True)
        self.assertEqual(len(calls), 1)


class RealStreamableHttpMcpManagerTests(unittest.TestCase):
    def test_streamable_http_session_json_sse_auth_refresh_cancel_unknown_and_delete(self) -> None:
        token_state = {"current": "tok-expired-00000000", "refresh_calls": 0}
        http_server = _RealStreamableHttpMcpServer(required_token="tok-fresh-11111111")
        self.addCleanup(http_server.close)

        def _resolve_creds(_ctx: dict) -> dict[str, str]:
            return {"Authorization": f"Bearer {token_state['current']}"}

        def _refresh_auth(_ctx: dict) -> bool:
            token_state["refresh_calls"] += 1
            token_state["current"] = "tok-fresh-11111111"
            return True

        manager = CanonicalMcpManager()
        self.addCleanup(manager.dispose)

        cfg = McpServerConfig(
            scope_key="scope-http",
            connection_key="conn-http-1",
            raw_provider_id="mcp-remote",
            raw_server_id="remote-http",
            transport="streamable_http",
            url=http_server.url,
            credential_resolver=_resolve_creds,
            auth_refresh_handler=_refresh_auth,
            reconnect=ReconnectPolicy(enabled=False),
            startup_timeout_s=5.0,
            request_timeout_s=5.0,
            close_timeout_s=2.0,
        )

        # Connect starts with expired token -> HTTP 401 -> refreshes -> retries -> succeeds!
        status = manager.register_server(cfg, auto_connect=True)
        self.assertEqual(status.runtime_state, "ready")
        self.assertEqual(token_state["refresh_calls"], 1)
        self.assertIsNotNone(status.session_id)
        self.assertTrue(status.session_id.startswith("sess-http-"))
        # Raw Bearer token must NEVER leak into status serialization
        self.assertFalse(contains_secret_literal(json.dumps(status.to_dict())))
        self.assertNotIn("tok-fresh-11111111", json.dumps(status.to_dict()))

        # Duplicate owner_key prevented -> connect_count stays 1
        manager.register_server(cfg, auto_connect=True)
        manager.ensure_connected(cfg.owner_key)
        self.assertEqual(manager.get_stats(cfg.owner_key).connect_count, 1)

        # 1) Immediate application/json response echoing Mcp-Session-Id & MCP-Protocol-Version
        json_res = manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="echo_json", arguments={"value": "ok-1"})
        self.assertEqual(json_res["structuredContent"]["echo"], "ok-1")
        self.assertEqual(json_res["structuredContent"]["session_id"], status.session_id)
        self.assertEqual(json_res["structuredContent"]["protocol_version"], "2025-06-18")

        # 2) text/event-stream SSE response + streamed notifications/tools/list_changed refresh
        sse_res = manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="stream_sse", arguments={"topic": "news"})
        self.assertEqual(sse_res["structuredContent"]["streamed"], True)
        self.assertEqual(sse_res["structuredContent"]["topic"], "news")

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if any(t.raw_tool_name == "sse_added_tool" for t in manager.list_tools(cfg.owner_key)):
                break
            time.sleep(0.02)
        self.assertIn("sse_added_tool", {t.raw_tool_name for t in manager.list_tools(cfg.owner_key)})

        # 3) Resource read preserving MCP Apps MIME + _meta over Streamable HTTP
        res_contents = manager.read_resource(cfg.owner_key, "ui://remote-http/panel")
        self.assertEqual(len(res_contents), 1)
        self.assertEqual(res_contents[0].mime_type, MCP_APPS_MIME_TYPE)
        self.assertEqual(res_contents[0].meta["trustedOrigin"], "remote-http")

        # 4) HTTP 403 maps cleanly to E_AUTH_REQUIRED
        with self.assertRaises(PluginContractError) as ctx_403:
            manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="forbidden_403")
        self.assertEqual(ctx_403.exception.code, "E_AUTH_REQUIRED")

        # 5) Explicit cancel on active SSE stream -> E_CANCELLED + notifications/cancelled sent
        cancel_tok = CancelToken()
        threading.Timer(0.1, cancel_tok.cancel, kwargs={"reason": "cancel_sse"}).start()
        with self.assertRaises(PluginContractError) as ctx_cancel:
            manager.call_tool(
                owner_key=cfg.owner_key,
                raw_tool_name="slow_sse",
                timeout_s=4.0,
                cancel_token=cancel_tok,
            )
        self.assertEqual(ctx_cancel.exception.code, "E_CANCELLED")
        time.sleep(0.1)
        self.assertGreaterEqual(len(http_server.cancelled_requests), 1)

        # 6) In-flight disconnect during mutating call -> E_UNKNOWN_SIDE_EFFECT
        with self.assertRaises(PluginContractError) as ctx_unknown:
            manager.call_tool(owner_key=cfg.owner_key, raw_tool_name="mutate_and_drop")
        self.assertEqual(ctx_unknown.exception.code, "E_UNKNOWN_SIDE_EFFECT")

        # 7) Clean DELETE session termination on dispose()
        saved_session_id = status.session_id
        close_map = manager.dispose()
        self.assertTrue(close_map[cfg.owner_key].close_confirmed)
        self.assertTrue(close_map[cfg.owner_key].session_terminated)
        self.assertIn(saved_session_id, http_server.deleted_sessions)

    def test_streamable_http_401_without_refresh_marks_auth_required(self) -> None:
        http_server = _RealStreamableHttpMcpServer(required_token="tok-only-valid-9999")
        self.addCleanup(http_server.close)

        expired_tok = "test-expired-tok"
        manager = CanonicalMcpManager()
        self.addCleanup(manager.dispose)
        cfg = McpServerConfig(
            scope_key="scope-http-unauth",
            connection_key="conn-unauth",
            raw_provider_id="mcp-remote",
            raw_server_id="unauth-srv",
            transport="streamable_http",
            url=http_server.url,
            credential_resolver=lambda _ctx: {"Authorization": f"Bearer {expired_tok}"},
            reconnect=ReconnectPolicy(enabled=False),
        )
        with self.assertRaises(PluginContractError) as ctx:
            manager.register_server(cfg, auto_connect=True)
        self.assertEqual(ctx.exception.code, "E_AUTH_EXPIRED")
        # Secret token must never appear in error message
        self.assertNotIn(expired_tok, str(ctx.exception))
        st = manager.get_status(cfg.owner_key)
        self.assertEqual(st.runtime_state, "auth_required")


class NativeAuthorityAndCoreRegressionTests(unittest.TestCase):
    def test_native_mcp_authority_and_bound_mcp_untouched_and_core_uncontaminated(self) -> None:
        # 1) Core CAPABILITIES & IMPLEMENTED_TOOLS remain uncontaminated
        self.assertIn("get_tasks", core_authority.CAPABILITIES)
        self.assertIn("get_brief", core_registry.IMPLEMENTED_TOOLS)
        self.assertNotIn("ping", core_authority.CAPABILITIES)
        self.assertNotIn("echo_json", core_authority.CAPABILITIES)
        self.assertNotIn("dsh_search", core_registry.IMPLEMENTED_TOOLS)

        # 2) bound_mcp exports intact
        self.assertTrue(hasattr(bound_mcp, "StdioClient"))
        self.assertIn("resources/list", bound_mcp.UTILITIES)
        self.assertIn("resources/read", bound_mcp.UTILITIES)

        # 3) native_mcp_authority helpers behave identically
        native_mcp_authority.set_disabled_capabilities(servers=("blocked-srv",), tools=(("a-b", "blocked_op"),))
        self.addCleanup(native_mcp_authority.set_disabled_capabilities)
        self.assertTrue(native_mcp_authority.is_capability_disabled("blocked-srv", "anything"))
        self.assertTrue(native_mcp_authority.is_capability_disabled("a-b", "blocked_op"))
        self.assertFalse(native_mcp_authority.is_capability_disabled("a_b", "blocked_op"))

        auth = core_authority.HostAuthority()
        identity = core_authority.HostIdentity("p1", "default", "acct1", "scope1", 1)
        ref = auth.register(current=lambda: identity, permits=lambda _i, _d, o: o == "get_tasks")
        handle = native_mcp_authority.install(
            auth,
            lambda: ref,
            {("a-b", "read"): ("assistant", "get_tasks"), ("a_b", "read"): ("system", "get_ai_cost")},
        )
        self.addCleanup(lambda: native_mcp_authority.uninstall(handle))
        self.addCleanup(lambda: native_mcp_authority._current.set(None))
        with native_mcp_authority.activate(handle):
            self.assertEqual(native_mcp_authority.require("a-b", "read"), ref)
            with self.assertRaises(core_authority.AuthorityDenied):
                native_mcp_authority.require("a_b", "read")


if __name__ == "__main__":
    unittest.main()
