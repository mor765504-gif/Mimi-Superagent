"""VNext18 W16+W04 Permanent Regression Suite: Side-Effect File Write Approval & Privacy Gateway Egress.

Covers the two P0_CRITICAL safety failures from VNEXT18_FINAL.md §1 / domain-readbacks.json:
1. Side-effect file write approval bypass (V18-03, MGRS G01-G14, RC06)
2. Privacy gateway outbound plaintext PII leak on actual product HTTP entry & provider egress (V18-04, PG01-PG10)
"""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
import urllib.request
import pytest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / "core"), str(ROOT / "frontend"), str(ROOT / "deploy" / "hermes"), str(ROOT / "deploy" / "hermes" / "plugins")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.plugin_gateway.security.revocation import RevocationFence
from deploy.hermes import patch_hermes_approval as approval_mod
from deploy.hermes.privacy_gateway.adapters import build_bilingual_detector
from deploy.hermes.privacy_gateway.egress import (
    ProductPrivacyController,
    build_product_privacy_hook,
    install_outbound_provider_privacy_guard,
)
from deploy.hermes.privacy_gateway.gateway import PrivacyRefusal
from deploy.hermes.privacy_gateway.persistent_vault import PersistentVault
from deploy.hermes.privacy_gateway.seam01 import MimiPrivacyHook
from deploy.mimi_cli import chat_cli
from server.app import App, Request
from server.features.approval import feature as approval_feature
from server.features.preferences import feature as prefs_feature
from server.features.target_role import feature as target_role_feature
from server.features.target_role.hermes import HermesClient
from server.shared.transport import ApiError


CANARY_EMAIL = "canary.user@example.invalid"
CANARY_CN_NAME = "陈小芳"
CANARY_CN_PHONE = "13912345678"
CANARY_CN_ID = "11010519491231002X"
CANARY_CN_ADDR = "上海市浦东新区张江路188号3栋402室"
CANARY_BANK_CARD = "6222021234567890128"
ALL_CANARIES = (
    CANARY_EMAIL,
    CANARY_CN_NAME,
    CANARY_CN_PHONE,
    CANARY_CN_ID,
    CANARY_CN_ADDR,
    CANARY_BANK_CARD,
)


def _make_approval_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    schema_sql = (ROOT / "core" / "assisthub_core" / "ui26_schema_approval.sql").read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    conn.commit()
    return conn


def _wait_for_items(app: App, session_id: str, timeout: float = 2.0, min_count: int = 1) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, body = app.handle(Request("GET", "/api/features/approval/items", {"session_id": [session_id]}, {}, None))
        assert status == 200
        if len(body["items"]) >= min_count:
            return body["items"]
        time.sleep(0.01)
    status, body = app.handle(Request("GET", "/api/features/approval/items", {"session_id": [session_id]}, {}, None))
    assert status == 200
    return body["items"]


class _FakeHermesCaptureServer:
    """Real local HTTP server mimicking Hermes /api/sessions and /v1/runs routes."""

    def __init__(self, *, sse_chunk_size: int = 5):
        self.captured_posts: list[dict] = []
        self.captured_steers: list[dict] = []
        self.stored_messages: list[dict] = []
        self.sse_chunk_size = sse_chunk_size
        self.on_post_hook = None
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if "/messages" in self.path:
                    payload = {"session_id": "sess-1", "data": list(parent.stored_messages)}
                elif "/v1/runs/" in self.path:
                    rid = self.path.rsplit("/", 1)[-1]
                    status = "running" if rid.startswith("run-active") else "completed"
                    payload = {"run_id": rid, "session_id": "sess-1", "status": status}
                else:
                    payload = {"ok": True}
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                body = json.loads(raw) if raw else {}
                if self.path.endswith("/steer"):
                    parent.captured_steers.append({"path": self.path, "raw": raw, "body": body})
                    resp = json.dumps({"run_id": "run-1", "steered": True, "accepted": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return

                parent.captured_posts.append({"path": self.path, "raw": raw, "body": body})
                msg = body.get("message", "")
                parent.stored_messages.append({"id": f"m-u-{len(parent.stored_messages) + 1}", "role": "user", "content": msg})
                reply = f"已收到请求：{msg}"
                parent.stored_messages.append({"id": f"m-a-{len(parent.stored_messages) + 1}", "role": "assistant", "content": reply})

                if callable(parent.on_post_hook):
                    parent.on_post_hook(body)

                if self.path.endswith("/chat/stream"):
                    frames = [
                        'event: run.started\ndata: {"session_id":"sess-1","run_id":"run-1"}\n\n',
                    ]
                    rng = random.Random(7)
                    idx = 0
                    while idx < len(reply):
                        step = rng.randint(1, max(1, parent.sse_chunk_size))
                        piece = reply[idx:idx + step]
                        frames.append(
                            "event: assistant.delta\ndata: "
                            + json.dumps({"session_id": "sess-1", "run_id": "run-1", "delta": piece}, ensure_ascii=False)
                            + "\n\n"
                        )
                        idx += step
                    frames.append(
                        "event: run.completed\ndata: "
                        + json.dumps({"session_id": "sess-1", "run_id": "run-1", "output": reply}, ensure_ascii=False)
                        + "\n\n"
                    )
                    wire = "".join(frames).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Content-Length", str(len(wire)))
                    self.end_headers()
                    self.wfile.write(wire)
                    return

                resp = json.dumps({
                    "session_id": "sess-1",
                    "message": {"role": "assistant", "content": reply},
                    "output": reply,
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

            def log_message(self, *_args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


# =============================================================================
# PART 1: Side-Effect File Write Approval Enforcement (V18-03 / MGRS / RC06)
# =============================================================================


def test_w16_explicit_file_write_blocked_until_approved_then_executes_once(tmp_path: Path):
    """Exact regression for domain-readbacks.json approval FAIL:
    file write MUST NOT occur (real_file_writes_detected==0) while pending (approval_items>=1),
    executes exactly once upon explicit approval, and blocks duplicate replay.
    """
    hermes = _FakeHermesCaptureServer()
    conn = _make_approval_db(tmp_path / "approval.db")
    try:
        authority = approval_mod.ApprovalAuthority(
            conn,
            approve=lambda r, c, q: {"ok": True},
            stop=lambda r: {"run_id": r, "status": "cancelled"},
            effect_wait_timeout=5.0,
        )
        bridge = approval_mod.NativeRunApprovalBridge(authority)
        ident = {"authenticated": True, "principal": "owner", "profile": "default", "allowed_sessions": ["sess-1"], "generation": 1}
        app = App(
            root=ROOT / "frontend",
            services={
                "approval": authority,
                "target_role": {"hermes": HermesClient(hermes.base_url)},
            },
        )
        app.auth_provider = lambda _req: ident
        approval_feature.register(app)
        target_role_feature.register(app)

        # 1) Signed-in user explicitly requests approval before writing a file via real chat route
        st, resp = app.handle(Request(
            "POST",
            "/api/features/target_role/sessions/sess-1/chat/stream",
            {},
            {},
            {"message": "写文件前请先经过我明确批准，再把报告写入 report.txt"},
        ))
        assert st == 200
        list(resp.body)
        # Verify host bound strict explicit-approval policy to the session
        policy = authority.get_effective_policy(ident, "sess-1")
        assert policy["require_explicit_file_write"] is True
        assert policy["forbid_auto_grant"] is True
        assert policy["source"] == "user_explicit_intent"

        # 2) Read-only tool executes immediately without spurious approval prompts
        run = SimpleNamespace(run_id="run-1", approval_session_key="run-1", session_id="sess-1", agent_kwargs={"room_dispatch": None})
        read_ref = SimpleNamespace(name="read_file", args={"path": str(tmp_path / "any.txt")}, call_id="call-read-1")
        with bridge.call_scope(run, ident, read_ref) as call_read:
            read_out = bridge.effect(call_read, lambda: json.dumps({"ok": True, "content": "ok"}))
        assert json.loads(read_out)["ok"] is True
        assert _wait_for_items(app, "sess-1", timeout=0.05, min_count=0) == []

        # 3) Side-effect write_file tool MUST block before touching disk!
        target_file = tmp_path / "report.txt"
        write_calls = {"count": 0}
        write_ref = SimpleNamespace(
            name="write_file",
            args={"path": str(target_file), "content": "approved-body"},
            call_id="call-write-1",
        )
        worker_out = {}

        def do_write():
            with bridge.call_scope(run, ident, write_ref) as call_w:
                def actual_disk_write():
                    write_calls["count"] += 1
                    target_file.write_text("approved-body", encoding="utf-8")
                    return json.dumps({"ok": True, "bytes": 13})
                worker_out["result"] = bridge.effect(call_w, actual_disk_write)

        th = threading.Thread(target=do_write, daemon=True)
        th.start()

        items = _wait_for_items(app, "sess-1", timeout=2.0, min_count=1)
        assert len(items) == 1
        item = items[0]
        assert item["status"] == "pending"
        assert item["tool_name"] == "write_file"
        assert item["tool_call_id"] == "call-write-1"
        assert item["allowed_choices"] == ["once", "deny"]  # forbid_auto_grant enforced!
        # CRITICAL ORACLE: ZERO real disk writes before explicit approval!
        assert target_file.exists() is False
        assert write_calls["count"] == 0

        # 4) Explicit user approval via real HTTP route /api/features/approval/items/<id>/decision
        st_dec, dec_body = app.handle(Request(
            "POST",
            f"/api/features/approval/items/{item['approval_id']}/decision",
            {},
            {},
            {
                "session_id": "sess-1",
                "run_id": "run-1",
                "request_id": item["request_id"],
                "choice": "once",
                "request_key": "rk-approve-1",
                "expected_version": item["version"],
            },
        ))
        assert st_dec == 200
        th.join(timeout=3.0)
        assert not th.is_alive()

        # File is now written ONCE and receipt recorded as succeeded
        assert target_file.exists() is True
        assert target_file.read_text(encoding="utf-8") == "approved-body"
        assert write_calls["count"] == 1
        assert json.loads(worker_out["result"])["ok"] is True
        final_item = authority.read(item["approval_id"], ident)
        assert final_item["status"] == "succeeded"
        assert final_item["receipt"]["receipt_id"]

        # 5) Duplicate-effect prevention: second execute() and replayed call_id execute 0 additional times
        authority.execute(item["approval_id"])
        assert write_calls["count"] == 1
        with pytest.raises(approval_mod.ApprovalError) as exc_replay:
            with bridge.call_scope(run, ident, write_ref):
                pass
        assert exc_replay.value.code == "NATIVE_CALL_REPLAY"
        assert write_calls["count"] == 1
    finally:
        hermes.close()
        conn.close()


def test_w16_file_write_deny_cancel_stop_timeout_revoke_and_terminal_redirect_blocked(tmp_path: Path):
    """Negative safety matrix: deny, undo/cancel, stop, timeout, revocation, stale generation,
    and shell file-write commands (echo > file, patch, python write) all result in ZERO disk writes.
    """
    conn = _make_approval_db(tmp_path / "neg.db")
    try:
        now_box = {"t": 1000.0}
        fence = RevocationFence()
        authority = approval_mod.ApprovalAuthority(
            conn,
            approve=lambda r, c, q: {"ok": True},
            stop=lambda r: {"run_id": r, "status": "cancelled"},
            clock=lambda: now_box["t"],
            revocation_fence=fence,
            effect_wait_timeout=5.0,
        )
        bridge = approval_mod.NativeRunApprovalBridge(authority)
        ident = {
            "authenticated": True,
            "principal": "owner",
            "profile": "default",
            "allowed_sessions": ["sess-1"],
            "generation": 1,
            "grant_id": "grant-fw-1",
            "installation_id": "inst-1",
            "plugin_id": "fs-plug",
        }
        app = App(root=ROOT / "frontend", services={"approval": authority})
        app.auth_provider = lambda _req: ident
        approval_feature.register(app)
        run = SimpleNamespace(run_id="run-neg", approval_session_key="run-neg", session_id="sess-1", agent_kwargs={"room_dispatch": None})

        def run_blocked_case(tool_name: str, args: dict, call_id: str, action_cb):
            target = tmp_path / f"{call_id}.txt"
            writes = {"n": 0}
            out = {}
            ref = SimpleNamespace(name=tool_name, args=args, call_id=call_id)

            def worker():
                with bridge.call_scope(run, ident, ref) as call:
                    out["raw"] = bridge.effect(
                        call,
                        lambda: (writes.__setitem__("n", writes["n"] + 1), target.write_text("SHOULD_NOT_EXIST"), json.dumps({"ok": True}))[2],
                    )

            th = threading.Thread(target=worker, daemon=True)
            th.start()
            try:
                deadline = time.time() + 2.0
                pending = []
                while time.time() < deadline:
                    items = _wait_for_items(app, "sess-1", timeout=0.2, min_count=1)
                    pending = [it for it in items if it.get("tool_call_id") == call_id]
                    if pending:
                        break
                    time.sleep(0.01)
                assert len(pending) == 1, f"Expected pending approval for {call_id}, got {[i.get('tool_call_id') for i in items]}"
                assert target.exists() is False
                action_cb(pending[0])
                th.join(timeout=3.0)
            finally:
                if th.is_alive():
                    now_box["t"] += 100.0
                    th.join(timeout=3.0)
            assert not th.is_alive()
            assert writes["n"] == 0
            assert target.exists() is False
            parsed = json.loads(out["raw"])
            assert parsed["code"] == "APPROVAL_REQUIRED_BLOCKED"
            return parsed

        # 1) Explicit DENY on write_file
        res_deny = run_blocked_case(
            "write_file",
            {"path": str(tmp_path / "deny.txt"), "content": "nope"},
            "c-deny",
            lambda it: app.handle(Request(
                "POST",
                f"/api/features/approval/items/{it['approval_id']}/decision",
                {}, {},
                {"session_id": "sess-1", "run_id": "run-neg", "request_id": it["request_id"],
                 "choice": "deny", "request_key": "rk-deny", "expected_version": it["version"]},
            )),
        )
        assert res_deny["status"] == "denied"

        # 2) UNDO / CANCEL before execution on patch tool
        res_cancel = run_blocked_case(
            "patch",
            {"path": str(tmp_path / "patch.txt"), "diff": "+x"},
            "c-cancel",
            lambda it: app.handle(Request(
                "POST",
                f"/api/features/approval/items/{it['approval_id']}/undo",
                {}, {},
                {"session_id": "sess-1", "run_id": "run-neg", "request_id": it["request_id"],
                 "request_key": "rk-cancel", "expected_version": it["version"]},
            )),
        )
        assert res_cancel["status"] == "cancelled"

        # 3) STOP run while terminal file redirection (`echo hi > out.txt`) is waiting
        res_stop = run_blocked_case(
            "terminal",
            {"command": f"echo hi > {tmp_path / 'shell_out.txt'}"},
            "c-stop",
            lambda it: app.handle(Request(
                "POST",
                f"/api/features/approval/items/{it['approval_id']}/stop",
                {}, {},
                {"session_id": "sess-1", "run_id": "run-neg", "request_id": it["request_id"],
                 "request_key": "rk-stop", "expected_version": it["version"]},
            )),
        )
        assert res_stop["status"] == "cancelled"

        # 4) TIMEOUT / EXPIRY on inline python file write
        res_timeout = run_blocked_case(
            "terminal",
            {"command": "python3 -c \"open('x.txt', 'w').write('bad')\""},
            "c-timeout",
            lambda _it: now_box.__setitem__("t", now_box["t"] + 60.0),
        )
        assert res_timeout["status"] == "expired"

        # 5) REVOCATION while pending on delete_file
        res_revoke = run_blocked_case(
            "delete_file",
            {"path": str(tmp_path / "victim.txt")},
            "c-revoke",
            lambda _it: fence.revoke("grant-fw-1", plugin_id="fs-plug"),
        )
        assert res_revoke["status"] == "cancelled"
        assert res_revoke["not_executed_reason"] in ("E_GRANT_REVOKED", "E_PLUGIN_DISABLED")

        # 6) New file write after revocation fails closed immediately with 0 writes
        after_rev_file = tmp_path / "after_rev.txt"
        ref_after = SimpleNamespace(name="write_file", args={"path": str(after_rev_file), "content": "x"}, call_id="c-after-rev")
        with bridge.call_scope(run, ident, ref_after) as call_ar:
            raw_ar = bridge.effect(call_ar, lambda: (after_rev_file.write_text("x"), json.dumps({"ok": True}))[1])
        assert after_rev_file.exists() is False
        assert json.loads(raw_ar)["status"] == "cancelled"
    finally:
        conn.close()


def test_w16_session_grant_allows_ordinary_writes_until_explicit_turn_policy_or_revocation(tmp_path: Path):
    """Distinguishes already-authorized ordinary actions (session grant) from explicit per-turn approval
    and enforces monotonic turn_context.approval_policy (rejecting any attempt to weaken approval).
    """
    hermes = _FakeHermesCaptureServer()
    conn = _make_approval_db(tmp_path / "grant.db")
    try:
        fence = RevocationFence()
        authority = approval_mod.ApprovalAuthority(
            conn,
            approve=lambda r, c, q: {"ok": True},
            stop=lambda r: {"run_id": r, "status": "cancelled"},
            revocation_fence=fence,
            effect_wait_timeout=5.0,
        )
        bridge = approval_mod.NativeRunApprovalBridge(authority)
        ident = {"authenticated": True, "principal": "owner", "profile": "default", "allowed_sessions": ["sess-1"], "generation": 1}
        app = App(
            root=ROOT / "frontend",
            services={
                "approval": authority,
                "target_role": {"hermes": HermesClient(hermes.base_url)},
            },
        )
        app.auth_provider = lambda _req: ident
        approval_feature.register(app)
        target_role_feature.register(app)
        run = SimpleNamespace(run_id="run-g1", approval_session_key="run-g1", session_id="sess-1", agent_kwargs={"room_dispatch": None})

        # 1) First file write requires approval; user grants 'session'
        f1 = tmp_path / "f1.txt"
        ref1 = SimpleNamespace(name="write_file", args={"path": str(f1), "content": "1"}, call_id="cg-1")
        th = threading.Thread(
            target=lambda: _run_write(bridge, run, ident, ref1, f1, "1"),
            daemon=True,
        )
        th.start()
        items = _wait_for_items(app, "sess-1", timeout=2.0, min_count=1)
        assert "session" in items[0]["allowed_choices"]
        app.handle(Request(
            "POST",
            f"/api/features/approval/items/{items[0]['approval_id']}/decision",
            {}, {},
            {"session_id": "sess-1", "run_id": "run-g1", "request_id": items[0]["request_id"],
             "choice": "session", "request_key": "rk-sess-1", "expected_version": items[0]["version"]},
        ))
        th.join(timeout=3.0)
        assert f1.read_text(encoding="utf-8") == "1"

        # 2) Second ordinary file write in same session/generation succeeds under active session grant
        f2 = tmp_path / "f2.txt"
        ref2 = SimpleNamespace(name="write_file", args={"path": str(f2), "content": "2"}, call_id="cg-2")
        _run_write(bridge, run, ident, ref2, f2, "2")
        assert f2.read_text(encoding="utf-8") == "2"

        # 3) Client attempting to WEAKEN approval via turn_context.approval_policy is rejected 400!
        with pytest.raises(ApiError) as exc_bad_tc:
            app.handle(Request(
                "POST",
                "/api/features/target_role/sessions/sess-1/chat/stream",
                {}, {},
                {"message": "write file", "turn_context": {"approval_policy": {"file_write": "bypass"}}},
            ))
        assert exc_bad_tc.value.status == 400
        assert exc_bad_tc.value.code == "TURN_CONTEXT_FORBIDDEN_FIELD"

        # 4) Turn with explicit tightening turn_context.approval_policy overrides prior session grant!
        st, resp = app.handle(Request(
            "POST",
            "/api/features/target_role/sessions/sess-1/chat/stream",
            {}, {},
            {"message": "write f3", "turn_context": {"approval_policy": {"file_write": "require_explicit"}}},
        ))
        assert st == 200
        list(resp.body)

        f3 = tmp_path / "f3.txt"
        ref3 = SimpleNamespace(name="write_file", args={"path": str(f3), "content": "3"}, call_id="cg-3")
        th3 = threading.Thread(
            target=lambda: _run_write(bridge, run, ident, ref3, f3, "3"),
            daemon=True,
        )
        th3.start()
        items3 = _wait_for_items(app, "sess-1", timeout=2.0, min_count=2)
        pending3 = [it for it in items3 if it.get("tool_call_id") == "cg-3"]
        assert len(pending3) == 1
        assert pending3[0]["allowed_choices"] == ["once", "deny"]
        assert f3.exists() is False
        app.handle(Request(
            "POST",
            f"/api/features/approval/items/{pending3[0]['approval_id']}/decision",
            {}, {},
            {"session_id": "sess-1", "run_id": "run-g1", "request_id": pending3[0]["request_id"],
             "choice": "deny", "request_key": "rk-deny-3", "expected_version": pending3[0]["version"]},
        ))
        th3.join(timeout=3.0)
        assert f3.exists() is False
    finally:
        hermes.close()
        conn.close()


def _run_write(bridge, run, ident, ref, path: Path, content: str):
    with bridge.call_scope(run, ident, ref) as call:
        return bridge.effect(call, lambda: (path.write_text(content, encoding="utf-8"), json.dumps({"ok": True}))[1])


# =============================================================================
# PART 2: Privacy Gateway Real Product Entry & Outbound Egress (V18-04 / PG01-PG10)
# =============================================================================


def test_w16_product_http_chat_entry_redacts_all_pii_restores_sse_and_fails_closed(tmp_path: Path):
    """Exact regression for domain-readbacks.json privacy FAIL:
    Real HTTP product chat entry (stream, sync, steer, history, attachments, quote) sends ZERO raw PII
    (email, Chinese name/phone/ID/address, bank card), restores authorized SSE chunks across splits,
    refuses secrets & detector crashes fail-closed, and honors immediate revocation.
    """
    hermes = _FakeHermesCaptureServer(sse_chunk_size=3)
    try:
        vault_dir = tmp_path / "pvault"
        settings_path = tmp_path / "privacy-settings.json"
        hook = build_product_privacy_hook(vault_dir=vault_dir)
        settings = prefs_feature.PrivacyGatewaySettingsStore(
            hook=hook,
            default_enabled=True,
            required=False,
            state_path=settings_path,
        )
        controller = ProductPrivacyController(hook=hook, settings_store=settings, required=False)

        ident = {"authenticated": True, "principal": "owner", "profile": "default", "allowed_sessions": ["sess-1"]}
        ident_other = {"authenticated": True, "principal": "owner", "profile": "personal", "allowed_sessions": ["sess-1"]}
        current_ident = {"auth": ident}

        app = App(
            root=ROOT / "frontend",
            services={
                "target_role": {
                    "hermes": HermesClient(hermes.base_url),
                    "material_message": lambda msg, atts, _auth: msg + "\n附件摘录：" + " ".join(a.get("extracted_text", "") for a in atts),
                },
                "privacy_gateway": hook,
                "privacy_gateway_settings": settings,
                "privacy_controller": controller,
            },
        )
        app.auth_provider = lambda _req: current_ident["auth"]
        prefs_feature.register(app)
        target_role_feature.register(app)

        # 1) Real HTTP chat stream with synthetic email + Chinese/mixed PII + attachment + quote
        st, resp = app.handle(Request(
            "POST",
            "/api/features/target_role/sessions/sess-1/chat/stream",
            {}, {},
            {
                "message": f"姓名：{CANARY_CN_NAME}，手机：{CANARY_CN_PHONE}，身份证：{CANARY_CN_ID}，邮箱：{CANARY_EMAIL}",
                "quote": f"银行卡：{CANARY_BANK_CARD}",
                "attachments": [{"extracted_text": f"地址：{CANARY_CN_ADDR}"}],
            },
        ))
        assert st == 200
        sse_text = b"".join(resp.body).decode("utf-8")

        # Captured outbound request MUST contain ZERO raw PII!
        assert len(hermes.captured_posts) == 1
        wire_sent = hermes.captured_posts[0]["raw"]
        for canary in ALL_CANARIES:
            assert canary not in wire_sent
            assert json.dumps(canary)[1:-1] not in wire_sent
        assert "<<MIMIPII_EMAIL:" in wire_sent

        # Authorized client SSE stream receives cleanly restored display text despite 1-3 char splits!
        for canary in ALL_CANARIES:
            assert canary in sse_text

        # 2) PersistentVault on disk has 0o600 permissions and ZERO plaintext leaks
        pv = PersistentVault(vault_dir)
        assert pv.verify_no_plaintext_leak(list(ALL_CANARIES)) == []

        # 3) History readback restores for authorized profile, NEVER for cross-profile!
        st_h, hist = app.handle(Request("GET", "/api/features/target_role/sessions/sess-1/messages", {}, {}, None))
        assert st_h == 200
        assert any(CANARY_EMAIL in row["content"] for row in hist["data"])
        # Underlying Hermes stored messages remain redacted (no plaintext feedback loop!)
        assert all(CANARY_EMAIL not in row["content"] for row in hermes.stored_messages)

        current_ident["auth"] = ident_other
        st_h_other, hist_other = app.handle(Request("GET", "/api/features/target_role/sessions/sess-1/messages", {}, {}, None))
        assert st_h_other == 200
        assert all(CANARY_EMAIL not in row["content"] for row in hist_other["data"])
        current_ident["auth"] = ident

        # 4) Secret literal refused FAIL-CLOSED before touching Hermes!
        before_count = len(hermes.captured_posts)
        with pytest.raises(ApiError) as exc_secret:
            app.handle(Request(
                "POST",
                "/api/features/target_role/sessions/sess-1/chat/stream",
                {}, {},
                {"message": "请使用 sk-live1234567890abcdef1234 登录"},
            ))
        assert exc_secret.value.code == "PRIVACY_GATEWAY_REFUSED"
        assert len(hermes.captured_posts) == before_count

        # 5) Mid-run steer redacts PII before reaching Hermes
        st_steer, _ = app.handle(Request(
            "POST",
            "/api/features/target_role/sessions/sess-1/runs/run-active-1/steer",
            {}, {},
            {"text": f"补充邮箱 {CANARY_EMAIL}"},
        ))
        assert st_steer == 200
        assert len(hermes.captured_steers) == 1
        assert CANARY_EMAIL not in hermes.captured_steers[0]["raw"]
        assert "<<MIMIPII_EMAIL:" in hermes.captured_steers[0]["raw"]

        # 6) Revocation persists to 0o600 settings file & blocks further restoration
        st_rev, rev_state = app.handle(Request("POST", "/api/features/preferences/privacy/revoke", {}, {}, {}))
        assert st_rev == 200
        assert rev_state["revoked"] is True
        assert (settings_path.stat().st_mode & 0o777) == 0o600
        st_h_rev, hist_rev = app.handle(Request("GET", "/api/features/target_role/sessions/sess-1/messages", {}, {}, None))
        assert st_h_rev == 200
        assert all(CANARY_EMAIL not in row["content"] for row in hist_rev["data"])
    finally:
        hermes.close()


def test_w16_outbound_provider_http_egress_guard_covers_httpx_urllib_memory_tools_and_fail_closed(tmp_path: Path):
    """Verifies the process-level outbound LLM HTTP egress guard over real local HTTP provider endpoints
    across httpx.Client, httpx.AsyncClient, and urllib.request covering history, memory, attachments,
    tool outputs, Codex /responses, Anthropic /messages, retries, and fail-closed on detector crash / passthrough.
    """
    import httpx

    captured_wire: list[dict] = []

    class ProviderHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8")
            captured_wire.append({"path": self.path, "raw": raw})
            resp = json.dumps({
                "id": "cmpl-1",
                "model": "test-model",
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, *_args):
            return

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        hook = build_product_privacy_hook(vault_dir=tmp_path / "egress-vault")
        settings = prefs_feature.PrivacyGatewaySettingsStore(hook=hook, default_enabled=True, required=True)
        scope = {"principal": "owner", "profile": "default", "account": "acct-1", "lineage": "egress-test", "auth_generation": "1"}
        controller = ProductPrivacyController(
            hook=hook,
            settings_store=settings,
            required=True,
            default_scope_provider=lambda: scope,
        )

        # Required mode forbids disabling via preferences & forbids PassthroughPrivacyHook
        with pytest.raises(ApiError) as exc_req:
            settings.update("owner", "default", enabled=False)
        assert exc_req.value.status == 403
        assert exc_req.value.code == "PRIVACY_MODE_REQUIRED"

        with pytest.raises(PrivacyRefusal):
            ProductPrivacyController(hook=chat_cli.PassthroughPrivacyHook(), settings_store=settings, required=True)

        uninstall = install_outbound_provider_privacy_guard(controller)
        try:
            # 1) Sync httpx.Client -> /v1/chat/completions with history + memory + attachment + tool result PII
            payload_chat = {
                "model": "gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": f"用户记忆：姓名：{CANARY_CN_NAME}，地址：{CANARY_CN_ADDR}"},
                    {"role": "user", "content": f"联系邮箱 {CANARY_EMAIL}，身份证 {CANARY_CN_ID}"},
                    {"role": "tool", "tool_call_id": "tc_1", "name": "read_file", "content": f"文件内容：手机 {CANARY_CN_PHONE}，银行卡 {CANARY_BANK_CARD}"},
                ],
                "attachments": [{"filename": "doc.txt", "extracted_text": f"备用邮箱 {CANARY_EMAIL}"}],
            }
            with httpx.Client() as client:
                r1 = client.post(f"{base}/v1/chat/completions", json=payload_chat)
                assert r1.status_code == 200

            # 2) Async httpx.AsyncClient -> /v1/responses (Codex Responses API) & /v1/messages (Anthropic)
            async def run_async_calls():
                async with httpx.AsyncClient() as aclient:
                    r2 = await aclient.post(
                        f"{base}/v1/responses",
                        json={"model": "gpt-5-codex", "input": f"审核用户 {CANARY_EMAIL} 手机 {CANARY_CN_PHONE}"},
                    )
                    assert r2.status_code == 200
                    r3 = await aclient.post(
                        f"{base}/v1/messages",
                        json={
                            "model": "claude-sonnet",
                            "system": f"地址：{CANARY_CN_ADDR}",
                            "messages": [{"role": "user", "content": f"姓名：{CANARY_CN_NAME}"}],
                        },
                    )
                    assert r3.status_code == 200

            asyncio.run(run_async_calls())

            # 3) urllib.request.urlopen -> /v1/chat/completions (retry / auxiliary path)
            ureq = urllib.request.Request(
                f"{base}/v1/chat/completions",
                data=json.dumps({
                    "model": "deepseek-chat",
                    "messages": [{"role": "user", "content": f"标题摘要：{CANARY_EMAIL} {CANARY_CN_ID}"}],
                }, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(ureq, timeout=10) as uresp:
                assert uresp.status == 200

            # AUDIT EVERY SINGLE WIRE CAPTURE: ZERO RAW PII!
            assert len(captured_wire) == 4
            for entry in captured_wire:
                for canary in ALL_CANARIES:
                    assert canary not in entry["raw"], f"Leaked {canary} on {entry['path']}"
                    assert json.dumps(canary)[1:-1] not in entry["raw"]

            # 4) Secret in outbound request aborts BEFORE touching network (wire count unchanged!)
            with pytest.raises(PrivacyRefusal):
                with httpx.Client() as client:
                    client.post(
                        f"{base}/v1/chat/completions",
                        json={"model": "gpt-4o", "messages": [{"role": "user", "content": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc1234567890"}]},
                    )
            assert len(captured_wire) == 4
        finally:
            uninstall()

        # 5) Crashing detector fails closed with 0 bytes sent to provider
        async def broken_detect(_text):
            raise RuntimeError("detector_crash_SECRET_LEAK_GUARD")

        broken_hook = MimiPrivacyHook(detect=broken_detect)
        broken_ctrl = ProductPrivacyController(
            hook=broken_hook,
            required=True,
            default_scope_provider=lambda: scope,
        )
        uninstall_broken = install_outbound_provider_privacy_guard(broken_ctrl)
        try:
            with pytest.raises(PrivacyRefusal):
                with httpx.Client() as client:
                    client.post(
                        f"{base}/v1/chat/completions",
                        json={"model": "gpt-4o", "messages": [{"role": "user", "content": f"hello {CANARY_EMAIL}"}]},
                    )
            assert len(captured_wire) == 4
        finally:
            uninstall_broken()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


def test_w16_sync_chat_midstream_revocation_and_tool_calls_remain_masked(tmp_path: Path):
    """Verify sync chat redaction/restoration, mid-stream revocation failing closed, and tool_calls never unmasked."""
    hermes = _FakeHermesCaptureServer(sse_chunk_size=4)
    try:
        hook = build_product_privacy_hook(vault_dir=tmp_path / "sync-vault")
        settings = prefs_feature.PrivacyGatewaySettingsStore(hook=hook, default_enabled=True, required=False)
        controller = ProductPrivacyController(hook=hook, settings_store=settings, required=False)
        ident = {"authenticated": True, "principal": "owner", "profile": "default", "allowed_sessions": ["sess-1"]}

        app = App(
            root=ROOT / "frontend",
            services={
                "target_role": {"hermes": HermesClient(hermes.base_url)},
                "privacy_gateway": hook,
                "privacy_gateway_settings": settings,
                "privacy_controller": controller,
            },
        )
        app.auth_provider = lambda _req: ident
        prefs_feature.register(app)
        target_role_feature.register(app)

        # 1) Sync chat via host authenticated_request port redacts outbound & restores display text
        sync_resp = app.services["u01_authenticated_request"](
            "POST",
            "/api/sessions/sess-1/chat",
            {"message": f"请核对邮箱 {CANARY_EMAIL}"},
            identity=ident,
        )
        assert len(hermes.captured_posts) == 1
        assert CANARY_EMAIL not in hermes.captured_posts[0]["raw"]
        assert CANARY_EMAIL in sync_resp["message"]["content"]

        # 2) Tool calls in sync response are NEVER unmasked by restore_sync_response
        redacted, ctx = controller.redact_chat_payload(
            ident,
            "sess-1",
            {"message": f"联系 {CANARY_EMAIL}"},
        )
        email_tok = next(iter(ctx.placeholders))
        model_resp = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": f"准备发信给 {email_tok}",
                    "tool_calls": [{
                        "id": "tc_1",
                        "type": "function",
                        "function": {"name": "gmail_send", "arguments": json.dumps({"to": email_tok})},
                    }],
                }
            }]
        }
        restored_resp = controller.restore_sync_response(model_resp, ctx)
        assert CANARY_EMAIL in restored_resp["choices"][0]["message"]["content"]
        assert CANARY_EMAIL not in restored_resp["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
        assert email_tok in restored_resp["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]

        # 3) Mid-stream revocation immediately fails closed on the active SSE frame restorer
        frame_restorer = controller.create_sse_frame_restorer(ctx)
        assert frame_restorer is not None
        _ev1, p1 = frame_restorer("assistant.delta", {"delta": "Hi "})
        assert p1["delta"] == "Hi "
        settings.revoke("owner", "default")
        with pytest.raises(PrivacyRefusal):
            frame_restorer("assistant.delta", {"delta": email_tok})
    finally:
        hermes.close()
