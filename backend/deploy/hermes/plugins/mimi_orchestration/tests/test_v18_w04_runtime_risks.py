"""V18 W04 orchestration runtime, process bridge, reliability patch, and policy risk tests (H04, H13-H17, H20-H21)."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import importlib.util
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading
import time
import unittest

import pytest

ROOT = Path(__file__).resolve().parents[5]
PLUGINS_DIR = ROOT / "deploy" / "hermes" / "plugins"
for _p in (str(ROOT), str(PLUGINS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from deploy.hermes import patch_hermes_v17r_reliability as rel_patch
from mimi_orchestration.contracts import ContractError, stable_id
from mimi_orchestration.execution_port import ProcessProfile, WorkdirLeaseRegistry
from mimi_orchestration.native_executor import NativeExecutor, migration_sql
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store


def _load_policy():
    spec = importlib.util.spec_from_file_location("w04_policy", PLUGINS_DIR / "mimi_capabilities" / "policy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_db(path: Path | str = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    migrate(conn)
    for stmt in migration_sql():
        conn.execute(stmt)
    conn.commit()
    return conn


def _node(key: str = "n1", claims=None):
    return {
        "node_key": key,
        "goal": f"goal-{key}",
        "context_refs": [],
        "result_rule": {"kind": "native_check", "name": "ok"},
        "execution_profile_ref": "p",
        "environment_ref": "e",
        "resource_claims": claims or {"cpu": 1},
    }


# ----------------------------------------------------------------------
# H13: Cold recovery of non-start INFLIGHT actions enters RECONCILING
# ----------------------------------------------------------------------


def test_h13_cold_recovery_non_start_inflight_enters_reconciling_before_retry():
    async def _run():
        conn = _make_db()
        store = Store(conn)
        epoch = store.acquire_writer("w04-h13")
        deliver_calls = []
        observe_calls = []

        class Adapter:
            async def ensure_started(self, attempt_id, basis, binding):
                return {"status": "BOUND", "native_ref": {"id": attempt_id}}

            async def observe(self, attempt_id):
                observe_calls.append(attempt_id)
                return {"status": "BOUND", "native_ref": {"id": attempt_id}, "events": []}

            async def recovery_snapshot(self, attempt_id):
                return {"events": []}

            async def deliver(self, delivery_id, native_ref, inp, basis):
                deliver_calls.append(delivery_id)
                return {"status": "QUEUED"}

        rt = Runtime(
            store,
            Adapter(),
            writer_epoch=epoch,
            resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}},
            interval=0.05,
        )
        ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": "e1", "writer_epoch": epoch}
        tid = rt.submit_plan(ctx, "req-h13", 1, [_node("n1")], [])["refs"]["n1"]
        await rt.pump()
        att_id = store.get("tasks", tid)["current_attempt"]

        # Seed a delivery + INFLIGHT deliver action simulating crash right after dispatch
        deliv_id = stable_id("deliv", att_id)
        act_id = stable_id("deliver", deliv_id)
        with store.atomic(epoch):
            store.put("deliveries", deliv_id, {
                "delivery_id": deliv_id,
                "attempt_id": att_id,
                "message_id": "m1",
                "phase": "PENDING",
            })
            store.put("actions", act_id, {
                "action_id": act_id,
                "kind": "deliver",
                "state": "INFLIGHT",
                "due": 0,
                "created": time.time(),
                "payload": {
                    "attempt_id": att_id,
                    "delivery_id": deliv_id,
                    "input": {"message_id": "m1"},
                    "basis": store.get("attempts", att_id)["basis"],
                },
            })

        # Cold takeover
        epoch2 = store.acquire_writer("w04-h13-cold")
        rt2 = Runtime(
            store,
            Adapter(),
            writer_epoch=epoch2,
            resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}},
            interval=0.05,
        )
        await rt2.pump()

        # MUST NOT blindly re-deliver! Must enter RECONCILING and run observe readback.
        assert deliver_calls == []
        assert observe_calls == [att_id]
        assert store.get("actions", act_id)["state"] == "RECONCILING"
        assert store.get("deliveries", deliv_id)["phase"] == "RECONCILING"
        conn.close()

    asyncio.run(_run())


# ----------------------------------------------------------------------
# H14: pump() executes pending actions concurrently via asyncio.gather
# ----------------------------------------------------------------------


def test_h14_pump_executes_pending_actions_concurrently():
    async def _run():
        conn = _make_db()
        store = Store(conn)
        epoch = store.acquire_writer("w04-h14")
        started = []

        class ConcurrentAdapter:
            async def ensure_started(self, attempt_id, basis, binding):
                started.append(attempt_id)
                await asyncio.sleep(0.22)
                return {"status": "BOUND", "native_ref": {"id": attempt_id}}

            async def observe(self, attempt_id):
                return {"status": "BOUND", "events": []}

            async def recovery_snapshot(self, attempt_id):
                return {"events": []}

        rt = Runtime(
            store,
            ConcurrentAdapter(),
            writer_epoch=epoch,
            resolve_binding=lambda t: {"resource_capacities": {"cpu": 4}},
            interval=0.05,
            action_timeout=2.0,
            batch_size=8,
        )
        ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": "e1", "writer_epoch": epoch}
        rt.submit_plan(ctx, "req-h14", 1, [_node("a"), _node("b"), _node("c")], [])

        t0 = time.monotonic()
        await rt.pump()
        elapsed = time.monotonic() - t0
        assert len(started) == 3
        # Sequential would take >= 0.66s; concurrent completes well under 0.48s
        assert elapsed < 0.48, f"pump() appears sequential: elapsed={elapsed:.3f}s"
        conn.close()

    asyncio.run(_run())


# ----------------------------------------------------------------------
# H15: _run() self-heals on unexpected scheduler exception, still exits on STALE_WRITER
# ----------------------------------------------------------------------


def test_h15_run_loop_self_heals_unexpected_exception_and_surfaces_stale_writer():
    async def _run():
        conn = _make_db()
        store = Store(conn)
        epoch = store.acquire_writer("w04-h15")

        class StubAdapter:
            async def ensure_started(self, attempt_id, basis, binding):
                return {"status": "BOUND", "native_ref": {"id": attempt_id}}

            async def observe(self, attempt_id):
                return {"status": "BOUND", "events": []}

            async def recovery_snapshot(self, attempt_id):
                return {"events": []}

        rt = Runtime(store, StubAdapter(), writer_epoch=epoch, resolve_binding=lambda t: {}, interval=0.02)
        orig_pump = rt.pump
        calls = {"count": 0}

        async def flaky_pump():
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient_scheduler_glitch")
            return await orig_pump()

        rt.pump = flaky_pump
        await rt.start()
        await asyncio.sleep(0.12)

        # Loop survived transient RuntimeError, recorded diagnostic, and kept running
        assert calls["count"] >= 2
        assert rt._runner is not None and not rt._runner.done()
        assert rt._last_loop_error is not None
        assert rt._last_loop_error["error_type"] == "RuntimeError"
        assert rt._consecutive_loop_errors == 0  # cleared after self-healed pump

        # STALE_WRITER still cleanly terminates the loop
        store.acquire_writer("stealer")
        rt.wake()
        await asyncio.sleep(0.08)
        assert rt._runner.done()
        await rt.close()
        conn.close()

    asyncio.run(_run())


# ----------------------------------------------------------------------
# H20: ProcessBridge opt-in reap_pgid_on_normal_exit + safe default preserved
# ----------------------------------------------------------------------


def test_h20_process_bridge_reap_pgid_on_normal_exit_opt_in_and_default(tmp_path: Path):
    async def _run():
        work = tmp_path / "h20"
        work.mkdir()
        pid_file = work / "grandchild.pid"
        script = work / "spawn_child.py"
        script.write_text(
            f"""
import subprocess, sys
c = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
open({str(pid_file)!r}, "w").write(str(c.pid))
print("OK", flush=True)
""",
            encoding="utf-8",
        )
        profile = ProcessProfile(
            name="p-h20",
            kind="tool_exec",
            argv=(sys.executable, str(script)),
            cwd=str(work),
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            timeout=10.0,
            output_limit=4096,
            codec="text",
            resource_key="process-slots",
        )
        db = _make_db(work / "h20.db")
        leases = WorkdirLeaseRegistry()
        events = []

        # 1) Opt-in reap_pgid_on_normal_exit=True kills surviving descendant, confirms quiet, releases lease
        bridge_reap = ProcessBridge(
            asyncio.get_running_loop(),
            {"p-h20": profile},
            lambda *_: True,
            interval=0.02,
            workdir_leases=leases,
            reap_pgid_on_normal_exit=True,
        )
        ex = NativeExecutor(db, bridge_reap, events.append, input_adapter=bridge_reap)
        basis = {"task_revision": 1, "dependency_results": {}, "required_input_ids": []}
        binding = {
            **profile.descriptor(),
            "goal": "run",
            "principal_ref": "u1",
            "scope_ref": "s1",
            "execution_profile_ref": "p-h20",
            "environment_ref": "e1",
        }
        child_pid = None
        try:
            started_res = await ex.ensure_started("att-reap", basis, binding)
            assert started_res["status"] == "BOUND", started_res
            await bridge_reap.wait("att-reap")
            child_pid = int(pid_file.read_text().strip())
            assert bridge_reap.tickets["att-reap"]["quiet"] is True
            assert leases.holder(work) is None
            with pytest.raises(ProcessLookupError):
                os.kill(child_pid, 0)
            await bridge_reap.close()
        finally:
            if child_pid is not None:
                with suppress(ProcessLookupError, PermissionError):
                    os.kill(child_pid, signal.SIGKILL)

        # 2) Preserved safe default (reap_pgid_on_normal_exit=False): quiet=False, lease held until close()
        work_def = tmp_path / "h20_def"
        work_def.mkdir()
        pid_file_def = work_def / "grandchild_def.pid"
        script_def = work_def / "spawn_child_def.py"
        script_def.write_text(
            f"""
import subprocess, sys
c = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
open({str(pid_file_def)!r}, "w").write(str(c.pid))
print("OK", flush=True)
""",
            encoding="utf-8",
        )
        profile_def = ProcessProfile(
            name="p-h20-def",
            kind="tool_exec",
            argv=(sys.executable, str(script_def)),
            cwd=str(work_def),
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            timeout=10.0,
            output_limit=4096,
            codec="text",
            resource_key="process-slots",
        )
        bridge_def = ProcessBridge(
            asyncio.get_running_loop(),
            {"p-h20-def": profile_def},
            lambda *_: True,
            interval=0.02,
            workdir_leases=leases,
        )
        ex_def = NativeExecutor(db, bridge_def, events.append, input_adapter=bridge_def)
        binding_def = {
            **profile_def.descriptor(),
            "goal": "run-def",
            "principal_ref": "u1",
            "scope_ref": "s1",
            "execution_profile_ref": "p-h20-def",
            "environment_ref": "e1",
        }
        child_pid_def = None
        try:
            started_def = await ex_def.ensure_started("att-def", basis, binding_def)
            assert started_def["status"] == "BOUND", started_def
            await bridge_def.wait("att-def")
            child_pid_def = int(pid_file_def.read_text().strip())
            assert bridge_def.tickets["att-def"]["quiet"] is False
            assert leases.holder(work_def) == "att-def"
            await bridge_def.close()
            assert bridge_def.tickets["att-def"]["quiet"] is True
            assert leases.holder(work_def) is None
        finally:
            if child_pid_def is not None:
                with suppress(ProcessLookupError, PermissionError):
                    os.kill(child_pid_def, signal.SIGKILL)
            db.close()

    asyncio.run(_run())


# ----------------------------------------------------------------------
# H04, H16, H17: patch_hermes_v17r_reliability.py behavioral proofs
# ----------------------------------------------------------------------


def test_h04_registry_patch_bounds_executor_and_caches_negative_ttl():
    source = (
        "import threading\n"
        "_check_fn_cache_lock = threading.RLock()\n"
        "_check_fn_cache = {}\n"
        "def _prune_check_fn_caches(now):\n"
        "    return None\n"
        "def run_check(cache_key, fn, now):\n"
        "    with _check_fn_cache_lock:\n"
        "        _prune_check_fn_caches(now)  # leaves only entries within TTL\n"
        "        cached = _check_fn_cache.get(cache_key)\n"
        "        if cached is not None:\n"
        "            return cached[1]\n"
        "    exc_info = None\n"
        "    try:\n"
        "        value, outcome = bool(fn()), \"returned False\"\n"
        "    except Exception as exc:\n"
        "        # Keep the exception for the verdict log below (emitted outside this block, where\n"
        "        # ``exc_info=True`` would resolve to nothing): a check_fn that raises is a bug in the probe\n"
        "        # or its resolver, and a bare \"raised\" verdict reads as \"nothing configured\" (#87950).\n"
        "        value, outcome, exc_info = False, \"raised\", exc\n"
        "    return value\n"
    )
    patched = rel_patch.patch(source, "tools/registry.py")
    assert "_v17r_check_fn_executor" in patched
    assert "_v17r_check_fn_neg_cache" in patched
    # Idempotent re-patch succeeds
    assert rel_patch.patch(patched, "tools/registry.py") == patched

    ns: dict = {}
    exec(patched, ns)
    calls = {"n": 0}
    release = threading.Event()

    def slow_probe():
        calls["n"] += 1
        release.wait(timeout=2.0)
        return True

    os.environ["HERMES_CHECK_FN_TIMEOUT_S"] = "0.05"
    os.environ["HERMES_CHECK_FN_NEG_TTL_S"] = "5.0"
    os.environ["HERMES_CHECK_FN_MAX_WORKERS"] = "2"
    try:
        assert ns["run_check"]("k-slow", slow_probe, 1.0) is False
        # Repeated calls within negative TTL MUST NOT spawn additional probes!
        for _ in range(5):
            assert ns["run_check"]("k-slow", slow_probe, 2.0) is False
        assert calls["n"] == 1
    finally:
        release.set()
        ns["_v17r_check_fn_executor"].shutdown(wait=True)
        os.environ.pop("HERMES_CHECK_FN_TIMEOUT_S", None)
        os.environ.pop("HERMES_CHECK_FN_NEG_TTL_S", None)
        os.environ.pop("HERMES_CHECK_FN_MAX_WORKERS", None)


def test_h16_async_delegation_patch_fences_stalled_record_by_attempt_and_generation():
    source = (
        "import threading\n"
        "_records_lock = threading.Lock()\n"
        "_ACTIVE_STATES = {'running', 'queued'}\n"
        "_records = {}\n"
        "def complete(delegation_id, status, attempt_id=None, generation=None, result=None):\n"
        "    with _records_lock:\n"
        "        record = _records.get(delegation_id)\n"
        "        if record is None or record.get(\"status\") not in _ACTIVE_STATES:\n"
        "            return\n"
        "        record[\"status\"] = \"finalizing\"\n"
    )
    patched = rel_patch.patch(source, "tools/async_delegation.py")
    assert rel_patch.patch(patched, "tools/async_delegation.py") == patched

    ns: dict = {}
    exec(patched, ns)
    ns["_records"]["del-1"] = {"status": "stalled", "attempt_id": "att-2", "generation": 2}

    # Stale attempt-1 or missing tokens MUST NOT supersede stalled record owned by att-2/gen-2
    ns["complete"]("del-1", "completed", attempt_id="att-1", generation=1)
    assert ns["_records"]["del-1"]["status"] == "stalled"
    ns["complete"]("del-1", "completed")
    assert ns["_records"]["del-1"]["status"] == "stalled"
    ns["complete"]("del-1", "completed", attempt_id="att-2", generation=1)
    assert ns["_records"]["del-1"]["status"] == "stalled"

    # Matching attempt_id AND generation succeeds
    ns["complete"]("del-1", "completed", attempt_id="att-2", generation=2)
    assert ns["_records"]["del-1"]["status"] == "finalizing"


def test_h17_run_notifications_patch_removes_64_cap():
    source = (
        "def format_notifications(entries):\n"
        "    if entries:\n"
        "        shown = entries[:10]\n"
        "        return shown\n"
    )
    patched = rel_patch.patch(source, "gateway/run_notifications.py")
    assert "entries[:64]" not in patched
    assert "entries[:10]" not in patched
    assert rel_patch.patch(patched, "gateway/run_notifications.py") == patched

    ns: dict = {}
    exec(patched, ns)
    items = [f"n-{i}" for i in range(100)]
    assert len(ns["format_notifications"](items)) == 100


# ----------------------------------------------------------------------
# H21: policy.py preserves full active tool inventory >32/12 tools
# ----------------------------------------------------------------------


def test_h21_policy_preserves_full_inventory_above_32_and_12_tools():
    policy = _load_policy()
    tools = [
        {
            "tool_key": f"plugin::mcp.srv{i % 4}::mcp::srv{i % 4}::tool_{i:02d}",
            "plugin_id": f"mcp.srv{i % 4}",
            "raw_provider_id": "mcp",
            "raw_server_id": f"srv{i % 4}",
            "raw_tool_name": f"tool_{i:02d}",
            "runtime_kind": "mcp",
            "description": f"Tool {i}",
        }
        for i in range(60)
    ]
    summary = policy.summarize_plugin_chat_tools({"tools": tools, "uncallable_summary": []})
    assert summary["callable_tool_count"] == 60
    assert len(summary["callable_tools"]) == 60

    stmt = policy.format_plugin_tools_statement(summary)
    for i in range(60):
        assert f"tool_{i:02d}" in stmt

    cap_text = policy.capability_statement(
        {"delegate_task": False, "plugins_summary": summary},
        {"provider": "openrouter", "model": "deepseek/deepseek-v4-flash"},
    )
    assert len(cap_text) <= 4000
    assert "tool_59" in cap_text

    # Parameterized explicit max_tools still respected when caller asks for a subset
    capped = policy.summarize_plugin_chat_tools({"tools": tools}, max_tools=10)
    assert capped["callable_tool_count"] == 10
