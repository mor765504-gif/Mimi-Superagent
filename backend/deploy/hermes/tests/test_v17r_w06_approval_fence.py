"""V17R W06-2 & W06-3 Parallel Approval Binding, Expiry, Coalescing, Multi-Approval & Revoke Generation Fence Tests."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[3]
HERMES_ROOT = Path("/Users/jeonchoi/Dev/vnext15-runtime/hermes-c07501ec")
for _p in (str(ROOT), str(ROOT / "core"), str(ROOT / "deploy" / "hermes" / "plugins"), str(HERMES_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.plugin_gateway.security.revocation import RevocationFence
from deploy.hermes import patch_hermes_approval as approval_mod


def _make_approval_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    schema_sql = (ROOT / "core" / "assisthub_core" / "ui26_schema_approval.sql").read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    conn.commit()
    return conn


def test_w06_2_approval_execute_timeout_and_bad_schema_unknown_refuses_undo(tmp_path: Path):
    """R13.3: Post-write TimeoutError & malformed response -> status='unknown', undo refuses premature compensate()."""
    db = _make_approval_db(tmp_path / "appr.db")
    ident = {"authenticated": True, "principal": "u1", "profile": "default", "allowed_sessions": ["s1"]}
    writes = {"timeout": 0, "bad_schema": 0}
    comp_calls = {"timeout": 0}

    def exec_timeout(args):
        writes["timeout"] += 1
        raise TimeoutError("timed out after remote write")

    def comp_timeout(args, receipt):
        comp_calls["timeout"] += 1
        return {"status": "compensated", "receipt_id": "comp-1"}

    def exec_bad_schema(args):
        writes["bad_schema"] += 1
        return {"ok": True}  # missing receipt_id

    auth = approval_mod.ApprovalAuthority(
        db,
        approve=lambda run_id, choice, req_id: {"ok": True},
        stop=lambda run_id: {"run_id": run_id, "status": "cancelled"},
    )
    auth.bind_action("write_timeout", exec_timeout, comp_timeout)
    auth.bind_action("write_bad_schema", exec_bad_schema, None)

    a1 = auth.register_pending(
        ident, approval_id="app-to", request_id="r-to", session_id="s1", run_id="run-1",
        summary="send", allowed_choices=["once", "deny"], deadline=time.time() + 60,
        action_kind="write_timeout", action_args={"x": 1},
    )
    auth.call("decision", {
        "approval_id": "app-to", "session_id": "s1", "run_id": "run-1", "request_id": "r-to",
        "choice": "once", "request_key": "k-to", "expected_version": a1["version"],
    }, ident)
    res_to = auth.execute("app-to")
    res_to_2 = auth.execute("app-to")
    assert res_to["status"] == "unknown"
    assert res_to_2["status"] == "unknown"
    assert res_to["receipt"]["receipt_id"] is None
    assert writes["timeout"] == 1

    undo_res = auth.call("undo", {
        "approval_id": "app-to", "session_id": "s1", "run_id": "run-1", "request_id": "r-to",
        "request_key": "k-undo-to", "expected_version": res_to["version"],
    }, ident)
    assert undo_res["undo"]["status"] == "unknown"
    assert comp_calls["timeout"] == 0

    a2 = auth.register_pending(
        ident, approval_id="app-bs", request_id="r-bs", session_id="s1", run_id="run-1",
        summary="send2", allowed_choices=["once", "deny"], deadline=time.time() + 60,
        action_kind="write_bad_schema", action_args={"x": 2},
    )
    auth.call("decision", {
        "approval_id": "app-bs", "session_id": "s1", "run_id": "run-1", "request_id": "r-bs",
        "choice": "once", "request_key": "k-bs", "expected_version": a2["version"],
    }, ident)
    res_bs = auth.execute("app-bs")
    assert res_bs["status"] == "unknown"
    assert writes["bad_schema"] == 1
    db.close()


def test_w06_3_parallel_approval_call_id_exposure_and_post_restart_expiry(tmp_path: Path):
    """R14.1 + R14.2: Public cards expose tool_call_id & tool_name; absent native_waiter expires past deadline."""
    db_path = tmp_path / "par.db"
    db = _make_approval_db(db_path)
    now_box = {"t": 1000.0}
    ident = {"authenticated": True, "principal": "u1", "profile": "default", "allowed_sessions": ["s1"]}
    run = SimpleNamespace(run_id="run-par-1", approval_session_key="run-par-1", session_id="s1", agent_kwargs={"room_dispatch": None})

    auth = approval_mod.ApprovalAuthority(
        db,
        approve=lambda run_id, choice, req_id: {"run_id": run_id, "choice": choice, "request_id": req_id},
        stop=lambda run_id: {"run_id": run_id, "status": "cancelled"},
        clock=lambda: now_box["t"],
    )
    bridge = approval_mod.NativeRunApprovalBridge(auth)

    exec_counts = {"call_A": 0, "call_B": 0}
    cards = {}
    barrier = threading.Barrier(2)
    go_ev = threading.Event()

    def worker(call_id: str, req_id: str, args: dict):
        ref = SimpleNamespace(name="gmail_send", args=args, call_id=call_id)
        with bridge.call_scope(run, ident, ref) as call:
            call["wait_entry"] = SimpleNamespace(data={"request_id": req_id})
            cards[call_id] = bridge.pending(run, {"request_id": req_id, "command": f"gmail_send({args['to']})", "choices": ["once", "deny"]})
            barrier.wait(timeout=3.0)
            go_ev.wait(timeout=3.0)
            bridge.effect(call, lambda: (exec_counts.__setitem__(call_id, exec_counts[call_id] + 1) or json.dumps({"exit_code": 0})))

    ta = threading.Thread(target=worker, args=("call_A", "req-A", {"to": "a@example.com"}))
    tb = threading.Thread(target=worker, args=("call_B", "req-B", {"to": "b@example.com"}))
    ta.start(); tb.start()
    while len(cards) < 2:
        time.sleep(0.01)

    assert cards["call_A"]["tool_call_id"] == "call_A"
    assert cards["call_A"]["tool_name"] == "gmail_send"
    assert cards["call_B"]["tool_call_id"] == "call_B"
    assert cards["call_B"]["tool_name"] == "gmail_send"

    app_a = cards["call_A"]["approval_id"]
    app_b = cards["call_B"]["approval_id"]
    assert auth.read(app_a, ident)["tool_call_id"] == "call_A"
    assert auth.read(app_b, ident)["tool_call_id"] == "call_B"

    auth.call("decision", {
        "approval_id": app_a, "session_id": "s1", "run_id": "run-par-1", "request_id": "req-A",
        "choice": "once", "request_key": "k-a", "expected_version": 1,
    }, ident)
    auth.call("decision", {
        "approval_id": app_b, "session_id": "s1", "run_id": "run-par-1", "request_id": "req-B",
        "choice": "deny", "request_key": "k-b", "expected_version": 1,
    }, ident)
    go_ev.set()
    ta.join(timeout=3.0); tb.join(timeout=3.0)
    assert exec_counts == {"call_A": 1, "call_B": 0}

    # Post-restart native_waiter=True past deadline with waiter absent MUST expire cleanly with 0 approve() calls
    db.close()
    db2 = sqlite3.connect(str(db_path), check_same_thread=False)
    approve_calls = {"count": 0}
    auth2 = approval_mod.ApprovalAuthority(
        db2,
        approve=lambda r, c, q: (approve_calls.__setitem__("count", approve_calls["count"] + 1) or {"ok": True}),
        stop=lambda r: {"run_id": r, "status": "cancelled"},
        clock=lambda: now_box["t"],
    )
    auth2.bind_action("native_call_c", lambda a: {"receipt_id": "rc", "status": "succeeded"})
    auth2.register_pending(
        ident, approval_id="app-C", request_id="req-C", session_id="s1", run_id="run-par-1",
        summary="gmail_send(c)", allowed_choices=["once", "deny"], deadline=1010.0,
        native_waiter=True, action_kind="native_call_c", action_args={"to": "c@example.com"},
        tool_call_id="call_C", tool_name="gmail_send",
    )
    now_box["t"] = 2000.0
    c_read = auth2.read("app-C", ident)
    assert c_read["status"] == "expired"
    assert c_read["tool_call_id"] == "call_C"
    # Even direct decision without prior read expires cleanly without calling approve()
    auth2.register_pending(
        ident, approval_id="app-D", request_id="req-D", session_id="s1", run_id="run-par-1",
        summary="gmail_send(d)", allowed_choices=["once", "deny"], deadline=1500.0,
        native_waiter=True, action_kind="native_call_c", action_args={"to": "d@example.com"},
    )
    assert auth2.read("app-D", ident)["status"] == "expired"
    assert approve_calls["count"] == 0
    db2.close()


def test_w06_3_coalesced_follower_blocked_and_patched_waiter_and_multi_approval_runs(tmp_path: Path):
    """R14.3: (a) runtime blocks un-enrolled coalesced follower; (b) patched waiter disables coalescing inside call_scope; (c) patched api_server_runs keeps pending B when A resolves."""
    # (a) Runtime defense-in-depth against coalesced follower Core bypass
    db = _make_approval_db(tmp_path / "coal.db")
    ident = {"authenticated": True, "principal": "u1", "profile": "default", "allowed_sessions": ["s1"]}
    auth = approval_mod.ApprovalAuthority(
        db, approve=lambda r, c, q: {"ok": True}, stop=lambda r: {"run_id": r, "status": "cancelled"},
    )
    bridge = approval_mod.NativeRunApprovalBridge(auth)
    run_id = f"run-coal-{uuid.uuid4().hex[:8]}"
    run = SimpleNamespace(run_id=run_id, approval_session_key=run_id, session_id="s1", agent_kwargs={"room_dispatch": None})

    exec_counts = {"A": 0, "B": 0}
    ref_a = SimpleNamespace(name="terminal", args={"command": "rm -rf /tmp/demo"}, call_id="coal_A")
    with bridge.call_scope(run, ident, ref_a) as call_a:
        call_a["wait_entry"] = SimpleNamespace(data={"request_id": "req-A"})
        card_a = bridge.pending(run, {"request_id": "req-A", "command": "rm -rf /tmp/demo", "choices": ["once", "session", "deny"]})
        auth.call("decision", {
            "approval_id": card_a["approval_id"], "session_id": "s1", "run_id": run_id, "request_id": "req-A",
            "choice": "session", "request_key": "k-coal-a", "expected_version": 1,
        }, ident)
        bridge.effect(call_a, lambda: (exec_counts.__setitem__("A", exec_counts["A"] + 1) or json.dumps({"exit_code": 0})))

    # Follower B with same tool/args tries to call effect() with approval_ids=[] -> MUST be blocked (0 executions)
    ref_b = SimpleNamespace(name="terminal", args={"command": "rm -rf /tmp/demo"}, call_id="coal_B")
    with bridge.call_scope(run, ident, ref_b) as call_b:
        assert call_b["approval_ids"] == []
        raw_out = bridge.effect(call_b, lambda: (exec_counts.__setitem__("B", exec_counts["B"] + 1) or json.dumps({"exit_code": 0})))
        parsed = json.loads(raw_out)
        assert parsed["code"] == "NATIVE_COALESCED_BYPASS_BLOCKED"
    assert exec_counts == {"A": 1, "B": 0}

    # (b) Verify patch_native_waiter_source & patch_native_runs_source against read-only hermes-c07501ec
    if HERMES_ROOT.is_dir():
        waiter_src = (HERMES_ROOT / "tools/approval_gateway_wait.py").read_text(encoding="utf-8")
        patched_waiter = approval_mod.patch_native_waiter_source(waiter_src)
        assert approval_mod.patch_native_waiter_source(patched_waiter) == patched_waiter
        assert "_ui26_allow_coalesce()" in patched_waiter

        runs_src = (HERMES_ROOT / "gateway/platforms/api_server_runs.py").read_text(encoding="utf-8")
        patched_runs = approval_mod.patch_native_runs_source(runs_src)
        assert approval_mod.patch_native_runs_source(patched_runs) == patched_runs

        # Execute patched _set_run_status & _mark_run_event in isolated namespace to verify multi-approval preservation
        ns = {}
        exec(compile(patched_runs, "patched_api_server_runs.py", "exec"), ns)
        fake_adapter = SimpleNamespace(
            _run_statuses={}, _run_idempotency_ids=set(), _run_streams={},
            _run_shutdown_requested_at=None,
        )
        fake_adapter._set_run_status = lambda *a, **kw: ns["_set_run_status"](fake_adapter, *a, **kw)
        ns["_set_run_status"](fake_adapter, "r-slot", "waiting_for_approval", last_event="approval.request", approval={"request_id": "req-1"})
        ns["_set_run_status"](fake_adapter, "r-slot", "waiting_for_approval", last_event="approval.request", approval={"request_id": "req-2"})
        assert set(fake_adapter._run_statuses["r-slot"]["pending_approvals"].keys()) == {"req-1", "req-2"}

        # Resolving req-1 MUST keep status='waiting_for_approval' and req-2 visible!
        ns["_mark_run_event"](fake_adapter, "r-slot", "approval.responded", choice="once", request_id="req-1", resolved=1)
        st_after_1 = fake_adapter._run_statuses["r-slot"]
        assert st_after_1["status"] == "waiting_for_approval"
        assert st_after_1["approval"]["request_id"] == "req-2"
        assert list(st_after_1["pending_approvals"].keys()) == ["req-2"]

        # Resolving req-2 transitions cleanly to 'running' and clears approval
        ns["_mark_run_event"](fake_adapter, "r-slot", "approval.responded", choice="deny", request_id="req-2", resolved=1)
        st_after_2 = fake_adapter._run_statuses["r-slot"]
        assert st_after_2["status"] == "running"
        assert "approval" not in st_after_2
        assert "pending_approvals" not in st_after_2
    db.close()


def test_w06_3_approval_authority_revoke_and_generation_fence_with_20x_concurrent_race(tmp_path: Path):
    """R21.2: Revoked / generation-superseded queued approval fails closed (0 execs); 20x race executes approved card 1x and revoked card 0x."""
    db = _make_approval_db(tmp_path / "rev.db")
    fence = RevocationFence()
    execs = {"old_card": 0, "new_card": 0, "revoked_card": 0}
    elock = threading.Lock()

    def run_mail(args):
        with elock:
            execs[args["card"]] += 1
        return {"receipt_id": f"rc-{args['card']}", "status": "succeeded"}

    auth = approval_mod.ApprovalAuthority(
        db,
        approve=lambda r, c, req: {"ok": True},
        stop=lambda r: {"run_id": r, "status": "cancelled"},
        revocation_fence=fence,
    )
    auth.bind_action("send_mail", run_mail)

    ident_gen1 = {"authenticated": True, "principal": "u1", "profile": "default", "allowed_sessions": ["s1"], "generation": 1}
    ident_gen2 = {"authenticated": True, "principal": "u1", "profile": "default", "allowed_sessions": ["s1"], "generation": 2}

    # 1) Queue old card at gen=1, then bump generation & create same-named new card at gen=2
    auth.register_pending(
        ident_gen1, approval_id="app-old-1", request_id="req-old-1", session_id="s1", run_id="run-1",
        summary="send_mail", allowed_choices=["once", "deny"], deadline=time.time() + 60,
        action_kind="send_mail", action_args={"card": "old_card"},
        grant_id="grant-1", installation_id="inst-mail", plugin_id="mail-plug",
    )
    fence.revoke("grant-1", plugin_id="mail-plug")
    fence.fence_generation("inst-mail", 1)

    # Registering a card on an already-revoked grant fails closed immediately
    with pytest.raises(approval_mod.ApprovalError) as exc_reg:
        auth.register_pending(
            ident_gen1, approval_id="app-dead", request_id="req-dead", session_id="s1", run_id="run-1",
            summary="send_mail", allowed_choices=["once", "deny"], deadline=time.time() + 60,
            action_kind="send_mail", action_args={"card": "old_card"},
            grant_id="grant-1", installation_id="inst-mail", plugin_id="mail-plug",
        )
    assert exc_reg.value.code == "E_GRANT_REVOKED"

    # Re-enable plugin for gen=2 new card
    fence.re_enable_plugin("mail-plug")
    auth.register_pending(
        ident_gen2, approval_id="app-new-2", request_id="req-new-2", session_id="s1", run_id="run-1",
        summary="send_mail", allowed_choices=["once", "deny"], deadline=time.time() + 60,
        action_kind="send_mail", action_args={"card": "new_card"},
        grant_id="grant-2", installation_id="inst-mail", plugin_id="mail-plug",
    )

    # 20x concurrent execute race on old revoked/stale card -> strictly 0 executions!
    barrier_old = threading.Barrier(20)
    def race_old(idx: int):
        barrier_old.wait(timeout=5.0)
        try:
            auth.call("decision", {
                "approval_id": "app-old-1", "session_id": "s1", "run_id": "run-1", "request_id": "req-old-1",
                "choice": "once", "request_key": f"k-old-{idx}", "expected_version": 1,
            }, ident_gen2)
        except approval_mod.ApprovalError:
            pass
        auth.execute("app-old-1")

    threads_old = [threading.Thread(target=race_old, args=(i,)) for i in range(20)]
    for t in threads_old:
        t.start()
    for t in threads_old:
        t.join(timeout=5.0)
    assert execs["old_card"] == 0

    # 2) Pre-authorized card revoked BEFORE execute() -> strictly 0 executions!
    auth.register_pending(
        ident_gen2, approval_id="app-preauth", request_id="req-preauth", session_id="s1", run_id="run-1",
        summary="send_mail", allowed_choices=["once", "deny"], deadline=time.time() + 60,
        action_kind="send_mail", action_args={"card": "revoked_card"},
        grant_id="grant-preauth", installation_id="inst-mail", plugin_id="mail-plug",
    )
    auth.call("decision", {
        "approval_id": "app-preauth", "session_id": "s1", "run_id": "run-1", "request_id": "req-preauth",
        "choice": "once", "request_key": "k-preauth", "expected_version": 1,
    }, ident_gen2)
    fence.revoke("grant-preauth", plugin_id="mail-plug")
    res_pre = auth.execute("app-preauth")
    assert res_pre["status"] == "cancelled"
    assert execs["revoked_card"] == 0

    # 3) 20x concurrent execute race on valid gen=2 new card -> strictly 1 execution!
    fence.re_enable_plugin("mail-plug")
    auth.call("decision", {
        "approval_id": "app-new-2", "session_id": "s1", "run_id": "run-1", "request_id": "req-new-2",
        "choice": "once", "request_key": "k-new-2", "expected_version": 1,
    }, ident_gen2)
    barrier_new = threading.Barrier(20)
    def race_new():
        barrier_new.wait(timeout=5.0)
        auth.execute("app-new-2")
    threads_new = [threading.Thread(target=race_new) for _ in range(20)]
    for t in threads_new:
        t.start()
    for t in threads_new:
        t.join(timeout=5.0)
    assert execs["new_card"] == 1
    db.close()
