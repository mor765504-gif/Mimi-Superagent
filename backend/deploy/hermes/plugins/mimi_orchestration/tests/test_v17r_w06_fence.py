"""V17R W06-1 & W06-2 Orchestration Fence, Process-Group Quiet, Dead Runner & OAR Restart Tests."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[5]
for _p in (str(ROOT), str(ROOT / "core"), str(ROOT / "deploy" / "hermes" / "plugins")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mimi_orchestration.contracts import stable_id
from mimi_orchestration.execution_port import ProcessProfile, WorkdirLeaseRegistry
from mimi_orchestration.executor_router import ExecutorRouter
from mimi_orchestration.gateway import capabilities as gw_capabilities, start_gateway
from mimi_orchestration.native_executor import NativeExecutor, migration_sql
from mimi_orchestration.oar_adapter import OarExecutorAdapter
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store


def _make_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    migrate(conn)
    for stmt in migration_sql():
        conn.execute(stmt)
    conn.commit()
    return conn


def test_w06_1_process_bridge_holds_lease_while_child_alive_then_sigkills_full_pgid(tmp_path: Path):
    """Preserved R12.1 (lease held while child pgrp alive) + Fixed R12.2 (SIGTERM->SIGKILL reaps full PGID)."""
    async def _run():
        work = tmp_path / "proc_pgrp"
        work.mkdir()
        pid_file = work / "grandchild.pid"
        # Scenario A (preserved): parent exits naturally while detached child stays alive in same PGID.
        script_natural = work / "natural_exit.py"
        script_natural.write_text(
            f"""
import subprocess, sys, time
child = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
with open({str(pid_file)!r}, "w") as f:
    f.write(str(child.pid))
print("DONE", flush=True)
""",
            encoding="utf-8",
        )

        db = _make_db(work / "orch.db")
        store = Store(db)
        epoch = store.acquire_writer("w06-fence-1")
        loop = asyncio.get_running_loop()
        profile = ProcessProfile(
            name="p-nat",
            kind="tool_exec",
            argv=(sys.executable, str(script_natural)),
            cwd=str(work),
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            timeout=30.0,
            output_limit=65536,
            codec="text",
            resource_key="process-slots",
        )
        leases = WorkdirLeaseRegistry()
        bridge = ProcessBridge(loop, {"p-nat": profile}, lambda b, n: True, interval=0.05, workdir_leases=leases)

        def resolve_binding(task):
            return {
                **profile.descriptor(),
                "resource_claims": dict(task["resource_claims"]),
                "resource_capacities": {"process-slots": 1},
                "native_session_key": "sess-1",
                "native_profile_ref": "default",
            }

        rt = Runtime(store, None, writer_epoch=epoch, resolve_binding=resolve_binding, interval=0.05)
        ex = NativeExecutor(db, bridge, rt.record_native_event, input_adapter=bridge)
        rt.adapter = ExecutorRouter(store, ex, ex)
        ctx = {"principal_ref": "u1", "scope_ref": "s1", "origin_event_id": "e1", "writer_epoch": epoch}

        sub_a = rt.submit_plan(ctx, "req-a", 1, [{
            "node_key": "a", "goal": "run a", "context_refs": [],
            "result_rule": {"kind": "native_check", "name": "native_summary_equals", "expected": "DONE"},
            "execution_profile_ref": "p-nat", "environment_ref": "env1",
            "resource_claims": {"process-slots": 1},
        }], [])
        task_a_id = sub_a["refs"]["a"]
        leader_pid = None
        child_pid = None
        try:
            await rt.pump()
            att_a_id = store.get("tasks", task_a_id)["current_attempt"]
            await bridge.wait(att_a_id)
            await rt.pump()
            leader_pid = bridge.tickets[att_a_id]["process"].pid
            child_pid = int(pid_file.read_text().strip())

            # Parent exited naturally, but child in same PGID is alive -> quiet=False, lease held, Task B blocked!
            sub_b = rt.submit_plan(ctx, "req-b", 2, [{
                "node_key": "b", "goal": "run b", "context_refs": [],
                "result_rule": {"kind": "native_check", "name": "native_summary_equals", "expected": "DONE"},
                "execution_profile_ref": "p-nat", "environment_ref": "env1",
                "resource_claims": {"process-slots": 1},
            }], [])
            task_b_id = sub_b["refs"]["b"]
            await rt.pump()

            assert store.get("attempts", att_a_id)["quiet"] is False
            assert leases.holder(work) == att_a_id
            assert store.get("tasks", task_b_id)["current_attempt"] is None
            assert store.get("tasks", task_b_id)["waiting_reason"] == "WAIT_RESOURCE"

            # Now stop + reconcile on finished-but-unquiet ticket MUST SIGKILL surviving child PGID!
            assert bridge.stop(att_a_id) is True
            await bridge.reconcile(att_a_id, {})
            assert bridge.tickets[att_a_id]["quiet"] is True
            assert leases.holder(work) is None
            with pytest.raises(ProcessLookupError):
                os.killpg(leader_pid, 0)
            await bridge.close()
        finally:
            if leader_pid is not None:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(leader_pid, signal.SIGKILL)
            if child_pid is not None:
                with suppress(ProcessLookupError, PermissionError):
                    os.kill(child_pid, signal.SIGKILL)
            db.close()

    asyncio.run(_run())


def test_w06_1_process_bridge_stop_sigkills_sigterm_ignoring_child_when_leader_exits(tmp_path: Path):
    """R12.2: Leader exits on SIGTERM while child ignores SIGTERM -> _terminate escalates to SIGKILL on PGID."""
    async def _run():
        work = tmp_path / "proc_sigkill"
        work.mkdir()
        pid_file = work / "child.pid"
        script = work / "leader_exits_child_ignores.py"
        script.write_text(
            f"""
import os, signal, subprocess, sys, time
child = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
with open({str(pid_file)!r}, "w") as f:
    f.write(str(child.pid))
def on_term(signum, frame):
    os._exit(0)
signal.signal(signal.SIGTERM, on_term)
print("READY", flush=True)
time.sleep(60)
""",
            encoding="utf-8",
        )
        db = _make_db(work / "orch.db")
        store = Store(db)
        epoch = store.acquire_writer("w06-fence-2")
        loop = asyncio.get_running_loop()
        profile = ProcessProfile(
            name="p-kill",
            kind="tool_exec",
            argv=(sys.executable, str(script)),
            cwd=str(work),
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            timeout=30.0,
            output_limit=65536,
            codec="text",
            resource_key="process-slots",
        )
        leases = WorkdirLeaseRegistry()
        bridge = ProcessBridge(loop, {"p-kill": profile}, lambda b, n: True, interval=0.05, workdir_leases=leases)

        def resolve_binding(task):
            return {
                **profile.descriptor(),
                "resource_claims": dict(task["resource_claims"]),
                "resource_capacities": {"process-slots": 1},
                "native_session_key": "sess-2",
                "native_profile_ref": "default",
            }

        rt = Runtime(store, None, writer_epoch=epoch, resolve_binding=resolve_binding, interval=0.05)
        ex = NativeExecutor(db, bridge, rt.record_native_event, input_adapter=bridge)
        rt.adapter = ExecutorRouter(store, ex, ex)
        ctx = {"principal_ref": "u1", "scope_ref": "s1", "origin_event_id": "e1", "writer_epoch": epoch}
        sub_a = rt.submit_plan(ctx, "req-a", 1, [{
            "node_key": "a", "goal": "run a", "context_refs": [],
            "result_rule": {"kind": "native_check", "name": "native_summary_equals", "expected": "ok"},
            "execution_profile_ref": "p-kill", "environment_ref": "env1",
            "resource_claims": {"process-slots": 1},
        }], [])
        task_a_id = sub_a["refs"]["a"]
        leader_pid = None
        child_pid = None
        try:
            await rt.pump()
            att_a_id = store.get("tasks", task_a_id)["current_attempt"]
            await bridge.wait_started(att_a_id)
            for _ in range(40):
                if pid_file.exists() and pid_file.read_text().strip():
                    break
                await asyncio.sleep(0.05)
            child_pid = int(pid_file.read_text().strip())
            leader_pid = bridge.tickets[att_a_id]["process"].pid

            t_a = store.get("tasks", task_a_id)
            rt.stop_task(ctx, "req-stop", task_a_id, t_a["generation"], "user_stop")
            await rt.pump()
            await bridge.wait(att_a_id)
            await rt.pump()

            assert store.get("attempts", att_a_id)["quiet"] is True
            assert leases.holder(work) is None
            with pytest.raises(ProcessLookupError):
                os.killpg(leader_pid, 0)
            # bridge.close() must complete cleanly without PROCESS_STOP_UNCONFIRMED
            await bridge.close()
        finally:
            if leader_pid is not None:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(leader_pid, signal.SIGKILL)
            if child_pid is not None:
                with suppress(ProcessLookupError, PermissionError):
                    os.kill(child_pid, signal.SIGKILL)
            db.close()

    asyncio.run(_run())


def test_w06_1_runtime_complete_and_project_fence_stale_attempt_across_20x_race(tmp_path: Path):
    """R12.3: Late stale Attempt A events/completions NEVER pollute live Attempt B (including 20x stale flood)."""
    async def _run():
        db = _make_db(tmp_path / "rt.db")
        store = Store(db)
        epoch = store.acquire_writer("w06-rt")

        class StubAdapter:
            async def ensure_started(self, attempt_id, basis, binding):
                return {"status": "BOUND", "native_ref": {"delegation_id": f"del-{attempt_id}"}}
            async def observe(self, attempt_id):
                return {"status": "TERMINAL", "native_ref": {"delegation_id": f"del-{attempt_id}"}}
            async def recovery_snapshot(self, attempt_id):
                return {"status": "TERMINAL", "events": []}
            async def request_stop(self, attempt_id, native_ref, stop_id):
                return {"status": "STOP_REQUESTED", "native_ref": native_ref}

        rt = Runtime(
            store, StubAdapter(), writer_epoch=epoch,
            resolve_binding=lambda t: {"resource_capacities": {"slot": 1}},
            interval=0.05,
        )
        ctx = {"principal_ref": "u1", "scope_ref": "s1", "origin_event_id": "e1", "writer_epoch": epoch}
        tid = rt.submit_plan(ctx, "req-1", 1, [{
            "node_key": "t1", "goal": "work", "context_refs": [],
            "result_rule": {"kind": "native_check", "name": "native_summary_equals", "expected": "ok"},
            "execution_profile_ref": "p1", "environment_ref": "e1",
            "resource_claims": {"slot": 1},
        }], [])["refs"]["t1"]
        await rt.pump()
        t1 = store.get("tasks", tid)
        att_a = t1["current_attempt"]
        ref_a = store.get("attempts", att_a)["native_ref"]

        rt.stop_task(ctx, "req-stop", tid, t1["generation"], "stop_a")
        rt.record_native_event({
            "event_id": f"del-{att_a}:quiet", "attempt_id": att_a, "native_ref": ref_a,
            "native_seq": 1, "kind": "execution_quiet", "evidence_ref": "q1",
        })
        rt.resume_task(ctx, "req-resume", tid, t1["revision"])
        await rt.pump()
        await rt.pump()

        t_b = store.get("tasks", tid)
        att_b = t_b["current_attempt"]
        assert att_b != att_a and t_b["generation"] == 2 and t_b["disposition"] == "OPEN"

        # Seed a result owned by Attempt B so late Attempt A execution_finished tries to hit RECEIPT_CONFLICT
        with store.atomic(epoch):
            store.put("results", "shared-res-id", {
                "result_id": "shared-res-id", "task_id": tid, "attempt_id": att_b,
                "receipt_id": "r-b", "result_ref": "ref-b", "basis": store.get("attempts", att_b)["basis"],
                "valid": True, "verified": False,
            })

        # Flood 20 late completions (CANCELLED, WAIT_USER, UNKNOWN, WAIT_AUTH, NOT_STARTED) + late conflicting events from A
        stale_statuses = ["CANCELLED", "WAIT_USER", "UNKNOWN", "WAIT_AUTH", "WAIT_PROVIDER"] * 4
        for idx, st in enumerate(stale_statuses):
            aid = stable_id("stop", (att_a, f"late-{idx}"))
            with store.atomic(epoch):
                store.put("actions", aid, {
                    "action_id": aid, "kind": "stop", "state": "INFLIGHT",
                    "due": 0, "payload": {"attempt_id": att_a}, "created": time.time(),
                })
                rt._complete(store.get("actions", aid), {"status": st, "native_ref": ref_a})
            rt.record_native_event({
                "event_id": f"del-{att_a}:late_fin:{idx}", "attempt_id": att_a, "native_ref": ref_a,
                "native_seq": 10 + idx, "kind": "execution_finished", "evidence_ref": f"f-{idx}",
                "receipt_id": f"r-a-{idx}", "result_ref": f"ref-a-{idx}", "result_id": "shared-res-id",
                "basis": store.get("attempts", att_a)["basis"],
            })

        after = store.get("tasks", tid)
        assert after["current_attempt"] == att_b
        assert after["generation"] == 2
        assert after["disposition"] == "OPEN"
        assert after["stop_requested"] is False
        assert after["waiting_reason"] is None
        assert after["repair_needed"] is None
        db.close()

    asyncio.run(_run())


def test_w06_1_oar_request_stop_fail_closed_and_gateway_dead_runner(tmp_path: Path):
    """R12.4 (fail-closed OAR stop) + R18.3 (dead Runtime._runner detected by capabilities & start_gateway)."""
    async def _run():
        work = tmp_path / "oar_stop"
        work.mkdir()
        db = _make_db(work / "orch.db")
        leases = WorkdirLeaseRegistry()
        stop_mode = {"status": "stopping"}

        def fake_runner(argv, **kwargs):
            if "-v" in argv:
                return {"returncode": 0, "stdout": "v24.1.0\n", "stderr": ""}
            if "--version" in argv:
                return {"returncode": 0, "stdout": "0.130.1\n", "stderr": ""}
            if "orient" in argv:
                return {"returncode": 0, "stdout": json.dumps({"authenticated": True, "status": "ready"}), "stderr": ""}
            if "run" in argv:
                return {"returncode": 0, "stdout": json.dumps({"status": "running", "session_id": "oar-s1"}), "stderr": ""}
            if "stop" in argv:
                return {"returncode": 0, "stdout": json.dumps({"status": stop_mode["status"]}), "stderr": ""}
            return {"returncode": 0, "stdout": "{}", "stderr": ""}

        adapter = OarExecutorAdapter(
            connection=db, runner=fake_runner, cwd=work, workdir_leases=leases,
            which=lambda n: f"/usr/bin/{n}", check_npx=False,
        )
        basis = {"task_revision": 1, "dependency_results": {}, "required_input_ids": []}
        s = await adapter.ensure_started("att-1", basis, {"goal": "work", "oar_runtime": "claude"})
        assert leases.holder(work) == "att-1"

        # Non-terminal 'stopping' -> MUST stay UNKNOWN, stop_confirmed=False, no execution_quiet, lease held
        r1 = await adapter.request_stop("att-1", s["native_ref"], "stop-1")
        assert r1["status"] == "UNKNOWN"
        assert r1["stop_confirmed"] is False
        assert not any(e.get("kind") == "execution_quiet" for e in r1.get("events", []))
        assert leases.holder(work) == "att-1"

        # Confirmed terminal 'cancelled' -> CANCELLED, stop_confirmed=True, execution_quiet emitted, lease released
        stop_mode["status"] = "cancelled"
        r2 = await adapter.request_stop("att-1", s["native_ref"], "stop-1")
        assert r2["status"] == "CANCELLED"
        assert r2["stop_confirmed"] is True
        assert any(e.get("kind") == "execution_quiet" for e in r2.get("events", []))
        assert leases.holder(work) is None

        # Dead Runtime._runner detection (R18.3)
        store = Store(db)
        epoch = store.acquire_writer("broker-1")
        rt = Runtime(store, adapter, writer_epoch=epoch, resolve_binding=lambda t: {}, interval=0.05)
        await rt.start()
        store.acquire_writer("stealer-2")
        rt.wake()
        await asyncio.sleep(0.15)
        assert rt._runner is not None and rt._runner.done()
        dead_service = SimpleNamespace(runtime=rt, closed=False, accepting=True)
        runner = SimpleNamespace(_mimi_orchestration=dead_service)
        caps = gw_capabilities(runner)
        assert caps["enabled"] is False
        assert caps["accepting"] is False
        assert caps["waiting_reason"] == "RUNTIME_RUNNER_DEAD"
        restarted = await start_gateway(runner)
        assert runner._mimi_orchestration is not dead_service
        assert dead_service.closed is True
        assert restarted["enabled"] is False  # no host_db on stub runner, cleanly fenced instead of reusing dead service
        db.close()

    asyncio.run(_run())


def test_w06_2_oar_deliver_durable_unknown_no_blind_retry_and_cold_restart_leases(tmp_path: Path):
    """R13.4 (deliver timeout -> durable UNKNOWN/RECONCILING, writes == 1) + R18.4 (cold restart canonical & leases)."""
    async def _run():
        work = tmp_path / "oar_deliv"
        work.mkdir()
        db_path = work / "oar.db"
        db = _make_db(db_path)
        store = Store(db)
        epoch = store.acquire_writer("w06-oar")
        deliver_writes = {"count": 0}

        def fake_runner(argv, **kwargs):
            if "-v" in argv:
                return {"returncode": 0, "stdout": "v24.1.0\n", "stderr": ""}
            if "--version" in argv:
                return {"returncode": 0, "stdout": "0.130.1\n", "stderr": ""}
            if "orient" in argv:
                return {"returncode": 0, "stdout": json.dumps({"authenticated": True, "status": "running", "session_id": "oar-s1"}), "stderr": ""}
            if "run" in argv and "--resume" not in argv:
                return {"returncode": 0, "stdout": json.dumps({"status": "running", "session_id": "oar-s1"}), "stderr": ""}
            if "run" in argv and "--resume" in argv:
                deliver_writes["count"] += 1
                if deliver_writes["count"] == 1:
                    raise TimeoutError("timed out after remote write")
                return {"returncode": 0, "stdout": json.dumps({"status": "running", "session_id": "oar-s1"}), "stderr": ""}
            return {"returncode": 0, "stdout": "{}", "stderr": ""}

        leases1 = WorkdirLeaseRegistry()
        oar1 = OarExecutorAdapter(
            connection=db, store=store, runner=fake_runner, cwd=work, workdir_leases=leases1,
            which=lambda n: f"/usr/bin/{n}", check_npx=False,
        )
        rt = Runtime(
            store, oar1, writer_epoch=epoch,
            resolve_binding=lambda t: {"backend_kind": "oar", "oar_runtime": "claude", "resource_capacities": {"oar-slots": 1}},
            interval=0.01,
        )
        ctx = {"principal_ref": "u1", "scope_ref": "s1", "origin_event_id": "e1", "writer_epoch": epoch}
        tid = rt.submit_plan(ctx, "req-oar", 1, [{
            "node_key": "n1", "goal": "start", "context_refs": [],
            "result_rule": {"kind": "native_check", "name": "native_summary_equals", "expected": "ok"},
            "execution_profile_ref": "oar-p", "environment_ref": "env1",
            "resource_claims": {"oar-slots": 1},
        }], [])["refs"]["n1"]
        await rt.pump()
        rt.append_context(ctx, "req-ctx-1", tid, "msg-1", "mutating follow-up")
        await rt.pump()  # deliver hits TimeoutError -> UNKNOWN -> RECONCILING
        await asyncio.sleep(0.02)
        await rt.pump()  # MUST NOT blindly retry deliver!
        await rt.pump()
        assert deliver_writes["count"] == 1

        att_id = store.get("tasks", tid)["current_attempt"]
        ref = store.get("attempts", att_id)["native_ref"]
        delivs = [d for d in store.all("deliveries") if d["attempt_id"] == att_id]
        assert len(delivs) == 1 and delivs[0]["phase"] == "RECONCILING"

        # Cold restart: new sqlite connection, new WorkdirLeaseRegistry, new OarExecutorAdapter
        db.close()
        db2 = sqlite3.connect(str(db_path), check_same_thread=False)
        leases2 = WorkdirLeaseRegistry()
        oar2 = OarExecutorAdapter(
            connection=db2, runner=fake_runner, cwd=work, workdir_leases=leases2,
            which=lambda n: f"/usr/bin/{n}", check_npx=False,
        )
        # 1) Retrying the timed-out delivery_id after cold restart MUST still return UNKNOWN without 2nd write!
        d_id = delivs[0]["delivery_id"]
        inp = [i for i in store.all("inputs") if i["task_id"] == tid][0] if False else None
        # Re-read exact input from mimi_oar_deliveries
        row = db2.execute("SELECT payload FROM mimi_oar_deliveries WHERE delivery_id=?", (d_id,)).fetchone()
        saved = json.loads(row[0])
        retry_after_restart = await oar2.deliver(d_id, ref, saved["input"], saved["basis"])
        assert retry_after_restart["status"] == "UNKNOWN"
        assert deliver_writes["count"] == 1

        # 2) Workdir lease restored after cold restart: new attempt B in same cwd MUST be blocked!
        basis2 = {"task_revision": 1, "dependency_results": {}, "required_input_ids": []}
        s2 = await oar2.ensure_started("att-cold-b", basis2, {"goal": "g2", "oar_runtime": "claude"})
        assert s2["status"] == "WAIT_RESOURCE"
        assert s2["error"] == "shared_cwd_conflict"

        # 3) Concurrent 20x WorkdirLeaseRegistry acquire race -> strictly 1 winner
        race_leases = WorkdirLeaseRegistry()
        race_dir = work / "race_cwd"
        race_dir.mkdir()
        barrier = threading.Barrier(20)
        winners = []
        wlock = threading.Lock()

        def try_acquire(idx: int):
            barrier.wait(timeout=5.0)
            if race_leases.acquire(f"att-{idx}", race_dir):
                with wlock:
                    winners.append(idx)

        threads = [threading.Thread(target=try_acquire, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        assert len(winners) == 1
        db2.close()

    asyncio.run(_run())
