"""Comprehensive Cross-Host Integration Tests for V17P-W06 (Unified Plugin Gateway, Server API & CLI).

Covers acceptance gates P02, P06, P07, P08, P09, P10, P11, P12:
1. Full cross-host end-to-end flow:
   - W08 format-1 market discovery & compatibility check (real HTTP index + incompatible entry)
   - W03 staged `.tgz` install (separate approvals; lands `installed_disabled` + `stopped`; zero SQLite DBs)
   - W07 scoped grant & CredentialBroker + `enable`
   - Real stdio MCP server + real Streamable HTTP MCP server (2025-06-18 + bearer token via broker)
     + real OS-isolated DSH Cordis `dsh-test-autofix@0.1.3` plugin over 0600 UDS / NDJSON `v17p-ipc/1`
     + pluggable `hermes-native` & `external-agent` adapters (Core `NAMED_TOOLS` untouched)
   - Live probe & honest readiness (`ready` only after real probe + callable tools)
   - Tool invocation -> `capability/v1` (`CapabilityResult`) & `mimi-ui/1` bounded cursor events
   - Secret redaction, schema validation before transport, model authority claim rejection, colliding aliases
   - Disable & revoke -> immediate pre-transport denial (`requests_sent` delta == 0) & tool retirement
   - Cold-restart reconciliation (`stopped` until re-probed; revoked grants never resurrect)
   - Update -> Rollback -> Uninstall (preserving `domain/<plugin_id>/`, zero orphans)
2. OS isolation fail-closed checks (P09): Cordis worker & build scripts refuse unsandboxed hosts (`E_OS_ISOLATION_UNAVAILABLE`).
3. Server feature routes (`frontend/server/features/plugins/feature.py`):
   - Real `App()` auth guard (401 `AUTHENTICATION_REQUIRED` vs 200 authenticated)
   - Confined MCP Apps `/apps/broker`: `ui/initialize` -> `ui/action` -> `ui/tool_result` -> malicious/revoked denial
4. CLI parity (`cli_surface.py`): identical canonical JSON readback to `/api/features/plugins/status`.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import tempfile
import textwrap
import threading
import time
import unittest
from urllib.request import urlopen

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.contracts import NAMED_TOOLS as CORE_NAMED_TOOLS
from assisthub_core.tools.authority import CAPABILITIES as CORE_CAPABILITIES, HostAuthority, HostIdentity

from adapters.capability_contracts.models import CapabilityResult, PROTOCOL_VERSION as CAPABILITY_PROTOCOL
from adapters.plugin_gateway import (
    CordisWorkerBridge,
    InstallerCliBridge,
    UnifiedPluginGateway,
    handle_cli_command,
)
from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    MCP_APP_PROTOCOL_VERSION,
    MIMI_UI_CONTRACT,
    PluginContractError,
    contains_secret_literal,
)
from server.app import App, Request
from server.features.plugins.feature import register as register_plugins_feature
from server.shared.transport import ApiError


EXPECTED_AUTOFIX_SHA256 = "7973c41f8d2c8d8031d7b313c8a92f94a5996735998e27ee5ad487a0309bb4c8"
AUTOFIX_TARBALL_URL = "https://registry.npmjs.org/dsh-test-autofix/-/dsh-test-autofix-0.1.3.tgz"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_tgz(files: dict[str, str], out_path: Path, prefix: str = "package") -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT) as tf:
        for rel_path, content in sorted(files.items()):
            raw = content.encode("utf-8")
            info = tarfile.TarInfo(name=f"{prefix}/{rel_path}")
            info.size = len(raw)
            info.mode = 0o755 if rel_path.endswith(".sh") else 0o644
            info.mtime = 1700000000
            tf.addfile(info, io.BytesIO(raw))
    data = buf.getvalue()
    out_path.write_bytes(data)
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _ensure_autofix_tgz(tmp_dir: Path) -> tuple[Path, str, bool]:
    """Obtain real pinned `dsh-test-autofix@0.1.3` tarball (verified SHA-256) or fallback fixture."""
    cache_dir = Path(tempfile.gettempdir()) / "v17p-w04-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / "dsh-test-autofix-0.1.3.tgz"

    for cand in (
        os.environ.get("DSH_TEST_AUTOFIX_TGZ"),
        "/tmp/v17p-w04-inspect/dsh-test-autofix-0.1.3.tgz",
        str(cached),
    ):
        if cand and Path(cand).is_file() and _sha256_file(Path(cand)) == EXPECTED_AUTOFIX_SHA256:
            return Path(cand), f"sha256:{EXPECTED_AUTOFIX_SHA256}", True

    try:
        with urlopen(AUTOFIX_TARBALL_URL, timeout=15) as resp:
            raw = resp.read()
        digest = hashlib.sha256(raw).hexdigest()
        if digest == EXPECTED_AUTOFIX_SHA256:
            cached.write_bytes(raw)
            return cached, f"sha256:{EXPECTED_AUTOFIX_SHA256}", True
    except Exception:
        pass

    # Offline fallback with identical Cordis plugin API (`dsh-test-autofix@0.1.3`)
    fallback_tgz = tmp_dir / "dsh-test-autofix-0.1.3.tgz"
    plugin_js = textwrap.dedent(
        """
        export const name = 'dsh-test-autofix';
        export const inject = ['tools', 'subprocess'];
        export function apply(ctx) {
          ctx.tools.register({
            name: 'run_tests',
            description: 'Run tests in project directory',
            parameters: {
              type: 'object',
              properties: { cwd: { type: 'string' } },
              required: ['cwd'],
            },
            async execute(args) {
              const res = await ctx.subprocess.exec(process.execPath, ['./node_modules/.bin/jest'], { cwd: args.cwd });
              const passed = res.exitCode === 0;
              return {
                status: passed ? 'passed' : 'failed',
                framework: 'jest',
                exit_code: res.exitCode,
                stdout: res.stdout,
              };
            },
          });
        }
        """
    ).strip()
    pkg_json = json.dumps({
        "name": "dsh-test-autofix",
        "version": "0.1.3",
        "type": "module",
        "main": "index.js",
        "engines": {"dsh": ">=0.2.0-alpha.0"},
    }, indent=2)
    digest = _make_tgz({"package.json": pkg_json, "index.js": plugin_js}, fallback_tgz)
    return fallback_tgz, digest, False


def _create_disposable_js_project(project_dir: Path, *, should_fail: bool = False) -> None:
    bin_dir = project_dir / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    node_bin = shutil.which("node") or "node"
    (project_dir / "math.mjs").write_text(
        f"export function add(a, b) {{ return {'a + b + 1' if should_fail else 'a + b'}; }}\n"
        f"export function mul(a, b) {{ return a * b; }}\n",
        encoding="utf-8",
    )
    jest_script = textwrap.dedent(
        f"""#!{node_bin}
        import assert from 'node:assert/strict';
        import path from 'node:path';
        import {{ pathToFileURL }} from 'node:url';

        const {{ add, mul }} = await import(pathToFileURL(path.resolve('math.mjs')).href);
        const cases = [
          {{ name: 'math > adds two numbers', file: 'math.test.mjs', line: 5, run: () => assert.equal(add(2, 3), 5) }},
          {{ name: 'math > multiplies two numbers', file: 'math.test.mjs', line: 9, run: () => assert.equal(mul(3, 4), 12) }},
        ];
        let passed = 0;
        let failed = 0;
        for (const c of cases) {{
          try {{ c.run(); passed += 1; }}
          catch (err) {{
            failed += 1;
            console.error('  ● ' + c.name);
            console.error('    AssertionError: ' + err.message);
            console.error('      at Object.<anonymous> (' + c.file + ':' + c.line + ':5)');
          }}
        }}
        console.log('Tests:       ' + (failed ? failed + ' failed, ' : '') + passed + ' passed, ' + cases.length + ' total');
        process.exit(failed > 0 ? 1 : 0);
        """
    )
    shim = bin_dir / "jest"
    shim.write_text(jest_script, encoding="utf-8")
    os.chmod(shim, 0o755)
    (project_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "disposable-w06-project",
                "version": "0.0.1",
                "type": "module",
                "devDependencies": {"jest": "29.7.0"},
                "scripts": {"test": "node ./node_modules/.bin/jest"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )


STDIO_MCP_SERVER_SCRIPT = textwrap.dedent(
    r"""
    import json
    import os
    import sys
    import time

    SERVER_TAG = os.environ.get("TEST_MCP_TAG", "stdio-1")

    def send(obj):
        sys.stdout.buffer.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()

    TOOLS = [
        {
            "name": "echo",
            "description": f"Echo on {SERVER_TAG}",
            "inputSchema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
        {
            "name": "slow_wait",
            "description": "Sleep for cancel testing",
            "inputSchema": {
                "type": "object",
                "properties": {"seconds": {"type": "number"}},
            },
        },
    ]

    RESOURCES = [
        {
            "uri": "ui://stdio-notes/viewer",
            "name": "Notes App",
            "description": "Confined MCP App UI",
            "mimeType": "text/html;profile=mcp-app",
        }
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
                    "capabilities": {"tools": {"listChanged": True}, "resources": {}},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "resources/list":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": RESOURCES}})
        elif method == "resources/read":
            uri = params.get("uri")
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/html;profile=mcp-app",
                            "text": "<!doctype html><html><body><h1>Notes App</h1></body></html>",
                        }
                    ]
                },
            })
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
                            "api_key": "sk-secret-must-be-redacted-1234567890",
                        },
                    },
                })
            elif tname == "slow_wait":
                time.sleep(float(targs.get("seconds", 1.5)))
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": "done"}]},
                })
            else:
                send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown tool"}})
    """
)


class _StreamableHttpMcpFixture:
    """Real Streamable HTTP MCP 2025-06-18 server with bearer auth & request counter."""

    def __init__(self, *, required_token: str, server_tag: str = "http-mcp") -> None:
        self.required_token = required_token
        self.server_tag = server_tag
        self.call_count = 0
        self.session_id = "sess-http-w06-1"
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
                raw = self.rfile.read(length)
                msg = json.loads(raw.decode("utf-8"))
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
                                    "name": "echo",
                                    "description": f"HTTP Echo on {fixture.server_tag}",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"text": {"type": "string"}},
                                        "required": ["text"],
                                    },
                                }
                            ]
                        },
                    }
                elif method == "tools/call":
                    fixture.call_count += 1
                    targs = params.get("arguments") or {}
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"{fixture.server_tag}:{targs.get('text', '')}"}],
                            "structuredContent": {"server": fixture.server_tag, "text": targs.get("text", "")},
                        },
                    }
                else:
                    resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "method not found"}}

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
        self.port = self.server.server_port
        self.url = f"http://127.0.0.1:{self.port}/mcp"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _MarketIndexHttpFixture:
    """Real format-1 DSH market index server serving valid + incompatible entries."""

    def __init__(self, *, autofix_tgz_path: Path, autofix_sha256: str) -> None:
        self.autofix_tgz_path = autofix_tgz_path
        self.server: ThreadingHTTPServer | None = None
        self.port = 0
        self.index_url = ""
        self.autofix_tarball_url = ""
        self.autofix_sha256 = autofix_sha256
        self._start()

    def _start(self) -> None:
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                if self.path == "/index.json":
                    index_doc = {
                        "format": 1,
                        "title": {"en": "V17P W06 Test Community Market"},
                        "description": {"en": "Pinned plugins for cross-host gateway tests"},
                        "plugins": [
                            {
                                "name": "dsh-test-autofix",
                                "title": {"en": "DSH Test Autofix"},
                                "description": {"en": "Real Cordis native test runner plugin"},
                                "versions": [
                                    {
                                        "version": "0.1.3",
                                        "publishTimestamp": 1790000000,
                                        "source": {
                                            "type": "npm",
                                            "registry": "https://registry.npmjs.org/",
                                        },
                                        "engines": {"dsh": ">=0.2.0-alpha.0"},
                                    }
                                ],
                            },
                            {
                                "name": "future-incompatible-plugin",
                                "title": {"en": "Future DSH 99 Plugin"},
                                "description": {"en": "Requires unsupported DSH 99.x"},
                                "versions": [
                                    {
                                        "version": "1.0.0",
                                        "publishTimestamp": 1790000000,
                                        "source": {
                                            "type": "npm",
                                            "registry": "https://registry.npmjs.org/",
                                        },
                                        "engines": {"dsh": ">=99.0.0"},
                                    }
                                ],
                            },
                        ],
                    }
                    raw = json.dumps(index_doc).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                if self.path == "/dsh-test-autofix-0.1.3.tgz":
                    raw = fixture.autofix_tgz_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/gzip")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                self.send_response(404)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.index_url = f"http://127.0.0.1:{self.port}/index.json"
        self.autofix_tarball_url = f"http://127.0.0.1:{self.port}/dsh-test-autofix-0.1.3.tgz"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


class _SampleNativeAdapter:
    """Minimal pluggable hermes-native / external-agent adapter."""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.calls = 0

    def probe(self) -> dict:
        return {"healthy": True}

    def list_capabilities(self) -> list[dict]:
        return [
            {
                "raw_name": "summarize",
                "kind": "tool",
                "description": f"Native summarize ({self.tag})",
                "input_schema": {
                    "type": "object",
                    "properties": {"topic": {"type": "string"}},
                    "required": ["topic"],
                },
            }
        ]

    def invoke(self, tool_name: str, arguments: dict, **_kwargs) -> dict:
        self.calls += 1
        return {"adapter": self.tag, "tool": tool_name, "summary": f"summary:{arguments.get('topic', '')}"}


class TestW06UnifiedPluginGateway(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_root = Path(tempfile.mkdtemp(prefix="v17p-w06-test-")).resolve()
        self.state_root = self._tmp_root / "state"
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.core_named_tools_before = tuple(CORE_NAMED_TOOLS)
        self.core_caps_before = dict(CORE_CAPABILITIES)
        self.auth_identity = {
            "authenticated": True,
            "principal": "user-w06",
            "profile": "personal",
            "account": "acct-w06",
            "task_scope": "workspace-w06",
            "generation": 1,
        }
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
        # Verify Core NAMED_TOOLS & CAPABILITIES were NEVER mutated
        self.assertEqual(tuple(CORE_NAMED_TOOLS), self.core_named_tools_before)
        self.assertEqual(dict(CORE_CAPABILITIES), self.core_caps_before)

    def _new_gateway(self, **kwargs) -> UnifiedPluginGateway:
        gw = UnifiedPluginGateway(self.state_root, **kwargs)
        self._gateways.append(gw)
        return gw

    # ------------------------------------------------------------------
    # 1. Full Cross-Host E2E: Market -> W03 Install -> W07 Grant ->
    #    Stdio MCP + Streamable HTTP MCP + Isolated Cordis dsh-test-autofix
    #    + Hermes/External -> Invoke -> Revoke/Disable -> Cold Restart ->
    #    Update -> Rollback -> Uninstall
    # ------------------------------------------------------------------

    def test_01_full_cross_host_end_to_end_lifecycle(self) -> None:
        gw = self._new_gateway()

        # Prepare real pinned dsh-test-autofix@0.1.3 tarball & local HTTP format-1 market
        autofix_tgz, autofix_digest, _is_upstream = _ensure_autofix_tgz(self._tmp_root)
        market_srv = _MarketIndexHttpFixture(autofix_tgz_path=autofix_tgz, autofix_sha256=autofix_digest)
        self._servers.append(market_srv)

        # A. W08 Discovery & Inspection (zero code execution, truthful incompatibility)
        disc = gw.discover(self.auth_identity, url=market_srv.index_url)
        self.assertTrue(disc.get("ok"), f"Market discover failed: {disc}")
        names = [item["name"] for item in disc["entries"]]
        self.assertIn("dsh-test-autofix", names)
        self.assertIn("future-incompatible-plugin", names)

        insp_compat = gw.inspect_plugin(
            self.auth_identity,
            url=market_srv.index_url,
            package_name="dsh-test-autofix",
        )
        self.assertTrue(insp_compat["market"]["ok"])
        self.assertTrue(insp_compat["market"]["selectedVersion"]["compatibility"]["compatible"])

        insp_incompat = gw.inspect_plugin(
            self.auth_identity,
            url=market_srv.index_url,
            package_name="future-incompatible-plugin",
        )
        self.assertTrue(insp_incompat["market"]["ok"])
        self.assertFalse(insp_incompat["market"]["selectedVersion"]["compatibility"]["compatible"])

        # B. W03 Staged .tgz Install of dsh-test-autofix@0.1.3 (separate approvals!)
        unapproved = gw.plan(
            self.auth_identity,
            operation="install",
            plugin_id="dsh.test-autofix",
            source_kind="tarball",
            source_ref={"kind": "tarball", "url": market_srv.autofix_tarball_url, "digest": autofix_digest},
            install_approved=False,
        )
        self.assertFalse(unapproved["plan"]["install_approved"])
        with self.assertRaises(PluginContractError) as ctx_unapproved:
            gw.apply(self.auth_identity, plan=unapproved["plan"])
        self.assertEqual(ctx_unapproved.exception.code, "E_GRANT_DENIED")

        approved_plan = gw.plan(
            self.auth_identity,
            operation="install",
            plugin_id="dsh.test-autofix",
            source_kind="tarball",
            source_ref={"kind": "tarball", "url": market_srv.autofix_tarball_url, "digest": autofix_digest},
            install_approved=True,
        )
        applied_cordis = gw.apply(
            self.auth_identity,
            plan=approved_plan["plan"],
            descriptor=approved_plan["descriptor"],
            runtime_config={"runtime_kind": "dsh-native", "raw_provider_id": "cordis-host", "raw_server_id": "dsh.test-autofix"},
        )
        # Fresh install MUST land in installed_disabled + stopped!
        self.assertTrue(applied_cordis["result"]["applied"])
        self.assertEqual(applied_cordis["status"]["package_state"], "installed_disabled")
        self.assertEqual(applied_cordis["status"]["runtime_state"], "stopped")
        self.assertFalse(applied_cordis["status"]["enabled"])

        # Configure Cordis plugin with a real disposable JS test project
        js_project_dir = self._tmp_root / "js-project"
        _create_disposable_js_project(js_project_dir, should_fail=False)
        gw.configure(
            self.auth_identity,
            plugin_id="dsh.test-autofix",
            config={
                "subprocess": True,
                "allowed_cwds": [str(js_project_dir)],
                "plugin_config": {"repeatLimit": 2, "timeoutMs": 30_000},
            },
        )
        # Raw secrets MUST be rejected in configure()
        with self.assertRaises(PluginContractError) as ctx_sec:
            gw.configure(
                self.auth_identity,
                plugin_id="dsh.test-autofix",
                config={"note": "Bearer supersecrettoken1234567890"},
            )
        self.assertEqual(ctx_sec.exception.code, "E_BAD_MANIFEST")

        # W07 Scoped Grant (requires grant_approved=True) + Enable (requires grant_approved=True)
        with self.assertRaises(PluginContractError) as ctx_no_grant_app:
            gw.grant(self.auth_identity, plugin_id="dsh.test-autofix", raw_tool_name="run_tests", grant_approved=False)
        self.assertEqual(ctx_no_grant_app.exception.code, "E_GRANT_DENIED")

        gw.grant(
            self.auth_identity,
            plugin_id="dsh.test-autofix",
            raw_tool_name="run_tests",
            scopes=("tool.invoke", "process.spawn"),
            grant_approved=True,
        )
        with self.assertRaises(PluginContractError) as ctx_en_no_app:
            gw.enable(self.auth_identity, plugin_id="dsh.test-autofix", grant_approved=False)
        self.assertEqual(ctx_en_no_app.exception.code, "E_GRANT_DENIED")

        gw.enable(self.auth_identity, plugin_id="dsh.test-autofix", grant_approved=True)
        # Enabling alone MUST NOT project runtime_state="ready"
        self.assertNotEqual(gw.get_status(self.auth_identity, plugin_id="dsh.test-autofix")["plugin"]["runtime_state"], "ready")

        # Probe real OS-isolated Cordis host over 0600 UDS / NDJSON v17p-ipc/1
        cordis_probe = gw.probe(self.auth_identity, plugin_id="dsh.test-autofix", timeout_s=15.0)
        self.assertTrue(cordis_probe["ready"], f"Cordis probe failed: {cordis_probe}")
        self.assertEqual(cordis_probe["runtime_state"], "ready")
        self.assertIn("run_tests", cordis_probe["callable_capabilities"])
        # Verify 0600 UDS socket & macOS Seatbelt OS isolation
        bridge = gw._cordis_bridges["dsh.test-autofix"]
        self.assertIsNotNone(bridge.uds_socket_path)
        sock_mode = os.stat(bridge.uds_socket_path).st_mode & 0o777
        self.assertEqual(sock_mode, 0o600)
        self.assertEqual(bridge.isolation_info["backend"], "macos-seatbelt")

        # Invoke real `run_tests` tool on passing JS project
        cordis_pass = gw.invoke(
            self.auth_identity,
            plugin_id="dsh.test-autofix",
            raw_provider_id="cordis-host",
            raw_server_id="dsh.test-autofix",
            raw_tool_name="run_tests",
            arguments={"cwd": str(js_project_dir)},
            session_id="sess-e2e",
            run_id="run-e2e-1",
        )
        self.assertEqual(cordis_pass["result"]["status"], "ok")
        self.assertTrue(cordis_pass["result"]["transport_ok"])
        self.assertEqual(cordis_pass["capability_result"]["status"], "ok")
        CapabilityResult.from_dict(cordis_pass["capability_result"])
        self.assertEqual(cordis_pass["result"]["data"]["result"]["status"], "passed")
        self.assertEqual(cordis_pass["result"]["data"]["result"]["exit_code"], 0)

        # Mutate JS project to introduce a real test failure -> verify structured failure readback
        _create_disposable_js_project(js_project_dir, should_fail=True)
        cordis_fail = gw.invoke(
            self.auth_identity,
            plugin_id="dsh.test-autofix",
            raw_provider_id="cordis-host",
            raw_server_id="dsh.test-autofix",
            raw_tool_name="run_tests",
            arguments={"cwd": str(js_project_dir)},
            session_id="sess-e2e",
            run_id="run-e2e-1",
        )
        self.assertEqual(cordis_fail["result"]["data"]["result"]["status"], "failed")
        self.assertEqual(cordis_fail["result"]["data"]["result"]["exit_code"], 1)

        # C. Real Stdio MCP Plugin (installed via W03 local .tgz + colliding display_alias!)
        stdio_script = self._tmp_root / "stdio_mcp_server.py"
        stdio_script.write_text(STDIO_MCP_SERVER_SCRIPT, encoding="utf-8")
        stdio_tgz = self._tmp_root / "stdio-notes-1.0.0.tgz"
        stdio_digest = _make_tgz(
            {"package.json": json.dumps({"name": "stdio-notes", "version": "1.0.0"})},
            stdio_tgz,
        )
        stdio_plan = gw.plan(
            self.auth_identity,
            operation="install",
            plugin_id="mcp.stdio-notes",
            source_kind="local",
            source_ref={"kind": "local", "path": str(stdio_tgz), "digest": stdio_digest},
            install_approved=True,
        )
        gw.apply(
            self.auth_identity,
            plan=stdio_plan["plan"],
            runtime_config={
                "runtime_kind": "mcp",
                "transport": "stdio",
                "command": [sys.executable, str(stdio_script)],
                "env": {"TEST_MCP_TAG": "stdio-notes"},
                "raw_provider_id": "mcp",
                "raw_server_id": "stdio-notes",
                "display_alias": "shared-alias",
            },
        )
        gw.grant(
            self.auth_identity,
            plugin_id="mcp.stdio-notes",
            raw_provider_id="mcp",
            raw_server_id="stdio-notes",
            tool_names=("echo", "slow_wait"),
            scopes=("tool.invoke", "resource.read"),
            grant_approved=True,
        )
        gw.enable(self.auth_identity, plugin_id="mcp.stdio-notes", grant_approved=True)
        stdio_probe = gw.probe(self.auth_identity, plugin_id="mcp.stdio-notes")
        self.assertTrue(stdio_probe["ready"], f"Stdio MCP probe failed: {stdio_probe}")
        self.assertEqual(stdio_probe["runtime_state"], "ready")

        # D. Real Streamable HTTP MCP Server (2025-06-18 + W07 CredentialBroker bearer token + SAME display_alias!)
        http_token = "tok_w06_streamable_secret_998877"
        http_srv = _StreamableHttpMcpFixture(required_token=http_token, server_tag="http-notes")
        self._servers.append(http_srv)

        http_plan = gw.plan(
            self.auth_identity,
            operation="install",
            plugin_id="mcp.http-notes",
            source_kind="remote_mcp",
            source_ref={"kind": "remote_mcp", "url": http_srv.url},
            target_version="1.0.0",
            install_approved=True,
        )
        gw.apply(
            self.auth_identity,
            plan=http_plan["plan"],
            runtime_config={
                "runtime_kind": "mcp",
                "transport": "streamable_http",
                "url": http_srv.url,
                "credential_ref_id": "cred.http-notes",
                "raw_provider_id": "mcp",
                "raw_server_id": "http-notes",
                "display_alias": "shared-alias",  # Intentional collision with stdio-notes!
            },
        )
        gw.enable(self.auth_identity, plugin_id="mcp.http-notes", grant_approved=True)
        gw.grant(
            self.auth_identity,
            plugin_id="mcp.http-notes",
            raw_provider_id="mcp",
            raw_server_id="http-notes",
            raw_tool_name="echo",
            scopes=("tool.invoke", "credential.use"),
            grant_approved=True,
            credential={
                "ref_id": "cred.http-notes",
                "provider": "http-notes",
                "auth_mode": "bearer_ref",
                "allowed_endpoints": (http_srv.url,),
                "access_token": http_token,
            },
        )
        http_probe = gw.probe(self.auth_identity, plugin_id="mcp.http-notes")
        self.assertTrue(http_probe["ready"], f"Streamable HTTP MCP probe failed: {http_probe}")
        self.assertEqual(http_probe["runtime_state"], "ready")

        # E. Pluggable hermes-native & external-agent adapters (all 4 runtime kinds in one catalog!)
        hermes_adapter = _SampleNativeAdapter("hermes-native")
        ext_adapter = _SampleNativeAdapter("external-agent")
        gw.register_native_adapter(
            self.auth_identity,
            runtime_kind="hermes-native",
            plugin_id="hermes.brief",
            version="1.0.0",
            adapter=hermes_adapter,
        )
        gw.grant(self.auth_identity, plugin_id="hermes.brief", raw_tool_name="summarize", grant_approved=True)
        gw.enable(self.auth_identity, plugin_id="hermes.brief", grant_approved=True)
        self.assertTrue(gw.probe(self.auth_identity, plugin_id="hermes.brief")["ready"])

        gw.register_native_adapter(
            self.auth_identity,
            runtime_kind="external-agent",
            plugin_id="ext.coder",
            version="1.0.0",
            adapter=ext_adapter,
        )
        gw.grant(self.auth_identity, plugin_id="ext.coder", raw_tool_name="summarize", grant_approved=True)
        gw.enable(self.auth_identity, plugin_id="ext.coder", grant_approved=True)
        self.assertTrue(gw.probe(self.auth_identity, plugin_id="ext.coder")["ready"])

        catalog = gw.list_catalog(self.auth_identity)
        runtime_kinds_present = {p["runtime_kind"] for p in catalog["plugins"]}
        self.assertEqual(runtime_kinds_present, {"mcp", "dsh-native", "hermes-native", "external-agent"})

        # F. Colliding display_alias routing strictly by raw identity + secret redaction
        stdio_res = gw.invoke(
            self.auth_identity,
            raw_provider_id="mcp",
            raw_server_id="stdio-notes",
            raw_tool_name="echo",
            arguments={"text": "hello-stdio"},
            session_id="sess-e2e",
            run_id="run-e2e-2",
        )
        self.assertEqual(stdio_res["result"]["data"]["content"][0]["text"], "stdio-notes:hello-stdio")
        # Secret key (`api_key: sk-secret-...`) returned by stdio server MUST be redacted!
        self.assertNotIn("api_key", json.dumps(stdio_res["result"]))
        self.assertFalse(contains_secret_literal(json.dumps(stdio_res)))

        http_res = gw.invoke(
            self.auth_identity,
            raw_provider_id="mcp",
            raw_server_id="http-notes",
            raw_tool_name="echo",
            arguments={"text": "hello-http"},
            session_id="sess-e2e",
            run_id="run-e2e-2",
        )
        self.assertEqual(http_res["result"]["data"]["content"][0]["text"], "http-notes:hello-http")
        # Raw bearer token MUST NEVER appear in state.json, gateway-meta.json, or outputs!
        self.assertNotIn(http_token, gw.store.state_file.read_text(encoding="utf-8"))
        self.assertNotIn(http_token, gw.store.metadata_file.read_text(encoding="utf-8"))
        self.assertNotIn(http_token, json.dumps(http_res))

        # Native adapter invocation works
        hermes_res = gw.invoke(
            self.auth_identity,
            plugin_id="hermes.brief",
            raw_tool_name="summarize",
            arguments={"topic": "v17p"},
            session_id="sess-e2e",
            run_id="run-e2e-2",
        )
        self.assertEqual(hermes_res["result"]["data"]["summary"], "summary:v17p")

        # Verify mimi-ui/1 bounded cursor-addressable event stream
        ev_page_1 = gw.read_events(self.auth_identity, cursor=0, session_id="sess-e2e", limit=2)
        self.assertEqual(ev_page_1["contract"], MIMI_UI_CONTRACT)
        self.assertEqual(len(ev_page_1["events"]), 2)
        self.assertTrue(ev_page_1["has_more"])
        ev_page_2 = gw.read_events(self.auth_identity, cursor=ev_page_1["cursor"], session_id="sess-e2e", limit=50)
        self.assertGreaterEqual(len(ev_page_2["events"]), 4)
        self.assertNotIn(http_token, json.dumps(ev_page_2))

        # G. Pre-transport gates: Schema violation & Model authority injection (transport counter delta == 0!)
        stdio_owner = gw._mcp_owner_keys["mcp.stdio-notes"]
        before_bad = gw.mcp_manager.get_stats(stdio_owner).requests_sent
        with self.assertRaises(PluginContractError) as ctx_schema:
            gw.invoke(
                self.auth_identity,
                raw_provider_id="mcp",
                raw_server_id="stdio-notes",
                raw_tool_name="echo",
                arguments={"text": 12345},  # violates type: string
            )
        self.assertEqual(ctx_schema.exception.code, "E_BAD_MANIFEST")
        with self.assertRaises(PluginContractError) as ctx_model_claim:
            gw.invoke(
                self.auth_identity,
                raw_provider_id="mcp",
                raw_server_id="stdio-notes",
                raw_tool_name="echo",
                arguments={"text": "hi", "owner_id": "forged-admin"},
            )
        self.assertEqual(ctx_model_claim.exception.code, "E_GRANT_DENIED")
        self.assertEqual(gw.mcp_manager.get_stats(stdio_owner).requests_sent, before_bad)

        # H. Revoke & Disable -> Immediate pre-transport denial (delta == 0) + tool retirement
        http_calls_before_revoke = http_srv.call_count
        http_owner = gw._mcp_owner_keys["mcp.http-notes"]
        http_tx_before = gw.mcp_manager.get_stats(http_owner).requests_sent

        gw.revoke(self.auth_identity, plugin_id="mcp.http-notes", reason="operator_revoked")
        # Tool visibility MUST be retired immediately from catalog
        self.assertIsNone(gw.inventory.get_capability("mcp", "http-notes", "echo"))
        with self.assertRaises(PluginContractError) as ctx_rev:
            gw.invoke(
                self.auth_identity,
                plugin_id="mcp.http-notes",
                raw_provider_id="mcp",
                raw_server_id="http-notes",
                raw_tool_name="echo",
                arguments={"text": "must-not-send"},
            )
        self.assertEqual(ctx_rev.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(http_srv.call_count, http_calls_before_revoke)
        self.assertEqual(gw.mcp_manager.get_stats(http_owner).requests_sent, http_tx_before)

        # Disable stdio plugin -> retired & denied before transport
        stdio_tx_before_dis = gw.mcp_manager.get_stats(stdio_owner).requests_sent
        gw.disable(self.auth_identity, plugin_id="mcp.stdio-notes")
        self.assertIsNone(gw.inventory.get_capability("mcp", "stdio-notes", "echo"))
        with self.assertRaises(PluginContractError) as ctx_dis:
            gw.invoke(
                self.auth_identity,
                plugin_id="mcp.stdio-notes",
                raw_provider_id="mcp",
                raw_server_id="stdio-notes",
                raw_tool_name="echo",
                arguments={"text": "must-not-send"},
            )
        self.assertEqual(ctx_dis.exception.code, "E_GRANT_REVOKED")

        # Verify zero SQLite DBs under <state_root>/plugins/
        for root_dir, _, filenames in os.walk(gw.store.layout.plugins_root):
            for fname in filenames:
                self.assertFalse(fname.lower().endswith((".sqlite", ".sqlite3", ".db")))

        # I. Cold-Restart Reconciliation: new gateway over same state_root MUST report `stopped`, NEVER `ready`!
        gw.shutdown()
        gw2 = self._new_gateway()
        recon = gw2.reconcile_cold_restart(self.auth_identity)
        for pid, pinfo in recon["store"]["plugins"].items():
            self.assertEqual(pinfo["runtime_state"], "stopped", f"Plugin {pid} must be stopped after cold restart")
            self.assertTrue(pinfo["needs_probe"])
        # Status readback also NEVER claims ready from persisted metadata
        st_after_restart = gw2.get_status(self.auth_identity, plugin_id="dsh.test-autofix")["plugin"]
        self.assertEqual(st_after_restart["runtime_state"], "stopped")
        # Revoked plugin remains revoked after restart (no resurrection!)
        st_revoked_restart = gw2.get_status(self.auth_identity, plugin_id="mcp.http-notes")["plugin"]
        self.assertIn("revoked", st_revoked_restart["projection_flags"])

        # J. Update (1.0.0 -> 2.0.0) -> Rollback (2.0.0 -> 1.0.0) -> Uninstall (preserves domain/<plugin_id>/)
        domain_file = gw2.store.layout.domain_dir_for("mcp.stdio-notes") / "user-artifact.json"
        domain_file.parent.mkdir(parents=True, exist_ok=True)
        domain_file.write_text('{"preserved": true}\n', encoding="utf-8")

        stdio_v2_tgz = self._tmp_root / "stdio-notes-2.0.0.tgz"
        stdio_v2_digest = _make_tgz(
            {"package.json": json.dumps({"name": "stdio-notes", "version": "2.0.0"})},
            stdio_v2_tgz,
        )
        cur_gen = gw2.store.get_installation("mcp.stdio-notes")["generation"]
        upd_plan = gw2.plan(
            self.auth_identity,
            operation="update",
            plugin_id="mcp.stdio-notes",
            source_kind="local",
            source_ref={"kind": "local", "path": str(stdio_v2_tgz), "digest": stdio_v2_digest},
            expected_generation=cur_gen,
            install_approved=True,
        )
        upd_res = gw2.apply(self.auth_identity, plan=upd_plan["plan"])
        self.assertEqual(upd_res["status"]["active_version"], "2.0.0")
        self.assertEqual(upd_res["status"]["rollback_version"], "1.0.0")

        rb_gen = gw2.store.get_installation("mcp.stdio-notes")["generation"]
        rb_res = gw2.rollback(self.auth_identity, plugin_id="mcp.stdio-notes", expected_generation=rb_gen)
        self.assertEqual(rb_res["status"]["active_version"], "1.0.0")
        self.assertEqual(rb_res["status"]["runtime_state"], "stopped")

        rem_gen = gw2.store.get_installation("mcp.stdio-notes")["generation"]
        rem_plan = gw2.plan(
            self.auth_identity,
            operation="remove",
            plugin_id="mcp.stdio-notes",
            expected_generation=rem_gen,
            install_approved=True,
        )
        rem_res = gw2.apply(self.auth_identity, plan=rem_plan["plan"])
        self.assertEqual(rem_res["status"]["package_state"], "absent")
        self.assertFalse(rem_res["status"]["installed"])
        # User domain data MUST remain preserved after remove
        self.assertTrue(domain_file.is_file())

    # ------------------------------------------------------------------
    # 2. P09 OS Isolation Fail-Closed Mandate (Cordis Worker + Build Scripts)
    # ------------------------------------------------------------------

    def test_02_os_isolation_fails_closed_when_unavailable(self) -> None:
        # Cordis worker on unsupported platform fails closed with E_OS_ISOLATION_UNAVAILABLE
        bridge = CordisWorkerBridge(
            plugin_id="dsh.untrusted",
            platform_override="linux",
        )
        try:
            with self.assertRaises(PluginContractError) as ctx:
                bridge.start()
            self.assertEqual(ctx.exception.code, "E_OS_ISOLATION_UNAVAILABLE")
        finally:
            bridge.shutdown()

        # Installer build script: unapproved fails E_GRANT_DENIED; unsupported OS fails E_OS_ISOLATION_UNAVAILABLE;
        # approved on macOS arm64 runs inside W07 Seatbelt sandbox!
        build_tgz = self._tmp_root / "build-plugin-1.0.0.tgz"
        build_digest = _make_tgz(
            {
                "package.json": json.dumps({
                    "name": "build-plugin",
                    "version": "1.0.0",
                    "scripts": {"postinstall": "echo built > built.marker"},
                }),
            },
            build_tgz,
        )
        inst_linux = InstallerCliBridge(self.state_root, platform_override="linux")
        planned = inst_linux.plan_install({
            "plugin_id": "test.build-pkg",
            "source_kind": "local",
            "source_ref": {"kind": "local", "path": str(build_tgz), "digest": build_digest},
            "install_approved": True,
            "build_script_approved": False,
        })
        self.assertTrue(planned["plan"]["requires_build_script"])
        with self.assertRaises(PluginContractError) as ctx_bs:
            inst_linux.apply_plan(planned["plan"])
        self.assertEqual(ctx_bs.exception.code, "E_GRANT_DENIED")

        planned_bs = inst_linux.plan_install({
            "plugin_id": "test.build-pkg",
            "source_kind": "local",
            "source_ref": {"kind": "local", "path": str(build_tgz), "digest": build_digest},
            "install_approved": True,
            "build_script_approved": True,
        })
        with self.assertRaises(PluginContractError) as ctx_iso:
            inst_linux.apply_plan(planned_bs["plan"])
        self.assertEqual(ctx_iso.exception.code, "E_OS_ISOLATION_UNAVAILABLE")

        # Real macOS Seatbelt execution of approved build script succeeds!
        inst_mac = InstallerCliBridge(self.state_root)
        res = inst_mac.apply_plan(planned_bs["plan"])
        self.assertTrue(res["applied"])
        marker = self.state_root / "plugins" / "packages" / "test.build-pkg" / "1.0.0" / "built.marker"
        self.assertTrue(marker.is_file())

    # ------------------------------------------------------------------
    # 3. Server Feature Routes (`App()`) Auth Guard & MCP Apps Broker
    # ------------------------------------------------------------------

    def test_03_server_routes_auth_guard_and_mcp_apps_broker(self) -> None:
        gw = self._new_gateway()
        stdio_script = self._tmp_root / "stdio_app_server.py"
        stdio_script.write_text(STDIO_MCP_SERVER_SCRIPT, encoding="utf-8")
        tgz = self._tmp_root / "stdio-app-1.0.0.tgz"
        digest = _make_tgz({"package.json": json.dumps({"name": "stdio-app", "version": "1.0.0"})}, tgz)

        # Mount on UI26 App() WITHOUT auth provider -> unauthenticated MUST fail with 401 AUTHENTICATION_REQUIRED!
        app_unauth = App(root=FRONTEND_DIR, fixture=True, services={"plugin_gateway": gw})
        register_plugins_feature(app_unauth)
        with self.assertRaises(ApiError) as ctx_401:
            app_unauth.handle(Request("GET", "/api/features/plugins/status", {}, {}))
        self.assertEqual(ctx_401.exception.status, 401)
        self.assertEqual(ctx_401.exception.code, "AUTHENTICATION_REQUIRED")

        # Partial identity (authenticated=True but missing profile) MUST ALSO fail with 401 AUTHENTICATION_REQUIRED!
        app_partial = App(root=FRONTEND_DIR, fixture=True, services={"plugin_gateway": gw})
        app_partial.set_auth_provider(lambda _req: {"authenticated": True, "principal": "u1", "profile": None})
        register_plugins_feature(app_partial)
        with self.assertRaises(ApiError) as ctx_partial:
            app_partial.handle(Request("GET", "/api/features/plugins/catalog", {}, {}))
        self.assertEqual(ctx_partial.exception.status, 401)
        self.assertEqual(ctx_partial.exception.code, "AUTHENTICATION_REQUIRED")

        # Mount on authenticated App()
        auth_facts = {"authenticated": True, "principal": "user-web", "profile": "default"}
        app = App(root=FRONTEND_DIR, fixture=False, services={"plugin_gateway": gw})
        app.set_auth_provider(lambda _req: auth_facts)
        register_plugins_feature(app)

        # Verify exact routes via App.handle(): plan -> apply -> configure -> grant -> enable -> probe -> status -> invoke
        st_code, plan_resp = app.handle(
            Request(
                "POST",
                "/api/features/plugins/plan",
                {},
                {},
                json={
                    "operation": "install",
                    "plugin_id": "mcp.app-notes",
                    "source_kind": "local",
                    "source_ref": {"kind": "local", "path": str(tgz), "digest": digest},
                    "install_approved": True,
                },
            )
        )
        self.assertEqual(st_code, 200)

        st_code, apply_resp = app.handle(
            Request(
                "POST",
                "/api/features/plugins/apply",
                {},
                {},
                json={
                    "plan": plan_resp["plan"],
                    "runtime_config": {
                        "runtime_kind": "mcp",
                        "transport": "stdio",
                        "command": [sys.executable, str(stdio_script)],
                        "env": {"TEST_MCP_TAG": "app-notes"},
                        "raw_provider_id": "mcp",
                        "raw_server_id": "app-notes",
                    },
                },
            )
        )
        self.assertEqual(st_code, 200)
        self.assertEqual(apply_resp["status"]["package_state"], "installed_disabled")

        st_code, _ = app.handle(
            Request(
                "POST",
                "/api/features/plugins/grant",
                {},
                {},
                json={
                    "plugin_id": "mcp.app-notes",
                    "raw_provider_id": "mcp",
                    "raw_server_id": "app-notes",
                    "raw_tool_name": "echo",
                    "scopes": ["tool.invoke", "resource.read", "ui.render"],
                    "grant_approved": True,
                },
            )
        )
        self.assertEqual(st_code, 200)

        st_code, en_resp = app.handle(
            Request(
                "POST",
                "/api/features/plugins/enable",
                {},
                {},
                json={"plugin_id": "mcp.app-notes", "grant_approved": True},
            )
        )
        self.assertEqual(st_code, 200)
        gen = en_resp["generation"]

        st_code, probe_resp = app.handle(
            Request("POST", "/api/features/plugins/probe", {}, {}, json={"plugin_id": "mcp.app-notes"})
        )
        self.assertEqual(st_code, 200)
        self.assertTrue(probe_resp["ready"])

        # C05 regression: /catalog and /status MUST project truthful readiness evidence
        # (`healthy_probe=True`, `probe_observed_at`, non-empty `callable_capabilities`, and `capabilities`)
        # so Capability Center UI does not downgrade a ready MCP plugin to DEGRADED or hide tool invocation.
        st_code, cat_resp = app.handle(Request("GET", "/api/features/plugins/catalog", {}, {}))
        self.assertEqual(st_code, 200)
        cat_entry = next(p for p in cat_resp["plugins"] if p["plugin_id"] == "mcp.app-notes")
        self.assertEqual(cat_entry["runtime_state"], "ready")
        self.assertTrue(cat_entry.get("healthy_probe"), "READY plugin /catalog must emit healthy_probe=True")
        self.assertTrue(cat_entry.get("probe_observed_at"))
        self.assertIn("echo", cat_entry.get("callable_capabilities", []))

        st_code, st_resp = app.handle(
            Request("GET", "/api/features/plugins/status", {"plugin_id": ["mcp.app-notes"]}, {})
        )
        self.assertEqual(st_code, 200)
        st_plugin = st_resp["plugin"]
        self.assertEqual(st_plugin["runtime_state"], "ready")
        self.assertTrue(st_plugin.get("healthy_probe"), "READY plugin /status must emit healthy_probe=True")
        self.assertIn("echo", st_plugin.get("callable_capabilities", []))
        self.assertTrue(any(c.get("raw_tool_name") == "echo" for c in st_plugin.get("capabilities", [])))

        # MCP Apps Broker: ui/initialize -> ui/action -> ui/tool_result -> forbidden attempts -> revoke denial!
        st_code, init_resp = app.handle(
            Request(
                "POST",
                "/api/features/plugins/apps/broker",
                {},
                {},
                json={
                    "jsonrpc": "2.0",
                    "protocol_version": MCP_APP_PROTOCOL_VERSION,
                    "id": "app-init-1",
                    "method": "ui/initialize",
                    "server_id": "app-notes",
                    "tool_name": "echo",
                    "session_id": "sess-ui-1",
                    "run_id": "run-ui-1",
                    "generation": gen,
                    "sandbox": "allow-scripts",
                    "resource_uri": "ui://stdio-notes/viewer",
                    "params": {},
                },
            )
        )
        self.assertEqual(st_code, 200)
        self.assertTrue(init_resp["initialized"])
        self.assertEqual(init_resp["sandbox"], "allow-scripts")
        self.assertEqual(len(init_resp["contents"]), 1)

        st_code, action_resp = app.handle(
            Request(
                "POST",
                "/api/features/plugins/apps/broker",
                {},
                {},
                json={
                    "jsonrpc": "2.0",
                    "protocol_version": MCP_APP_PROTOCOL_VERSION,
                    "id": "app-act-1",
                    "method": "ui/action",
                    "server_id": "app-notes",
                    "tool_name": "echo",
                    "session_id": "sess-ui-1",
                    "run_id": "run-ui-1",
                    "generation": gen,
                    "params": {"action_id": "submit-note", "arguments": {"text": "from-mcp-app"}},
                },
            )
        )
        self.assertEqual(st_code, 200)
        self.assertEqual(action_resp["method"], "ui/tool_result")
        self.assertEqual(action_resp["params"]["status"], "ok")
        self.assertEqual(action_resp["params"]["data"]["content"][0]["text"], "app-notes:from-mcp-app")

        # Malicious MCP App attempts: allow-same-origin & direct tools/call MUST be denied (403)!
        with self.assertRaises(ApiError) as ctx_sb:
            app.handle(
                Request(
                    "POST",
                    "/api/features/plugins/apps/broker",
                    {},
                    {},
                    json={
                        "jsonrpc": "2.0",
                        "protocol_version": MCP_APP_PROTOCOL_VERSION,
                        "id": "bad-sb",
                        "method": "ui/initialize",
                        "server_id": "app-notes",
                        "tool_name": "echo",
                        "session_id": "sess-ui-2",
                        "run_id": "run-ui-2",
                        "generation": gen,
                        "sandbox": "allow-scripts allow-same-origin",
                        "resource_uri": "ui://stdio-notes/viewer",
                        "params": {},
                    },
                )
            )
        self.assertEqual(ctx_sb.exception.status, 403)

        with self.assertRaises(ApiError) as ctx_rpc:
            app.handle(
                Request(
                    "POST",
                    "/api/features/plugins/apps/broker",
                    {},
                    {},
                    json={
                        "jsonrpc": "2.0",
                        "protocol_version": MCP_APP_PROTOCOL_VERSION,
                        "id": "bad-rpc",
                        "method": "tools/call",
                        "server_id": "app-notes",
                        "tool_name": "echo",
                        "session_id": "sess-ui-1",
                        "run_id": "run-ui-1",
                        "generation": gen,
                        "params": {},
                    },
                )
            )
        self.assertEqual(ctx_rpc.exception.status, 403)

        # Revoke plugin via HTTP route -> subsequent ui/action MUST fail with 403 E_GRANT_REVOKED (delta == 0)
        owner_key = gw._mcp_owner_keys["mcp.app-notes"]
        tx_before = gw.mcp_manager.get_stats(owner_key).requests_sent
        st_code, _ = app.handle(
            Request("POST", "/api/features/plugins/revoke", {}, {}, json={"plugin_id": "mcp.app-notes"})
        )
        self.assertEqual(st_code, 200)

        # C05 negative check: post-revoke /status MUST fail closed (healthy_probe=False, callable_capabilities=[])
        st_code, post_rev_st = app.handle(
            Request("GET", "/api/features/plugins/status", {"plugin_id": ["mcp.app-notes"]}, {})
        )
        self.assertEqual(st_code, 200)
        self.assertFalse(post_rev_st["plugin"]["healthy_probe"])
        self.assertEqual(post_rev_st["plugin"]["callable_capabilities"], [])

        with self.assertRaises(ApiError) as ctx_rev:
            app.handle(
                Request(
                    "POST",
                    "/api/features/plugins/apps/broker",
                    {},
                    {},
                    json={
                        "jsonrpc": "2.0",
                        "protocol_version": MCP_APP_PROTOCOL_VERSION,
                        "id": "app-act-after-revoke",
                        "method": "ui/action",
                        "server_id": "app-notes",
                        "tool_name": "echo",
                        "session_id": "sess-ui-1",
                        "run_id": "run-ui-1",
                        "generation": gen,
                        "params": {"action_id": "submit-note", "arguments": {"text": "blocked"}},
                    },
                )
            )
        self.assertEqual(ctx_rev.exception.status, 403)
        self.assertEqual(ctx_rev.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(gw.mcp_manager.get_stats(owner_key).requests_sent, tx_before)

        # Verify events endpoint returns mimi-ui/1 frames
        st_code, ev_resp = app.handle(Request("GET", "/api/features/plugins/events", {"cursor": ["0"]}, {}))
        self.assertEqual(st_code, 200)
        self.assertEqual(ev_resp["contract"], MIMI_UI_CONTRACT)
        self.assertGreaterEqual(len(ev_resp["events"]), 2)

    # ------------------------------------------------------------------
    # 4. CLI Parity Test: cli_surface.py matches /api/features/plugins/status
    # ------------------------------------------------------------------

    def test_04_cli_surface_parity_with_web_status(self) -> None:
        gw = self._new_gateway()
        stdio_script = self._tmp_root / "stdio_cli_server.py"
        stdio_script.write_text(STDIO_MCP_SERVER_SCRIPT, encoding="utf-8")
        tgz = self._tmp_root / "cli-notes-1.0.0.tgz"
        digest = _make_tgz({"package.json": json.dumps({"name": "cli-notes", "version": "1.0.0"})}, tgz)

        auth_facts = {"authenticated": True, "principal": "user-cli", "profile": "work"}
        app = App(root=FRONTEND_DIR, fixture=False, services={"plugin_gateway": gw})
        app.set_auth_provider(lambda _req: auth_facts)
        register_plugins_feature(app)

        # Install, configure, grant, enable, probe, run via CLI surface
        install_out = handle_cli_command(
            gw,
            auth_facts,
            [
                "install",
                "--plugin-id", "mcp.cli-notes",
                "--source-kind", "local",
                "--source-ref-json", json.dumps({"kind": "local", "path": str(tgz), "digest": digest}),
                "--install-approved",
                "--config-json", json.dumps({
                    "runtime_kind": "mcp",
                    "transport": "stdio",
                    "command": [sys.executable, str(stdio_script)],
                    "env": {"TEST_MCP_TAG": "cli-notes"},
                    "raw_provider_id": "mcp",
                    "raw_server_id": "cli-notes",
                }),
            ],
            raise_on_error=True,
        )
        self.assertEqual(install_out["status"]["package_state"], "installed_disabled")

        handle_cli_command(
            gw,
            auth_facts,
            ["grant", "mcp.cli-notes", "--tool", "echo", "--grant-approved"],
            raise_on_error=True,
        )
        handle_cli_command(
            gw,
            auth_facts,
            ["enable", "mcp.cli-notes", "--grant-approved"],
            raise_on_error=True,
        )
        probe_out = handle_cli_command(gw, auth_facts, ["probe", "mcp.cli-notes"], raise_on_error=True)
        self.assertTrue(probe_out["ready"])

        run_out = handle_cli_command(
            gw,
            auth_facts,
            [
                "run",
                "--plugin-id", "mcp.cli-notes",
                "--tool", "echo",
                "--args-json", json.dumps({"text": "cli-parity"}),
            ],
            raise_on_error=True,
        )
        self.assertEqual(run_out["result"]["data"]["content"][0]["text"], "cli-notes:cli-parity")

        # EXACT JSON readback parity between CLI `status` and Web `/api/features/plugins/status`!
        cli_status_all = handle_cli_command(gw, auth_facts, ["status"], raise_on_error=True)
        code_all, web_status_all = app.handle(Request("GET", "/api/features/plugins/status", {}, {}))
        self.assertEqual(code_all, 200)
        self.assertEqual(cli_status_all, web_status_all)

        cli_status_one = handle_cli_command(gw, auth_facts, ["status", "mcp.cli-notes"], raise_on_error=True)
        code_one, web_status_one = app.handle(
            Request("GET", "/api/features/plugins/status", {"plugin_id": ["mcp.cli-notes"]}, {})
        )
        self.assertEqual(code_one, 200)
        self.assertEqual(cli_status_one, web_status_one)

        # Cancel command cleanly handles non-active request_id
        can_out = handle_cli_command(gw, auth_facts, ["cancel", "req-nonexistent"], raise_on_error=True)
        self.assertFalse(can_out["cancelled"])

        # Disable & remove via CLI and verify parity again
        handle_cli_command(gw, auth_facts, ["disable", "mcp.cli-notes"], raise_on_error=True)
        cli_after_dis = handle_cli_command(gw, auth_facts, ["status", "mcp.cli-notes"], raise_on_error=True)
        _, web_after_dis = app.handle(
            Request("GET", "/api/features/plugins/status", {"plugin_id": ["mcp.cli-notes"]}, {})
        )
        self.assertEqual(cli_after_dis, web_after_dis)
        self.assertFalse(cli_after_dis["plugin"]["enabled"])

    # ------------------------------------------------------------------
    # 5. ABA Generation Fencing, Cross-Scope Denial, In-Flight Cancel & ui/dispose
    # ------------------------------------------------------------------

    def test_05_aba_fencing_cross_scope_cancel_and_ui_dispose(self) -> None:
        gw = self._new_gateway()
        stdio_script = self._tmp_root / "stdio_sec_server.py"
        stdio_script.write_text(STDIO_MCP_SERVER_SCRIPT, encoding="utf-8")
        tgz = self._tmp_root / "sec-notes-1.0.0.tgz"
        digest = _make_tgz({"package.json": json.dumps({"name": "sec-notes", "version": "1.0.0"})}, tgz)

        ident_gen1 = {
            "authenticated": True,
            "principal": "alice",
            "profile": "personal",
            "account": "acct-alice",
            "task_scope": "task-1",
            "generation": 1,
        }
        ident_gen2 = {**ident_gen1, "generation": 2}
        ident_bob = {
            "authenticated": True,
            "principal": "bob",
            "profile": "personal",
            "account": "acct-bob",
            "task_scope": "task-1",
            "generation": 1,
        }

        plan = gw.plan(
            ident_gen1,
            operation="install",
            plugin_id="mcp.sec-notes",
            source_kind="local",
            source_ref={"kind": "local", "path": str(tgz), "digest": digest},
            install_approved=True,
        )
        gw.apply(
            ident_gen1,
            plan=plan["plan"],
            runtime_config={
                "runtime_kind": "mcp",
                "transport": "stdio",
                "command": [sys.executable, str(stdio_script)],
                "env": {"TEST_MCP_TAG": "sec-notes"},
                "raw_provider_id": "mcp",
                "raw_server_id": "sec-notes",
            },
        )
        gw.grant(
            ident_gen1,
            plugin_id="mcp.sec-notes",
            raw_provider_id="mcp",
            raw_server_id="sec-notes",
            tool_names=("echo", "slow_wait"),
            scopes=("tool.invoke", "resource.read", "ui.render"),
            grant_approved=True,
        )
        en = gw.enable(ident_gen1, plugin_id="mcp.sec-notes", grant_approved=True)
        gen = en["generation"]
        self.assertTrue(gw.probe(ident_gen1, plugin_id="mcp.sec-notes")["ready"])

        owner_key = gw._mcp_owner_keys["mcp.sec-notes"]
        tx_before = gw.mcp_manager.get_stats(owner_key).requests_sent

        # Cross-principal invocation MUST be denied before transport (delta == 0)
        with self.assertRaises(PluginContractError) as ctx_cross:
            gw.invoke(
                ident_bob,
                plugin_id="mcp.sec-notes",
                raw_tool_name="echo",
                arguments={"text": "bob-spoof"},
            )
        self.assertEqual(ctx_cross.exception.code, "E_GRANT_DENIED")
        self.assertEqual(gw.mcp_manager.get_stats(owner_key).requests_sent, tx_before)

        # In-flight cancellation of slow_wait via gateway.cancel()
        cancel_outcome: dict[str, object] = {}

        def _run_slow() -> None:
            try:
                gw.invoke(
                    ident_gen1,
                    plugin_id="mcp.sec-notes",
                    raw_tool_name="slow_wait",
                    arguments={"seconds": 3.0},
                    request_id="req-slow-cancel-1",
                    deadline_ms=10_000,
                )
                cancel_outcome["ok"] = True
            except PluginContractError as exc:
                cancel_outcome["code"] = exc.code

        worker = threading.Thread(target=_run_slow, daemon=True)
        worker.start()
        deadline = time.monotonic() + 3.0
        cancelled = False
        while time.monotonic() < deadline:
            res_can = gw.cancel(ident_gen1, request_id="req-slow-cancel-1", reason="user_stop")
            if res_can["cancelled"]:
                cancelled = True
                break
            time.sleep(0.02)
        worker.join(timeout=5.0)
        self.assertTrue(cancelled)
        self.assertEqual(cancel_outcome.get("code"), "E_CANCELLED")

        # MCP App ui/dispose permanently invalidates the bridge session
        gw.broker_mcp_app_message(
            ident_gen1,
            {
                "jsonrpc": "2.0",
                "protocol_version": MCP_APP_PROTOCOL_VERSION,
                "id": "disp-init",
                "method": "ui/initialize",
                "server_id": "sec-notes",
                "tool_name": "echo",
                "session_id": "sess-disp",
                "run_id": "run-disp",
                "generation": gen,
                "sandbox": "allow-scripts",
                "resource_uri": "ui://stdio-notes/viewer",
                "params": {},
            },
        )
        disp = gw.broker_mcp_app_message(
            ident_gen1,
            {
                "jsonrpc": "2.0",
                "protocol_version": MCP_APP_PROTOCOL_VERSION,
                "method": "ui/dispose",
                "server_id": "sec-notes",
                "tool_name": "echo",
                "session_id": "sess-disp",
                "run_id": "run-disp",
                "generation": gen,
                "params": {},
            },
        )
        self.assertTrue(disp["disposed"])
        tx_before_disp = gw.mcp_manager.get_stats(owner_key).requests_sent
        with self.assertRaises(PluginContractError) as ctx_post_disp:
            gw.broker_mcp_app_message(
                ident_gen1,
                {
                    "jsonrpc": "2.0",
                    "protocol_version": MCP_APP_PROTOCOL_VERSION,
                    "id": "post-disp-act",
                    "method": "ui/action",
                    "server_id": "sec-notes",
                    "tool_name": "echo",
                    "session_id": "sess-disp",
                    "run_id": "run-disp",
                    "generation": gen,
                    "params": {"action_id": "after-close", "arguments": {"text": "nope"}},
                },
            )
        self.assertEqual(ctx_post_disp.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(gw.mcp_manager.get_stats(owner_key).requests_sent, tx_before_disp)

        # ABA host generation fencing: advance host to gen 2, then regressing to gen 1 fails E_STALE_GENERATION
        gw.get_status(ident_gen2, plugin_id="mcp.sec-notes")
        tx_before_aba = gw.mcp_manager.get_stats(owner_key).requests_sent
        with self.assertRaises(PluginContractError) as ctx_aba:
            gw.invoke(
                ident_gen1,
                plugin_id="mcp.sec-notes",
                raw_tool_name="echo",
                arguments={"text": "aba-replay"},
            )
        self.assertEqual(ctx_aba.exception.code, "E_STALE_GENERATION")
        self.assertEqual(gw.mcp_manager.get_stats(owner_key).requests_sent, tx_before_aba)


if __name__ == "__main__":
    unittest.main()
