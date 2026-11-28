"""V18 W04 gateway, MCP manager, and stdio transport risk remediation tests (H01-H03, H05-H12)."""
from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timezone
import http.server
import json
import os
from pathlib import Path
import socketserver
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.plugin_gateway.contracts import HostIdentityRef, PluginContractError
from adapters.plugin_gateway.gateway import UnifiedPluginGateway
from adapters.plugin_gateway.mcp import (
    AuthCheckRequest,
    CancelToken,
    CanonicalMcpManager,
    McpServerConfig,
    StdioMcpTransport,
)
from adapters.plugin_gateway.mcp.models import TransportCounters


def _mount_http_mcp_plugin(
    gw: UnifiedPluginGateway,
    ident: HostIdentityRef,
    url: str,
    pid: str = "w04-http-mcp",
) -> None:
    inst_id = f"inst-{pid}"
    gw.store.upsert_installation({
        "installation_id": inst_id,
        "plugin_id": pid,
        "generation": 1,
        "package_state": "installed_disabled",
        "desired_version": "1.0.0",
        "active_version": "1.0.0",
        "rollback_version": None,
        "enabled": False,
        "source_kind": "first_party",
        "source_ref": {"kind": "first_party", "digest": "sha256:" + "0" * 64},
        "projection_flags": [],
        "installed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    })
    gw.store.save_config(
        pid,
        {
            "runtime_kind": "mcp",
            "transport": "streamable_http",
            "url": url,
            "raw_provider_id": "mcp",
            "raw_server_id": pid,
        },
    )
    gw.authority_adapter.register_installation(
        installation_id=inst_id,
        plugin_id=pid,
        version="1.0.0",
        generation=1,
        enabled=False,
    )
    gw._hydrate_from_store_cold()
    gw.enable(ident, plugin_id=pid, grant_approved=True)
    gw.grant(
        ident,
        plugin_id=pid,
        raw_provider_id="mcp",
        raw_server_id=pid,
        tool_names=("write_record", "read_record"),
        grant_approved=True,
    )
    assert gw.probe(ident, plugin_id=pid)["ready"] is True


class _W04HttpMcpServer:
    def __init__(self) -> None:
        self.write_count = 0
        self.mode = "ok"
        self.call_started = threading.Event()
        self.release_call = threading.Event()
        self.lock = threading.Lock()
        srv = self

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
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "w04-http"},
                        },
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
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "tools": [
                                {
                                    "name": "write_record",
                                    "description": "Mutating write",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"val": {"type": "string"}},
                                        "required": ["val"],
                                    },
                                    "annotations": {"readOnlyHint": False, "destructiveHint": True},
                                },
                                {
                                    "name": "read_record",
                                    "description": "Read-only query",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"q": {"type": "string"}},
                                    },
                                    "annotations": {"readOnlyHint": True},
                                },
                            ]
                        },
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if method == "tools/call":
                    params = req.get("params") or {}
                    tname = params.get("name")
                    args = params.get("arguments") or {}
                    if tname == "write_record":
                        with srv.lock:
                            srv.write_count += 1
                            mode = srv.mode
                        if mode == "block":
                            srv.call_started.set()
                            srv.release_call.wait(timeout=3.0)
                        elif mode == "timeout":
                            time.sleep(0.4)
                    else:
                        if srv.mode == "block":
                            srv.call_started.set()
                            srv.release_call.wait(timeout=3.0)
                    body = json.dumps({
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {"content": [{"type": "text", "text": f"{tname}:{args}"}]},
                    }).encode()
                    with suppress(Exception):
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
        self.release_call.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def _install_native_mutating_plugin(
    gw: UnifiedPluginGateway,
    ident: HostIdentityRef,
    pid: str = "nat-mut",
) -> dict[str, int]:
    state = {"writes": 0}
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()

    class MutAdapter:
        def __init__(self) -> None:
            self.block = False
            self.fail_on_cancel = False

        def probe(self):
            return {"healthy": True}

        def list_capabilities(self):
            return [
                {
                    "raw_name": "write_op",
                    "description": "Mutating op",
                    "input_schema": {
                        "type": "object",
                        "properties": {"v": {"type": "string"}},
                        "required": ["v"],
                    },
                    "mutating": True,
                },
                {
                    "raw_name": "read_op",
                    "description": "Read-only op",
                    "input_schema": {
                        "type": "object",
                        "properties": {"q": {"type": "string"}},
                    },
                    "mutating": False,
                },
            ]

        def invoke(self, tool_name, arguments, *, cancel_token=None, timeout_s=10.0):
            if tool_name == "write_op":
                with lock:
                    state["writes"] += 1
            if self.block:
                started.set()
                release.wait(timeout=3.0)
                if cancel_token is not None and cancel_token.is_cancelled:
                    raise PluginContractError("E_CANCELLED", f"cancelled: {cancel_token.reason}")
            return {"ok": True, "tool": tool_name, "args": dict(arguments)}

    adapter = MutAdapter()
    gw.register_native_adapter(
        ident,
        runtime_kind="hermes-native",
        plugin_id=pid,
        version="1.0.0",
        adapter=adapter,
    )
    gw.enable(ident, plugin_id=pid, grant_approved=True)
    gw.grant(
        ident,
        plugin_id=pid,
        raw_provider_id="hermes-native",
        raw_server_id=pid,
        tool_names=("write_op", "read_op"),
        grant_approved=True,
    )
    assert gw.probe(ident, plugin_id=pid)["ready"] is True
    state["adapter"] = adapter
    state["started"] = started
    state["release"] = release
    return state


# ----------------------------------------------------------------------
# H01: ensure_connected() closes transport on tools/list failure
# ----------------------------------------------------------------------


def test_h01_ensure_connected_closes_transport_on_tools_list_failure(tmp_path: Path):
    pid_file = tmp_path / "stdio_child.pid"
    script = tmp_path / "fail_tools_list.py"
    script.write_text(
        f"""
import json, os, pathlib, sys
pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, rid = msg.get("method"), msg.get("id")
    if rid is None:
        continue
    if m == "initialize":
        print(json.dumps({{"jsonrpc":"2.0","id":rid,"result":{{"protocolVersion":"2025-03-26","capabilities":{{"tools":{{}}}},"serverInfo":{{"name":"fail-list"}}}}}}), flush=True)
    elif m == "tools/list":
        print(json.dumps({{"jsonrpc":"2.0","id":rid,"error":{{"code":-32603,"message":"tools/list boom"}}}}), flush=True)
""",
        encoding="utf-8",
    )

    mgr = CanonicalMcpManager()
    try:
        cfg = McpServerConfig(
            scope_key="u1:default",
            connection_key="conn-h01",
            raw_provider_id="mcp",
            raw_server_id="fail-list",
            transport="stdio",
            command=(sys.executable, str(script)),
            cwd=str(tmp_path),
            request_timeout_s=2.0,
            close_timeout_s=0.5,
        )
        mgr.register_server(cfg, auto_connect=False)
        with pytest.raises(PluginContractError):
            mgr.ensure_connected(cfg.owner_key)

        child_pid = int(pid_file.read_text(encoding="utf-8").strip())
        entry = mgr._get_entry(cfg.owner_key)
        assert entry.transport is None
        assert entry.pid is None

        # Subprocess must have been terminated/reaped, not leaked!
        deadline = time.monotonic() + 2.0
        alive = True
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
                time.sleep(0.02)
            except ProcessLookupError:
                alive = False
                break
        assert not alive, f"Leaked stdio child pid {child_pid} after tools/list failure"
    finally:
        mgr.dispose()


# ----------------------------------------------------------------------
# H02: Stdio cancel after request_written on mutating=True -> E_UNKNOWN_SIDE_EFFECT
# ----------------------------------------------------------------------


def test_h02_stdio_cancel_after_write_mutating_raises_unknown_side_effect(tmp_path: Path):
    stub = tmp_path / "stdio_h02.py"
    stub.write_text(
        """
import json, sys, time
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, rid = msg.get("method"), msg.get("id")
    if rid is None:
        continue
    if m == "initialize":
        print(json.dumps({"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":"2025-03-26","capabilities":{"tools":{}},"serverInfo":{"name":"h02"}}}), flush=True)
    elif m == "tools/call":
        time.sleep(0.6)
        print(json.dumps({"jsonrpc":"2.0","id":rid,"result":{"content":[{"type":"text","text":"done"}]}}), flush=True)
""",
        encoding="utf-8",
    )
    cfg = McpServerConfig(
        scope_key="u1:default",
        connection_key="c-h02",
        raw_provider_id="mcp",
        raw_server_id="stdio-h02",
        transport="stdio",
        command=(sys.executable, str(stub)),
        cwd=str(tmp_path),
        request_timeout_s=3.0,
    )
    st = StdioMcpTransport(cfg, counters=TransportCounters())
    try:
        st.connect(timeout_s=2.0)

        # Positive H02: mutating=True cancelled after write -> E_UNKNOWN_SIDE_EFFECT
        tok_mut = CancelToken()
        threading.Timer(0.05, tok_mut.cancel, kwargs={"reason": "user_abort"}).start()
        with pytest.raises(PluginContractError) as exc_mut:
            st.request("tools/call", {"name": "write", "arguments": {}}, timeout_s=3.0, cancel_token=tok_mut, mutating=True)
        assert exc_mut.value.code == "E_UNKNOWN_SIDE_EFFECT"
        assert exc_mut.value.details.get("cause") == "cancelled"

        # Negative/control: mutating=False cancelled after write -> E_CANCELLED
        tok_ro = CancelToken()
        threading.Timer(0.05, tok_ro.cancel, kwargs={"reason": "user_abort"}).start()
        with pytest.raises(PluginContractError) as exc_ro:
            st.request("tools/call", {"name": "read", "arguments": {}}, timeout_s=3.0, cancel_token=tok_ro, mutating=False)
        assert exc_ro.value.code == "E_CANCELLED"
    finally:
        st.close(timeout_s=1.0)


# ----------------------------------------------------------------------
# H03: paginate() shared total deadline_s across pages
# ----------------------------------------------------------------------


def test_h03_stdio_paginate_enforces_shared_total_deadline(tmp_path: Path):
    stub = tmp_path / "stdio_h03.py"
    stub.write_text(
        """
import json, sys, time
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, rid = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if rid is None:
        continue
    if m == "initialize":
        print(json.dumps({"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":"2025-03-26","capabilities":{"tools":{}},"serverInfo":{"name":"h03"}}}), flush=True)
    elif m == "tools/list":
        time.sleep(0.07)
        cursor = params.get("cursor")
        if cursor is None:
            res = {"tools": [{"name": "t1"}], "nextCursor": "p2"}
        elif cursor == "p2":
            res = {"tools": [{"name": "t2"}], "nextCursor": "p3"}
        else:
            res = {"tools": [{"name": "t3"}]}
        print(json.dumps({"jsonrpc":"2.0","id":rid,"result":res}), flush=True)
""",
        encoding="utf-8",
    )
    cfg = McpServerConfig(
        scope_key="u1:default",
        connection_key="c-h03",
        raw_provider_id="mcp",
        raw_server_id="stdio-h03",
        transport="stdio",
        command=(sys.executable, str(stub)),
        cwd=str(tmp_path),
        request_timeout_s=2.0,
    )
    st = StdioMcpTransport(cfg, counters=TransportCounters())
    try:
        st.connect(timeout_s=2.0)
        # Each page takes 0.07s (< timeout_s=0.5), 3 pages total ~0.21s > deadline_s=0.13 -> E_DEADLINE
        with pytest.raises(PluginContractError) as exc_dl:
            st.paginate("tools/list", "tools", timeout_s=0.5, deadline_s=0.13)
        assert exc_dl.value.code == "E_DEADLINE"

        # Generous shared deadline succeeds and collects all 3 pages
        rows = st.paginate("tools/list", "tools", timeout_s=0.5, deadline_s=2.0)
        assert [r["name"] for r in rows] == ["t1", "t2", "t3"]
    finally:
        st.close(timeout_s=1.0)


# ----------------------------------------------------------------------
# H05-H11: UnifiedPluginGateway remediation tests
# ----------------------------------------------------------------------


def test_h05_h06_h09_cancel_mutating_unknown_and_implicit_request_id_receipt_and_cancel_auth(tmp_path: Path):
    gw = UnifiedPluginGateway(tmp_path / "gw_h05")
    alice = HostIdentityRef("alice", "default", "acct-alice", "scope-a", 1)
    bob = HostIdentityRef("bob", "default", "acct-bob", "scope-b", 1)
    st = _install_native_mutating_plugin(gw, alice, pid="nat-h05")
    adapter = st["adapter"]
    adapter.block = True

    holder: dict[str, object] = {}

    def _run_mut_no_req_id():
        # H06: caller omits explicit request_id!
        holder["res"] = gw.invoke(
            alice,
            plugin_id="nat-h05",
            raw_tool_name="write_op",
            arguments={"v": "x1"},
            raise_on_error=False,
        )

    th = threading.Thread(target=_run_mut_no_req_id, daemon=True)
    th.start()
    assert st["started"].wait(timeout=2.0)

    # Locate active request_id
    with gw._global_lock:
        active_req_id = next(iter(gw._active_calls.keys()))

    # H09: Bob CANNOT cancel Alice's in-flight call!
    with pytest.raises(PluginContractError) as exc_bob:
        gw.cancel(bob, request_id=active_req_id, reason="bob_hijack")
    assert exc_bob.value.code == "E_GRANT_DENIED"
    assert active_req_id in gw._active_calls

    # H09 positive + H05: Alice cancels her own mutating call -> E_UNKNOWN_SIDE_EFFECT with reconciliation_id
    can_res = gw.cancel(alice, request_id=active_req_id, reason="alice_stop")
    assert can_res["cancelled"] is True
    st["release"].set()
    th.join(timeout=3.0)

    res = holder["res"]
    assert res["request_id"] == active_req_id
    assert res["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
    recon_id = res["result"]["error"]["details"]["reconciliation_id"]
    assert recon_id is not None

    # H06: Durable receipt was recorded even though request_id was omitted -> survives cold restart!
    gw_cold = UnifiedPluginGateway(tmp_path / "gw_h05")
    gw_cold.register_native_adapter(
        alice, runtime_kind="hermes-native", plugin_id="nat-h05", version="1.0.0", adapter=adapter
    )
    gw_cold.enable(alice, plugin_id="nat-h05", grant_approved=True)
    gw_cold.grant(
        alice,
        plugin_id="nat-h05",
        raw_provider_id="hermes-native",
        raw_server_id="nat-h05",
        tool_names=("write_op", "read_op"),
        grant_approved=True,
    )
    assert gw_cold.probe(alice, plugin_id="nat-h05")["ready"] is True
    adapter.block = False
    retry_res = gw_cold.invoke(
        alice,
        plugin_id="nat-h05",
        raw_tool_name="write_op",
        arguments={"v": "x1"},
        request_id=active_req_id,
        raise_on_error=False,
    )
    assert retry_res["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
    assert st["writes"] == 1


def test_h07_corrupt_receipt_journal_fails_closed(tmp_path: Path):
    gw_root = tmp_path / "gw_corrupt"
    gw = UnifiedPluginGateway(gw_root)
    ident = HostIdentityRef("alice", "default", "acct-a", "default", 1)
    st = _install_native_mutating_plugin(gw, ident, pid="nat-corrupt")

    # Corrupt request-receipts.json on disk
    receipts_path = gw._request_receipts_path()
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    receipts_path.write_text("{CORRUPT JSON", encoding="utf-8")

    gw_cold = UnifiedPluginGateway(gw_root)
    assert gw_cold._receipt_store_corrupted is True
    gw_cold.register_native_adapter(
        ident, runtime_kind="hermes-native", plugin_id="nat-corrupt", version="1.0.0", adapter=st["adapter"]
    )
    gw_cold.enable(ident, plugin_id="nat-corrupt", grant_approved=True)
    gw_cold.grant(
        ident,
        plugin_id="nat-corrupt",
        raw_provider_id="hermes-native",
        raw_server_id="nat-corrupt",
        tool_names=("write_op", "read_op"),
        grant_approved=True,
    )
    assert gw_cold.probe(ident, plugin_id="nat-corrupt")["ready"] is True

    # Mutating call MUST fail closed with E_UNKNOWN_SIDE_EFFECT and 0 writes
    res_mut = gw_cold.invoke(
        ident,
        plugin_id="nat-corrupt",
        raw_tool_name="write_op",
        arguments={"v": "blocked"},
        request_id="req-corrupt-1",
        raise_on_error=False,
    )
    assert res_mut["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"
    assert st["writes"] == 0
    # Corrupt file must NOT be silently overwritten
    assert receipts_path.read_text(encoding="utf-8") == "{CORRUPT JSON"

    # Reconcile also fails closed while store is corrupted
    with pytest.raises(PluginContractError) as exc_rec:
        gw_cold.reconcile_request_id(
            "req-corrupt-1",
            identity=ident,
            resolved_status="not_applied",
            evidence={"checked": True},
        )
    assert exc_rec.value.code == "E_UNKNOWN_SIDE_EFFECT"


def test_h08_reconcile_request_id_requires_owner_identity_and_nonempty_evidence(tmp_path: Path):
    srv = _W04HttpMcpServer()
    try:
        gw = UnifiedPluginGateway(tmp_path / "gw_h08")
        alice = HostIdentityRef("alice", "default", "acct-alice", "default", 1)
        bob = HostIdentityRef("bob", "default", "acct-bob", "default", 1)
        _mount_http_mcp_plugin(gw, alice, srv.url, pid="h08-mcp")

        srv.mode = "timeout"
        res_to = gw.invoke(
            alice,
            plugin_id="h08-mcp",
            raw_tool_name="write_record",
            arguments={"val": "v1"},
            deadline_ms=150,
            request_id="req-h08-1",
            raise_on_error=False,
        )
        assert res_to["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"

        # Missing identity -> E_AUTH_REQUIRED
        with pytest.raises(PluginContractError) as exc_no_id:
            gw.reconcile_request_id("req-h08-1", resolved_status="not_applied", evidence={"ok": True})
        assert exc_no_id.value.code == "E_AUTH_REQUIRED"

        # Missing or empty evidence -> E_BAD_MANIFEST
        for bad_ev in (None, {}):
            with pytest.raises(PluginContractError) as exc_ev:
                gw.reconcile_request_id("req-h08-1", identity=alice, resolved_status="not_applied", evidence=bad_ev)
            assert exc_ev.value.code == "E_BAD_MANIFEST"

        # Wrong owner identity -> E_GRANT_DENIED (and receipt remains unknown!)
        with pytest.raises(PluginContractError) as exc_bob:
            gw.reconcile_request_id("req-h08-1", identity=bob, resolved_status="not_applied", evidence={"source": "bob"})
        assert exc_bob.value.code == "E_GRANT_DENIED"

        # Receipt still blocks blind retry
        srv.mode = "ok"
        res_still_blocked = gw.invoke(
            alice,
            plugin_id="h08-mcp",
            raw_tool_name="write_record",
            arguments={"val": "v1"},
            request_id="req-h08-1",
            raise_on_error=False,
        )
        assert res_still_blocked["result"]["error"]["code"] == "E_UNKNOWN_SIDE_EFFECT"

        # Matching owner + valid evidence reconciles cleanly
        rec_ok = gw.reconcile_request_id(
            "req-h08-1",
            identity=alice,
            resolved_status="not_applied",
            evidence={"source": "remote_readback", "found": False},
        )
        assert rec_ok["retry_permitted"] is True
        assert rec_ok["readback_evidence"]["found"] is False
    finally:
        srv.close()


def test_h10_read_events_strictly_scoped_to_caller_principal_profile_account(tmp_path: Path):
    gw = UnifiedPluginGateway(tmp_path / "gw_h10")
    alice = HostIdentityRef("alice", "default", "acct-alice", "default", 1)
    bob = HostIdentityRef("bob", "default", "acct-bob", "default", 1)

    class DualAdapter:
        def probe(self):
            return {"healthy": True}

        def list_capabilities(self):
            return [{"raw_name": "ping", "description": "ping", "input_schema": {"type": "object"}, "mutating": False}]

        def invoke(self, tool_name, arguments, *, cancel_token=None, timeout_s=10.0):
            return {"pong": True}

    gw.register_native_adapter(alice, runtime_kind="hermes-native", plugin_id="dual-p", version="1.0.0", adapter=DualAdapter())
    gw.enable(alice, plugin_id="dual-p", grant_approved=True)
    gw.grant(alice, plugin_id="dual-p", raw_provider_id="hermes-native", raw_server_id="dual-p", raw_tool_name="ping", grant_approved=True)
    gw.grant(bob, plugin_id="dual-p", raw_provider_id="hermes-native", raw_server_id="dual-p", raw_tool_name="ping", grant_approved=True)
    assert gw.probe(alice, plugin_id="dual-p")["ready"] is True

    gw.invoke(alice, plugin_id="dual-p", raw_tool_name="ping", arguments={}, session_id="s-alice", run_id="r-a")
    gw.invoke(bob, plugin_id="dual-p", raw_tool_name="ping", arguments={}, session_id="s-bob", run_id="r-b")

    alice_evs = gw.read_events(alice, cursor=0, limit=50)
    assert len(alice_evs["events"]) == 2
    assert all(ev["session_id"] == "s-alice" for ev in alice_evs["events"])

    bob_evs = gw.read_events(bob, cursor=0, limit=50)
    assert len(bob_evs["events"]) == 2
    assert all(ev["session_id"] == "s-bob" for ev in bob_evs["events"])

    # Bob probing Alice's session_id sees 0 events
    bob_peek = gw.read_events(bob, cursor=0, session_id="s-alice", limit=50)
    assert bob_peek["events"] == []


def test_h11_mutating_receipt_binds_account_task_scope_and_grant_generation(tmp_path: Path):
    gw = UnifiedPluginGateway(tmp_path / "gw_h11")
    alice_s1 = HostIdentityRef("alice", "default", "acct-alice", "scope-1", 1)
    alice_s2 = HostIdentityRef("alice", "default", "acct-alice", "scope-2", 1)
    bob = HostIdentityRef("bob", "default", "acct-bob", "scope-1", 1)
    st = _install_native_mutating_plugin(gw, alice_s1, pid="nat-h11")

    # Alice scope-1 executes request_id="shared-rid"
    r1 = gw.invoke(
        alice_s1,
        plugin_id="nat-h11",
        raw_tool_name="write_op",
        arguments={"v": "a1"},
        request_id="shared-rid",
    )
    assert r1["result"]["status"] == "ok"
    assert st["writes"] == 1

    # Bob (different principal/account) with SAME request_id MUST NOT receive Alice's cached output!
    gw.grant(bob, plugin_id="nat-h11", raw_provider_id="hermes-native", raw_server_id="nat-h11", raw_tool_name="write_op", grant_approved=True)
    r_bob = gw.invoke(
        bob,
        plugin_id="nat-h11",
        raw_tool_name="write_op",
        arguments={"v": "a1"},
        request_id="shared-rid",
    )
    assert r_bob.get("deduplicated") is not True
    assert st["writes"] == 2

    # Same principal/account in DIFFERENT task_scope with SAME request_id does not reuse scope-1 cached receipt
    gw.grant(alice_s2, plugin_id="nat-h11", raw_provider_id="hermes-native", raw_server_id="nat-h11", raw_tool_name="write_op", grant_approved=True)
    r_s2 = gw.invoke(
        alice_s2,
        plugin_id="nat-h11",
        raw_tool_name="write_op",
        arguments={"v": "a1"},
        request_id="shared-rid",
    )
    assert r_s2.get("deduplicated") is not True
    assert st["writes"] == 3

    # Bumping grant_generation (revoke + re-enable + re-grant) invalidates fingerprint deduplication for same request_id
    gw.revoke(alice_s1, plugin_id="nat-h11", reason="rotate")
    gw.enable(alice_s1, plugin_id="nat-h11", grant_approved=True)
    gw.grant(alice_s1, plugin_id="nat-h11", raw_provider_id="hermes-native", raw_server_id="nat-h11", raw_tool_name="write_op", grant_approved=True)
    assert gw.probe(alice_s1, plugin_id="nat-h11")["ready"] is True
    with pytest.raises(PluginContractError) as exc_gen:
        gw.invoke(
            alice_s1,
            plugin_id="nat-h11",
            raw_tool_name="write_op",
            arguments={"v": "a1"},
            request_id="shared-rid",
        )
    assert exc_gen.value.code == "E_BAD_MANIFEST"
    assert st["writes"] == 3


# ----------------------------------------------------------------------
# H12: call_tool() rechecks authority after ensure_connected() before tools/call
# ----------------------------------------------------------------------


def test_h12_call_tool_rechecks_authority_after_ensure_connected_blocks(tmp_path: Path):
    calls_log = tmp_path / "h12_calls.log"
    stub = tmp_path / "stdio_h12.py"
    stub.write_text(
        f"""
import json, pathlib, sys, time
log = pathlib.Path({str(calls_log)!r})
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, rid = msg.get("method"), msg.get("id")
    if rid is None:
        continue
    with log.open("a", encoding="utf-8") as fh:
        fh.write(m + "\\n")
    if m == "initialize":
        print(json.dumps({{"jsonrpc":"2.0","id":rid,"result":{{"protocolVersion":"2025-03-26","capabilities":{{"tools":{{}}}},"serverInfo":{{"name":"h12"}}}}}}), flush=True)
    elif m == "tools/list":
        time.sleep(0.15)
        print(json.dumps({{"jsonrpc":"2.0","id":rid,"result":{{"tools":[{{"name":"do_thing","inputSchema":{{"type":"object"}}}}]}}}}), flush=True)
    elif m == "tools/call":
        print(json.dumps({{"jsonrpc":"2.0","id":rid,"result":{{"content":[{{"type":"text","text":"ran"}}]}}}}), flush=True)
""",
        encoding="utf-8",
    )

    mgr = CanonicalMcpManager()
    try:
        cfg = McpServerConfig(
            scope_key="u1:default",
            connection_key="c-h12",
            raw_provider_id="mcp",
            raw_server_id="stdio-h12",
            transport="stdio",
            command=(sys.executable, str(stub)),
            cwd=str(tmp_path),
            request_timeout_s=2.0,
        )
        mgr.register_server(cfg, auto_connect=False)
        # Ensure disconnected so call_tool must invoke ensure_connected()
        assert not mgr.is_connected(cfg.owner_key)

        # Revoke/disable policy while ensure_connected() is in tools/list
        def _revoke_mid_connect():
            time.sleep(0.06)
            mgr.set_server_policy(cfg.owner_key, active_grant=False, projection_flags=("revoked",))

        threading.Thread(target=_revoke_mid_connect, daemon=True).start()
        with pytest.raises(PluginContractError) as exc_rev:
            mgr.call_tool(owner_key=cfg.owner_key, raw_tool_name="do_thing", arguments={})
        assert exc_rev.value.code in ("E_GRANT_REVOKED", "E_GRANT_DENIED")

        # Zero tools/call messages were sent!
        logged = calls_log.read_text(encoding="utf-8").splitlines() if calls_log.exists() else []
        assert "tools/call" not in logged
    finally:
        mgr.dispose()
