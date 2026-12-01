"""Real-transport integration tests for VNext18 Bounded Parallel Official MCP 277-Candidate Audit.

Proves against REAL local Streamable HTTP and REAL Stdio JSON-RPC 2.0 MCP servers:
1. Bounded parallelism (`max_concurrency` strictly enforced, concurrent targets run in parallel).
2. Standard MCP `initialize` -> `tools/list` -> `resources/list` -> `resources/read` (`ui://`)
   -> `tools/call` works WITHOUT hand-written vertical contracts.
3. Exact five-state honesty separation:
   - `OFFICIAL_MCP_READY`: ONLY when official_mcp + live auth/public + tools + call + independent readback OK.
   - `WAIT_AUTH`: HTTP 401/403 OR missing Vault credential (zero fabricated tokens).
   - `UNAVAILABLE`: protocol-connected WITHOUT independent readback, failed readback, or unreachable endpoint.
   - `NON_OFFICIAL`: community_mcp server (NEVER promoted to OFFICIAL_MCP_READY even with readback).
   - `LOCAL_DEMO_ONLY`: ext-apps demo server (ALWAYS segregated outside the 277 commercial denominator).
4. Full 277-candidate denominator preservation (`total_candidates == 277`, `omitted == []`,
   `demo_apps_count == 15` strictly separated from 277).
5. `NativeServiceRegistry.bind_mcp_server` / `execute_bound_mcp_tool` / `verify_independent_readback`
   with MGRS G09 grant enforcement and hard-excluded / channel-only rejection.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from typing import Any

from adapters.plugin_gateway.mcp import (
    BoundedMcpServerTarget,
    BoundedParallelMcpAuditor,
    MCP_AUDIT_STATES,
    McpServerConfig,
    ReadbackVerification,
    audit_277_official_mcp_candidates,
)
from deploy.mimi_cli.native_service_registry import (
    ChannelHistoryAccessDenied,
    GrantRequiredError,
    NativeServiceRegistry,
    ServiceExcludedError,
)


STDIO_MCP_SERVER_SCRIPT = r"""
import json, sys

while True:
    line = sys.stdin.readline()
    if not line:
        break
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "notifications/initialized":
        continue
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "stdio-mcp-test-server", "version": "1.0.0"},
            },
        }
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "query_inventory",
                        "description": "Read-only catalog query",
                        "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
                    }
                ]
            },
        }
    elif method == "resources/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "resources": [
                    {
                        "uri": "ui://stdio-demo/view.html",
                        "name": "Demo View",
                        "mimeType": "text/html;profile=mcp-app",
                    }
                ]
            },
        }
    elif method == "resources/read":
        uri = params.get("uri", "")
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": "<!doctype html><html><body>MCP App View</body></html>",
                    }
                ]
            },
        }
    elif method == "tools/call":
        args = params.get("arguments") or {}
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps({"query": args.get("q", ""), "items": ["item-1"]})}],
                "structuredContent": {"query": args.get("q", ""), "items": ["item-1"]},
            },
        }
    else:
        resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


def _start_http_mcp_server(
    *,
    require_bearer: str | None = None,
    server_name: str = "http-mcp-server",
    delay_s: float = 0.0,
    ui_uri: str | None = "ui://official-shop/mcp-app.html",
    oracle_state: dict[str, Any] | None = None,
) -> tuple[ThreadingHTTPServer, str, threading.Thread]:
    state = oracle_state if oracle_state is not None else {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_DELETE(self) -> None:
            self.send_response(200)
            self.end_headers()

        def do_POST(self) -> None:
            if delay_s > 0:
                time.sleep(delay_s)
            if require_bearer is not None:
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {require_bearer}":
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
            req_id = msg.get("id")
            method = msg.get("method")
            params = msg.get("params") or {}

            if method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return

            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}, "resources": {}},
                        "serverInfo": {"name": server_name, "version": "2.1.0"},
                    },
                }
            elif method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {
                                "name": "search_catalog",
                                "description": "Search catalog",
                                "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
                            },
                            {
                                "name": "metadata_only_tool",
                                "description": "Returns only ok:true metadata",
                                "inputSchema": {"type": "object"},
                            },
                        ]
                    },
                }
            elif method == "resources/list":
                resources = []
                if ui_uri:
                    resources.append({
                        "uri": ui_uri,
                        "name": "Official Shop UI",
                        "mimeType": "text/html;profile=mcp-app",
                    })
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {"resources": resources}}
            elif method == "resources/read":
                uri = params.get("uri", ui_uri or "")
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": f"<!doctype html><title>{server_name}</title>",
                            }
                        ]
                    },
                }
            elif method == "tools/call":
                tool_name = params.get("name")
                args = params.get("arguments") or {}
                if tool_name == "metadata_only_tool":
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"ok": True, "status": "OK"}}
                else:
                    nonce = str(args.get("nonce") or "n-1")
                    state["last_query"] = args.get("q", "")
                    state["last_nonce"] = nonce
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps({"items": ["sku-42"], "nonce": nonce})}],
                            "structuredContent": {"items": ["sku-42"], "nonce": nonce},
                        },
                    }
            else:
                resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}

            encoded = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", f"sess-{server_name}")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, f"http://127.0.0.1:{port}/mcp", thread


class V18Mcp277ParallelAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._servers: list[ThreadingHTTPServer] = []
        self._tmp = tempfile.TemporaryDirectory(prefix="v18-mcp-audit-")
        self._stdio_script = Path(self._tmp.name) / "stdio_server.py"
        self._stdio_script.write_text(STDIO_MCP_SERVER_SCRIPT, encoding="utf-8")

    def tearDown(self) -> None:
        for srv in self._servers:
            srv.shutdown()
            srv.server_close()
        self._tmp.cleanup()

    def _make_http_config(
        self,
        server_id: str,
        url: str,
        *,
        bearer: str | None = None,
    ) -> McpServerConfig:
        resolver = (lambda _ctx: {"Authorization": f"Bearer {bearer}"}) if bearer else None
        return McpServerConfig(
            scope_key="audit-scope",
            connection_key=f"conn-{server_id}",
            raw_provider_id="official",
            raw_server_id=server_id,
            transport="streamable_http",
            url=url,
            credential_resolver=resolver,
            startup_timeout_s=5.0,
            request_timeout_s=5.0,
            close_timeout_s=2.0,
        )

    def _make_stdio_config(self, server_id: str) -> McpServerConfig:
        return McpServerConfig(
            scope_key="audit-scope",
            connection_key=f"conn-{server_id}",
            raw_provider_id="stdio",
            raw_server_id=server_id,
            transport="stdio",
            command=(sys.executable, "-u", str(self._stdio_script)),
            startup_timeout_s=5.0,
            request_timeout_s=5.0,
            close_timeout_s=2.0,
        )

    def test_bounded_parallel_five_state_separation_and_independent_readback(self) -> None:
        oracle_state: dict[str, Any] = {}
        srv_ok, url_ok, _ = _start_http_mcp_server(
            server_name="shopify-official",
            delay_s=0.05,
            oracle_state=oracle_state,
        )
        srv_auth, url_auth, _ = _start_http_mcp_server(
            require_bearer="live-secret-token",
            server_name="github-official",
            delay_s=0.05,
        )
        srv_proto_only, url_proto_only, _ = _start_http_mcp_server(
            server_name="alibaba-proto-only",
            delay_s=0.05,
        )
        self._servers.extend([srv_ok, srv_auth, srv_proto_only])

        def independent_oracle(call_res: dict[str, Any], _meta: dict[str, Any]) -> ReadbackVerification:
            sc = call_res.get("structuredContent") or {}
            matched = (
                oracle_state.get("last_nonce") == "verify-991"
                and sc.get("nonce") == "verify-991"
                and sc.get("items") == ["sku-42"]
            )
            return ReadbackVerification(
                verified=matched,
                state="READBACK_OK" if matched else "READBACK_FAILED",
                oracle="independent_server_state_store",
                detail={"observed_nonce": oracle_state.get("last_nonce")},
            )

        def failing_oracle(_call_res: dict[str, Any], _meta: dict[str, Any]) -> ReadbackVerification:
            return ReadbackVerification(
                verified=False,
                state="READBACK_FAILED",
                oracle="independent_server_state_store",
                detail={"mismatch": True},
            )

        targets = [
            # 1. OFFICIAL_MCP_READY: official_mcp + real HTTP MCP + ui:// read + call + independent readback OK
            BoundedMcpServerTarget(
                service_id="shopify_shop",
                config=self._make_http_config("shopify_shop", url_ok),
                provenance="official_mcp",
                auth_mode="public_unauthenticated",
                requires_auth=False,
                auth_present=False,
                probe_tool_name="search_catalog",
                probe_tool_arguments={"q": "keyboard", "nonce": "verify-991"},
                independent_readback=independent_oracle,
            ),
            # 2. WAIT_AUTH via HTTP 401 from live MCP server (no fabricated token)
            BoundedMcpServerTarget(
                service_id="github",
                config=self._make_http_config("github", url_auth, bearer="expired-or-wrong"),
                provenance="official_mcp",
                auth_mode="oauth",
                requires_auth=True,
                auth_present=True,
                probe_tool_name="search_catalog",
            ),
            # 3. WAIT_AUTH pre-wire when credential absent
            BoundedMcpServerTarget(
                service_id="notion",
                config=self._make_http_config("notion", url_auth),
                provenance="official_mcp",
                auth_mode="oauth",
                requires_auth=True,
                auth_present=False,
                probe_tool_name="search_catalog",
            ),
            # 4. UNAVAILABLE: protocol available (initialize + tools/list OK) WITHOUT independent readback
            BoundedMcpServerTarget(
                service_id="alibaba_1688",
                config=self._make_http_config("alibaba_1688", url_proto_only),
                provenance="official_mcp",
                auth_mode="public_unauthenticated",
                requires_auth=False,
                auth_present=False,
                probe_tool_name="search_catalog",
                probe_tool_arguments={"q": "cable"},
                independent_readback=None,
            ),
            # 5. UNAVAILABLE: independent readback explicitly failed
            BoundedMcpServerTarget(
                service_id="caiyun_weather",
                config=self._make_http_config("caiyun_weather", url_proto_only),
                provenance="official_mcp",
                auth_mode="public_unauthenticated",
                requires_auth=False,
                auth_present=False,
                probe_tool_name="search_catalog",
                probe_tool_arguments={"q": "weather"},
                independent_readback=failing_oracle,
            ),
            # 6. NON_OFFICIAL: real stdio community MCP server — NEVER promoted to OFFICIAL_MCP_READY
            BoundedMcpServerTarget(
                service_id="train_12306",
                config=self._make_stdio_config("train_12306"),
                provenance="community_mcp",
                auth_mode="public_unauthenticated",
                requires_auth=False,
                auth_present=False,
                probe_tool_name="query_inventory",
                probe_tool_arguments={"q": "G1"},
                independent_readback=lambda _r, _m: ReadbackVerification(
                    verified=True, state="READBACK_OK", oracle="stdio_oracle"
                ),
            ),
            # 7. LOCAL_DEMO_ONLY: real stdio demo server with ui:// resource
            BoundedMcpServerTarget(
                service_id="map",
                config=self._make_stdio_config("map_demo"),
                provenance="local_demo",
                auth_mode="public_unauthenticated",
                requires_auth=False,
                auth_present=False,
                is_local_demo=True,
                probe_tool_name="query_inventory",
                probe_tool_arguments={"q": "beijing"},
            ),
        ]

        auditor = BoundedParallelMcpAuditor(max_concurrency=3)
        results = auditor.audit_many(targets)

        self.assertLessEqual(auditor.peak_active_concurrency, 3)
        self.assertGreaterEqual(auditor.peak_active_concurrency, 2)
        self.assertEqual(set(results.keys()), {t.service_id for t in targets})

        # Verify all 5 audit states are accurately separated
        r_ready = results["shopify_shop"]
        self.assertEqual(r_ready["audit_state"], "OFFICIAL_MCP_READY")
        self.assertTrue(r_ready["business_ready"])
        self.assertTrue(r_ready["official_mcp_verified"])
        self.assertEqual(r_ready["readback_state"], "READBACK_OK")
        self.assertTrue(any(u["uri"] == "ui://official-shop/mcp-app.html" for u in r_ready["ui_resources_verified"]))

        self.assertEqual(results["github"]["audit_state"], "WAIT_AUTH")
        self.assertFalse(results["github"]["business_ready"])
        self.assertFalse(results["github"]["fabricated_token"])

        self.assertEqual(results["notion"]["audit_state"], "WAIT_AUTH")
        self.assertEqual(results["notion"]["probe_state"], "NOT_PROBED")
        self.assertFalse(results["notion"]["fabricated_token"])

        # Protocol available does NOT impersonate business readiness!
        r_proto = results["alibaba_1688"]
        self.assertEqual(r_proto["audit_state"], "UNAVAILABLE")
        self.assertTrue(r_proto["protocol_available"])
        self.assertFalse(r_proto["business_ready"])
        self.assertFalse(r_proto["official_mcp_verified"])
        self.assertEqual(r_proto["readback_state"], "NOT_VERIFIED")
        self.assertEqual(r_proto["reason"], "protocol_available_without_independent_readback")

        r_rb_fail = results["caiyun_weather"]
        self.assertEqual(r_rb_fail["audit_state"], "UNAVAILABLE")
        self.assertEqual(r_rb_fail["readback_state"], "READBACK_FAILED")
        self.assertFalse(r_rb_fail["business_ready"])

        # Community MCP is ALWAYS NON_OFFICIAL even when stdio protocol + readback succeed
        r_comm = results["train_12306"]
        self.assertEqual(r_comm["audit_state"], "NON_OFFICIAL")
        self.assertTrue(r_comm["protocol_available"])
        self.assertFalse(r_comm["business_ready"])
        self.assertFalse(r_comm["official_mcp_verified"])
        self.assertFalse(r_comm["is_official"])

        # Local demo app is ALWAYS LOCAL_DEMO_ONLY even when stdio protocol + ui:// succeed
        r_demo = results["map"]
        self.assertEqual(r_demo["audit_state"], "LOCAL_DEMO_ONLY")
        self.assertTrue(r_demo["is_local_demo"])
        self.assertFalse(r_demo["business_ready"])
        self.assertTrue(any(u["uri"] == "ui://stdio-demo/view.html" for u in r_demo["ui_resources_verified"]))

    def test_277_full_denominator_never_shrunk_and_15_demo_apps_strictly_separated(self) -> None:
        receipt = audit_277_official_mcp_candidates(
            max_concurrency=8,
            check_remote_entries=False,
        )
        self.assertEqual(receipt["schema"], "v18-final-mcp-277-disposition/1")
        self.assertEqual(receipt["total_candidates"], 277)
        self.assertEqual(receipt["expected_total"], 277)
        self.assertEqual(len(receipt["records"]), 277)
        self.assertEqual(receipt["omitted_candidates"], [])
        self.assertTrue(receipt["denominator_277_preserved"])

        counts = receipt["audit_state_counts"]
        self.assertEqual(set(counts.keys()), set(MCP_AUDIT_STATES))
        self.assertEqual(sum(counts.values()), 277)
        # With no live bound official MCP servers, zero commercial services may falsely claim READY!
        self.assertEqual(counts["OFFICIAL_MCP_READY"], 0)
        # Demo apps must NOT be counted inside the 277 commercial denominator
        self.assertEqual(counts["LOCAL_DEMO_ONLY"], 0)
        # Wait-auth official/SDK services and community non-official services accurately classified
        self.assertGreater(counts["WAIT_AUTH"], 0)
        self.assertEqual(counts["NON_OFFICIAL"], 7)
        self.assertGreater(counts["UNAVAILABLE"], 0)

        # 15 official ext-apps demo apps strictly segregated as LOCAL_DEMO_ONLY
        self.assertEqual(len(receipt["local_demo_apps"]), 15)
        self.assertEqual(receipt["local_demo_apps_audit_state_counts"], {"LOCAL_DEMO_ONLY": 15})
        self.assertTrue(all(d["audit_state"] == "LOCAL_DEMO_ONLY" for d in receipt["local_demo_apps"]))
        self.assertTrue(all(d["counts_toward_277_commercial_denominator"] is False for d in receipt["local_demo_apps"]))

        # All honesty invariants hold
        for name, ok in receipt["honesty_invariants"].items():
            self.assertTrue(ok, f"honesty_invariant failed: {name}")

    def test_native_service_registry_bound_mcp_without_vertical_contract_and_readback_seam(self) -> None:
        oracle_state: dict[str, Any] = {}
        srv, url, _ = _start_http_mcp_server(server_name="notion-official", oracle_state=oracle_state)
        self._servers.append(srv)

        reg = NativeServiceRegistry()

        # Hard-excluded and channel-only services cannot bind MCP servers
        with self.assertRaises(ChannelHistoryAccessDenied):
            reg.bind_mcp_server("wechat", self._make_http_config("wechat", url))
        with self.assertRaises(ServiceExcludedError):
            reg.bind_mcp_server("icbc", self._make_http_config("icbc", url))

        # Bind a Tier-A official MCP service that has NO hand-written vertical contract (e.g. 'calendly')
        reg.bind_mcp_server("calendly", self._make_http_config("calendly", url))

        # MGRS G09 enforced before any MCP transport traffic
        with self.assertRaises(GrantRequiredError):
            reg.execute_bound_mcp_tool("calendly", "search_catalog", {"q": "slots"}, principal="alice", grant_id=None)

        grant_wait = reg.create_grant("alice", "calendly", ["search_catalog"], ttl_seconds=60, max_uses=2)
        wait_res = reg.execute_bound_mcp_tool(
            "calendly",
            "search_catalog",
            {"q": "slots"},
            principal="alice",
            grant_id=grant_wait.grant_id,
        )
        self.assertEqual(wait_res.status, "WAIT_AUTH")
        self.assertEqual(wait_res.auth_state, "WAIT_AUTH")

        # Bind credential ref in Vault; run without independent readback -> OK call, NOT_VERIFIED readback
        reg.set_credential("alice", "calendly", "vault://alice/calendly")
        no_rb_res = reg.execute_bound_mcp_tool(
            "calendly",
            "search_catalog",
            {"q": "slots", "nonce": "cal-1"},
            principal="alice",
            grant_id=grant_wait.grant_id,
        )
        self.assertEqual(no_rb_res.status, "OK")
        self.assertEqual(no_rb_res.probe_state, "PROBED_OK")
        self.assertEqual(no_rb_res.readback_state, "NOT_VERIFIED")
        self.assertFalse(reg.get_record("calendly")["states"]["official_mcp_verified"])

        # Independent readback mismatch marks READBACK_FAILED and keeps official_mcp_verified=False
        fail_rb = reg.verify_independent_readback(
            "calendly",
            action="search_catalog",
            adapter_result=no_rb_res.data,
            verifier=lambda _sid, _act, _res: {"verified": False, "oracle": "calendly_state_check"},
            principal="alice",
        )
        self.assertFalse(fail_rb["verified"])
        self.assertEqual(fail_rb["readback_state"], "READBACK_FAILED")
        self.assertFalse(reg.get_record("calendly")["states"]["official_mcp_verified"])

        # Independent readback match promotes READBACK_OK + official_mcp_verified=True
        ok_rb = reg.verify_independent_readback(
            "calendly",
            action="search_catalog",
            adapter_result=no_rb_res.data,
            verifier=lambda _sid, _act, _res: {
                "verified": oracle_state.get("last_nonce") == "cal-1",
                "oracle": "calendly_state_check",
            },
            principal="alice",
        )
        self.assertTrue(ok_rb["verified"])
        self.assertEqual(ok_rb["readback_state"], "READBACK_OK")
        self.assertTrue(reg.get_record("calendly")["states"]["official_mcp_verified"])


if __name__ == "__main__":
    unittest.main()
