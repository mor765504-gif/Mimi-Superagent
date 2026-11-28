"""V17R W06-2 & W06-3 Side-Effect Idempotency, UNKNOWN Readback & Generation Fence Tests."""
from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timezone
import http.server
import json
from pathlib import Path
import socketserver
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / "core"), str(ROOT / "deploy" / "hermes" / "plugins")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.plugin_gateway.chat_tools import PluginChatToolBridge, make_chat_tool_key
from adapters.plugin_gateway.contracts import HostIdentityRef, PluginContractError
from adapters.plugin_gateway.gateway import UnifiedPluginGateway
from adapters.plugin_gateway.mcp import McpServerConfig, StdioMcpTransport, StreamableHttpMcpTransport
from adapters.plugin_gateway.mcp.models import TransportCounters
from adapters.plugin_gateway.security.credential_broker import CredentialBroker
from adapters.plugin_gateway.security.revocation import RevocationFence
from mimi_orchestration.execution_port import ScopedMcpBridge


class _ControlledWriteMcpServer:
    def __init__(self) -> None:
        self.mode = "ok"
        self.write_count = 0
        self.lock = threading.Lock()
        server_ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method = req.get("method")
                rid = req.get("id")
                if method == "initialize":
                    body = json.dumps({
                        "jsonrpc": "2.0", "id": rid,
                        "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "w06"}},
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if method == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                if method == "tools/list":
                    body = json.dumps({
                        "jsonrpc": "2.0", "id": rid,
                        "result": {"tools": [{
                            "name": "write_record",
                            "description": "Mutating write",
                            "inputSchema": {"type": "object", "properties": {"val": {"type": "string"}}, "required": ["val"]},
                            "annotations": {"readOnlyHint": False, "destructiveHint": True},
                        }]},
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if method == "tools/call":
                    with server_ref.lock:
                        server_ref.write_count += 1
                        cur = server_ref.mode
                    if cur == "disconnect":
                        self.connection.close()
                        return
                    if cur == "timeout":
                        time.sleep(0.5)
                        with suppress(Exception):
                            body = json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": "late"}]}}).encode()
                            self.send_response(200)
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            self.wfile.write(body)
                        return
                    if cur == "bad_json":
                        bad = b'{"jsonrpc":"2.0",CORRUPT'
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(bad)))
                        self.end_headers()
                        self.wfile.write(bad)
                        return
                    if cur == "bad_schema":
                        body = json.dumps({"jsonrpc": "2.0", "id": rid}).encode()  # missing result/error
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    body = json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": "ok"}]}}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.httpd = ThreadedHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _mount_http_mcp_plugin(gw: UnifiedPluginGateway, ident: HostIdentityRef, url: str, pid: str = "w06-mcp") -> None:
    inst_id = f"inst-{pid}"
    gw.store.upsert_installation({
        "installation_id": inst_id, "plugin_id": pid, "generation": 1,
        "package_state": "installed_disabled", "desired_version": "1.0.0",
        "active_version": "1.0.0", "rollback_version": None, "enabled": False,
        "source_kind": "first_party", "source_ref": {"kind": "first_party", "digest": "sha256:" + "0" * 64},
        "projection_flags": [], "installed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    })
    gw.store.save_config(pid, {
        "runtime_kind": "mcp", "transport": "streamable_http", "url": url,
        "raw_provider_id": "mcp", "raw_server_id": pid,
    })
    gw.authority_adapter.register_installation(installation_id=inst_id, plugin_id=pid, version="1.0.0", generation=1, enabled=False)
    gw._hydrate_from_store_cold()
    gw.enable(ident, plugin_id=pid, grant_approved=True)
    gw.grant(ident, plugin_id=pid, raw_provider_id="mcp", raw_server_id=pid, raw_tool_name="write_record", grant_approved=True)
    assert gw.probe(ident, plugin_id=pid)["ready"] is True


def test_w06_2_http_mcp_timeout_bad_json_schema_disconnect_and_durable_request_id_gate(tmp_path: Path):
    srv = _ControlledWriteMcpServer()
    try:
        gw_root = tmp_path / "gw"
        gw = UnifiedPluginGateway(gw_root)
        ident = HostIdentityRef("u1", "default", "acct1", "default", 1)
        _mount_http_mcp_plugin(gw, ident, srv.url)

        # 1) Post-write timeout -> E_UNKNOWN_SIDE_EFFECT, status='unknown', 0 leaked active_calls, ReconciliationRecord
        srv.write_count = 0
        srv.mode = "timeout"
        res_to = gw.invoke(
            ident, plugin_id="w06-mcp", raw_tool_name="write_record",
            arguments={"val": "v1"}, deadline_ms=150, request_id="req-idem-1", raise_on_error=False,
        )
        assert res_to["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
        assert res_to["result"]["status"] == "unknown"
        assert len(gw.revocation_fence.active_calls()) == 0
        assert len(gw.revocation_fence.reconciliation_records(plugin_id="w06-mcp")) == 1
        assert srv.write_count == 1

        # Blind retry with same request_id MUST be blocked (side_effect_count stays 1)
        srv.mode = "ok"
        res_retry = gw.invoke(
            ident, plugin_id="w06-mcp", raw_tool_name="write_record",
            arguments={"val": "v1"}, deadline_ms=1000, request_id="req-idem-1", raise_on_error=False,
        )
        assert res_retry["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
        assert res_retry["result"]["status"] == "unknown"
        assert srv.write_count == 1

        # Cold restart of UnifiedPluginGateway over SAME state_root MUST still enforce durable unknown gate!
        gw_cold = UnifiedPluginGateway(gw_root)
        gw_cold.enable(ident, plugin_id="w06-mcp", grant_approved=True)
        gw_cold.grant(ident, plugin_id="w06-mcp", raw_provider_id="mcp", raw_server_id="w06-mcp", raw_tool_name="write_record", grant_approved=True)
        assert gw_cold.probe(ident, plugin_id="w06-mcp")["ready"] is True
        res_cold_retry = gw_cold.invoke(
            ident, plugin_id="w06-mcp", raw_tool_name="write_record",
            arguments={"val": "v1"}, deadline_ms=1000, request_id="req-idem-1", raise_on_error=False,
        )
        assert res_cold_retry["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
        assert srv.write_count == 1

        # Explicit readback reconciliation ('not_applied') permits controlled retry
        rec_out = gw_cold.reconcile_request_id("req-idem-1", identity=ident, resolved_status="not_applied", evidence={"checked": True, "source": "readback"})
        assert rec_out["retry_permitted"] is True
        res_after_rec = gw_cold.invoke(
            ident, plugin_id="w06-mcp", raw_tool_name="write_record",
            arguments={"val": "v1"}, deadline_ms=1000, request_id="req-idem-1", raise_on_error=False,
        )
        assert res_after_rec["result"]["status"] == "ok"
        assert srv.write_count == 2

        # 2) Post-write bad_json & bad_schema -> E_UNKNOWN_SIDE_EFFECT + ReconciliationRecord + 0 active_calls
        for mode, rid in (("bad_json", "req-bj"), ("bad_schema", "req-bs"), ("disconnect", "req-dc")):
            srv.write_count = 0
            srv.mode = mode
            out = gw.invoke(
                ident, plugin_id="w06-mcp", raw_tool_name="write_record",
                arguments={"val": mode}, deadline_ms=1000, request_id=rid, raise_on_error=False,
            )
            assert out["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT", (mode, out)
            assert out["result"]["status"] == "unknown", (mode, out)
            assert srv.write_count == 1
            assert len(gw.revocation_fence.active_calls()) == 0
            # Re-probe if disconnect marked transport disconnected
            if mode == "disconnect":
                srv.mode = "ok"
                gw.probe(ident, plugin_id="w06-mcp")
    finally:
        srv.close()


def test_w06_2_stdio_mutating_timeout_returns_unknown_side_effect(tmp_path: Path):
    counter = tmp_path / "writes.txt"
    stub = tmp_path / "stdio_stub.py"
    stub.write_text(
        f"""
import json, pathlib, sys, time
c = pathlib.Path({str(counter)!r})
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, rid = msg.get("method"), msg.get("id")
    if m == "initialize":
        print(json.dumps({{"jsonrpc":"2.0","id":rid,"result":{{"protocolVersion":"2025-03-26","capabilities":{{"tools":{{}}}},"serverInfo":{{"name":"s"}}}}}}), flush=True)
    elif m == "tools/call":
        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))
        time.sleep(0.8)
""",
        encoding="utf-8",
    )
    cfg = McpServerConfig(
        scope_key="u1:default", connection_key="c1",
        raw_provider_id="mcp", raw_server_id="stdio1",
        transport="stdio", command=(sys.executable, str(stub)),
        cwd=str(tmp_path), request_timeout_s=0.15,
    )
    st = StdioMcpTransport(cfg, counters=TransportCounters())
    try:
        st.connect(timeout_s=2.0)
        with pytest.raises(PluginContractError) as exc_mut:
            st.request("tools/call", {"name": "w", "arguments": {}}, timeout_s=0.15, mutating=True)
        assert exc_mut.value.code == "E_UNKNOWN_SIDE_EFFECT"
        assert int(counter.read_text()) == 1

        # Non-mutating timeout still raises E_DEADLINE
        with pytest.raises(PluginContractError) as exc_ro:
            st.request("tools/call", {"name": "r", "arguments": {}}, timeout_s=0.15, mutating=False)
        assert exc_ro.value.code == "E_DEADLINE"
    finally:
        st.close(timeout_s=1.0)


def test_w06_2_concurrent_20x_same_request_id_race_executes_exactly_once(tmp_path: Path):
    """20x concurrent threads invoking mutating call with same request_id -> strictly side_effect_count == 1."""
    gw = UnifiedPluginGateway(tmp_path / "race_gw")
    ident = HostIdentityRef("u1", "default", "acct1", "default", 1)
    writes = {"count": 0}
    wlock = threading.Lock()

    class SlowWriteAdapter:
        def probe(self):
            return {"healthy": True}
        def list_capabilities(self):
            return [{
                "raw_name": "charge",
                "description": "Mutating charge",
                "input_schema": {"type": "object", "properties": {"amt": {"type": "integer"}}, "required": ["amt"]},
                "mutating": True,
            }]
        def invoke(self, tool_name, arguments, *, cancel_token=None, timeout_s=10.0):
            time.sleep(0.05)
            with wlock:
                writes["count"] += 1
            return {"ok": True, "charged": arguments["amt"]}

    gw.register_native_adapter(ident, runtime_kind="hermes-native", plugin_id="pay-plug", version="1.0.0", adapter=SlowWriteAdapter())
    gw.enable(ident, plugin_id="pay-plug", grant_approved=True)
    gw.grant(ident, plugin_id="pay-plug", raw_provider_id="hermes-native", raw_server_id="pay-plug", raw_tool_name="charge", grant_approved=True)
    assert gw.probe(ident, plugin_id="pay-plug")["ready"] is True

    barrier = threading.Barrier(20)
    results = []
    rlock = threading.Lock()

    def worker():
        barrier.wait(timeout=5.0)
        res = gw.invoke(
            ident, plugin_id="pay-plug", raw_tool_name="charge",
            arguments={"amt": 100}, request_id="idem-charge-20x", raise_on_error=False,
        )
        with rlock:
            results.append(res)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert len(results) == 20
    assert writes["count"] == 1
    assert len(gw.revocation_fence.active_calls()) == 0


def test_w06_2_credential_broker_mutating_timeout_and_midflight_revoke_unknown(tmp_path: Path):
    """R13.5 + R21.4: CredentialBroker mutating timeout & mid-flight revoke E_CANCELLED -> E_UNKNOWN_SIDE_EFFECT + ReconciliationRecord."""
    fence = RevocationFence()
    broker = CredentialBroker(revocation_fence=fence)
    hi = HostIdentityRef("u1", "default", "acct1", "default", 1)
    broker.store_scoped_credential(
        ref_id="cred_w06", provider="demo", auth_mode="bearer_ref",
        host_identity=hi, installation_id="inst1", plugin_id="demo-plugin",
        grant_id="grant-1", generation=1,
        allowed_endpoints=("http://127.0.0.1:9999/api",), access_token="secret_tok_123456",
    )
    handle = broker.acquire_connection_handle(
        "cred_w06", host_identity=hi, installation_id="inst1", plugin_id="demo-plugin",
        grant_id="grant-1", generation=1, endpoint="http://127.0.0.1:9999/api",
    )
    writes = {"count": 0}

    def timeout_opener(req, timeout):
        writes["count"] += 1
        raise TimeoutError("read timeout after remote write")

    with pytest.raises(PluginContractError) as exc_info:
        broker.invoke_authenticated_http(
            handle, host_identity=hi, url="http://127.0.0.1:9999/api/write",
            method="POST", body=b"{}", mutating=True, http_opener=timeout_opener,
        )
    assert exc_info.value.code == "E_UNKNOWN_SIDE_EFFECT"
    assert writes["count"] == 1
    assert len(fence.active_calls()) == 0
    recs = fence.reconciliation_records(plugin_id="demo-plugin")
    assert len(recs) == 1 and recs[0].status == "unknown"

    # Idempotency of RevocationFence.finalize_unknown
    rec_again = fence.finalize_unknown(recs[0].call_id, reason="duplicate_finalize")
    assert rec_again == recs[0]
    assert len(fence.reconciliation_records(plugin_id="demo-plugin")) == 1

    # R21.4: Mid-flight revoke after mark_dispatched whose cancel raises E_CANCELLED -> E_UNKNOWN_SIDE_EFFECT
    gw2 = UnifiedPluginGateway(tmp_path / "midflight")
    mid_writes = {"count": 0}
    dispatched_ev = threading.Event()
    revoked_ev = threading.Event()

    class MidAdapter:
        def probe(self):
            return {"healthy": True}
        def list_capabilities(self):
            return [{"raw_name": "mutate", "description": "m", "input_schema": {"type": "object"}, "mutating": True}]
        def invoke(self, tool_name, arguments, *, cancel_token=None, timeout_s=10.0):
            mid_writes["count"] += 1
            dispatched_ev.set()
            revoked_ev.wait(timeout=3.0)
            if cancel_token is not None and cancel_token.is_cancelled:
                raise PluginContractError("E_CANCELLED", f"cancelled: {cancel_token.reason}")
            return {"ok": True}

    gw2.register_native_adapter(hi, runtime_kind="hermes-native", plugin_id="mid-plug", version="1.0.0", adapter=MidAdapter())
    gw2.enable(hi, plugin_id="mid-plug", grant_approved=True)
    gm = gw2.grant(hi, plugin_id="mid-plug", raw_provider_id="hermes-native", raw_server_id="mid-plug", raw_tool_name="mutate", grant_approved=True)
    gm_id = gm["grants"][0]["grant_id"]
    assert gw2.probe(hi, plugin_id="mid-plug")["ready"] is True

    holder = {}
    def run_mid():
        holder["res"] = gw2.invoke(
            hi, plugin_id="mid-plug", raw_tool_name="mutate",
            arguments={}, grant_id=gm_id, raise_on_error=False,
        )
    th = threading.Thread(target=run_mid)
    th.start()
    assert dispatched_ev.wait(timeout=3.0)
    gw2.revoke(hi, grant_id=gm_id)
    revoked_ev.set()
    th.join(timeout=3.0)

    assert mid_writes["count"] == 1
    assert holder["res"]["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
    assert holder["res"]["result"]["status"] == "unknown"
    assert len(gw2.revocation_fence.active_calls()) == 0
    assert len(gw2.revocation_fence.reconciliation_records(plugin_id="mid-plug")) == 1


def test_w06_3_scoped_mcp_bridge_and_gateway_enforce_pinned_generation_and_grant_zero_calls(tmp_path: Path):
    """R21.3: ScopedMcpBridge & UnifiedPluginGateway reject stale generation / revoked grant with 0 transport calls."""
    gw = UnifiedPluginGateway(tmp_path / "gen_gw")
    ident = HostIdentityRef("u1", "default", "acct1", "default", 1)
    transport_calls = {"count": 0}

    class CountingAdapter:
        def probe(self):
            return {"healthy": True}
        def list_capabilities(self):
            return [{
                "raw_name": "send_mail",
                "description": "Send email",
                "input_schema": {"type": "object", "properties": {"to": {"type": "string"}}, "required": ["to"]},
                "mutating": True,
            }]
        def invoke(self, tool_name, arguments, *, cancel_token=None, timeout_s=10.0):
            transport_calls["count"] += 1
            return {"ok": True}

    gw.register_native_adapter(ident, runtime_kind="hermes-native", plugin_id="mail-plug", version="1.0.0", adapter=CountingAdapter())
    gw.enable(ident, plugin_id="mail-plug", grant_approved=True)
    g1 = gw.grant(ident, plugin_id="mail-plug", raw_provider_id="hermes-native", raw_server_id="mail-plug", raw_tool_name="send_mail", grant_approved=True)
    assert gw.probe(ident, plugin_id="mail-plug")["ready"] is True
    gen1 = gw.get_status(ident, plugin_id="mail-plug")["plugin"]["generation"]
    g1_id = g1["grants"][0]["grant_id"]
    tool_key = make_chat_tool_key("mail-plug", "hermes-native", "mail-plug", "send_mail")

    bridge = PluginChatToolBridge(gw)
    scoped_pinned = ScopedMcpBridge(bridge, ident, (f"tool:{tool_key}",))
    scoped_pinned.pin_snapshot()

    # Revoke g1 and re-enable/re-grant at higher generation with same tool name
    gw.revoke(ident, grant_id=g1_id)
    gw.enable(ident, plugin_id="mail-plug", grant_approved=True)
    gw.grant(ident, plugin_id="mail-plug", raw_provider_id="hermes-native", raw_server_id="mail-plug", raw_tool_name="send_mail", grant_approved=True)
    assert gw.probe(ident, plugin_id="mail-plug")["ready"] is True
    gen2 = gw.get_status(ident, plugin_id="mail-plug")["plugin"]["generation"]
    assert gen2 > gen1

    # 1) Pinned ScopedMcpBridge fails closed with 0 transport calls
    with pytest.raises(PluginContractError) as exc_pin:
        scoped_pinned.dispatch_scoped_tool(tool_key, {"to": "stale@x.com"})
    assert exc_pin.value.code in ("E_STALE_GENERATION", "E_GRANT_REVOKED")

    # 2) Explicit expected_generation=gen1 / grant_id=g1_id on ScopedMcpBridge fails closed with 0 transport calls
    scoped_fresh = ScopedMcpBridge(bridge, ident, (f"tool:{tool_key}",))
    with pytest.raises(PluginContractError) as exc_gen:
        scoped_fresh.dispatch_scoped_tool(tool_key, {"to": "stale@x.com"}, expected_generation=gen1)
    assert exc_gen.value.code == "E_STALE_GENERATION"
    with pytest.raises(PluginContractError) as exc_grant:
        scoped_fresh.dispatch_scoped_tool(tool_key, {"to": "stale@x.com"}, grant_id=g1_id)
    assert exc_grant.value.code == "E_GRANT_REVOKED"

    # 3) Direct UnifiedPluginGateway.invoke(..., expected_generation=gen1) fails closed with 0 transport calls
    with pytest.raises(PluginContractError) as exc_gw:
        gw.invoke(ident, plugin_id="mail-plug", raw_tool_name="send_mail", arguments={"to": "stale@x.com"}, expected_generation=gen1)
    assert exc_gw.value.code == "E_STALE_GENERATION"
    assert transport_calls["count"] == 0
