"""V17R W04 tests for AWC-1, AWC-4, AWC-5, and AWC-7 in mimi_orchestration."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
import unittest

PLUGINS_DIR = Path(__file__).resolve().parents[2]
if str(PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGINS_DIR))

from mimi_orchestration.gateway import GatewayService, HostPolicy, capabilities
from mimi_orchestration.oar_adapter import OarExecutorAdapter
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store


def _node(key="n1", claims=None, profile="p", env="e"):
    return {
        "node_key": key,
        "goal": f"goal-{key}",
        "context_refs": [],
        "result_rule": {"kind": "native_check", "name": "ok"},
        "execution_profile_ref": profile,
        "environment_ref": env,
        "resource_claims": claims or {"cpu": 1},
    }


class TestW04OrchestrationRuntime(unittest.IsolatedAsyncioTestCase):
    async def test_awc1_due_now_immediate_repump_and_safe_close_wake(self):
        """AWC-1: post-pump due<=now actions re-pump immediately (not full interval); close clears _loop safely."""
        interval_s = 0.5
        for i in range(5):
            conn = sqlite3.connect(":memory:", check_same_thread=False)
            migrate(conn)
            store = Store(conn)
            epoch = store.acquire_writer(f"w04-awc1-{i}")
            ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": f"ev-{i}", "writer_epoch": epoch}
            finished_at = {}
            notified_at = {}
            notify_evt = asyncio.Event()

            class FinishingAdapter:
                async def ensure_started(self, attempt_id, basis, binding):
                    ref = {"delegation_id": f"d-{i}", "instance_id": "i1"}
                    finished_at["t"] = time.monotonic()
                    return {
                        "status": "TERMINAL",
                        "native_ref": ref,
                        "events": [
                            {
                                "event_id": f"ev-fin-{i}",
                                "attempt_id": attempt_id,
                                "native_ref": ref,
                                "native_seq": 1,
                                "kind": "execution_finished",
                                "evidence_ref": "e1",
                                "receipt_id": f"r-{i}",
                                "result_ref": f"res-{i}",
                                "basis": basis,
                                "receipt": {"results": [{"status": "completed", "summary": "done"}]},
                            },
                            {
                                "event_id": f"ev-q-{i}",
                                "attempt_id": attempt_id,
                                "native_ref": ref,
                                "native_seq": 2,
                                "kind": "execution_quiet",
                                "evidence_ref": "e2",
                            },
                        ],
                    }

                async def observe(self, attempt_id):
                    return {"status": "TERMINAL", "events": []}

                async def recovery_snapshot(self, attempt_id):
                    return {"events": []}

            async def on_notify(payload):
                notified_at["t"] = time.monotonic()
                notify_evt.set()

            rt = Runtime(
                store,
                FinishingAdapter(),
                writer_epoch=epoch,
                resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}},
                verifiers={"ok": lambda t, e: True},
                notify=on_notify,
                interval=interval_s,
                action_timeout=2.0,
            )
            await rt.start()
            await asyncio.sleep(0.03)
            resp = rt.submit_plan(ctx, f"req-{i}", 1, [_node()], [])
            self.assertEqual(resp["outcome"], "ACCEPTED")
            self.assertEqual(resp["wake_owner_state"], "ACTIVE")
            self.assertIsNone(resp["waiting_reason"])
            await asyncio.wait_for(notify_evt.wait(), timeout=2.0)
            delay = notified_at["t"] - finished_at["t"]
            self.assertLess(delay, interval_s * 0.5, f"delayed by {delay:.4f}s on interval {interval_s}s")
            await rt.close()
            self.assertIsNone(rt._loop)
            # Late wake after close must not raise RuntimeError.
            rt.wake()
            conn.close()

    async def test_awc1_20x_concurrent_append_context_wake(self):
        """AWC-1: 20/20 concurrent append_context injections during pump wake immediately."""
        for i in range(20):
            conn = sqlite3.connect(":memory:", check_same_thread=False)
            migrate(conn)
            store = Store(conn)
            epoch = store.acquire_writer(f"w04-20x-{i}")
            ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": f"ev-{i}", "writer_epoch": epoch}
            deliver_seen = asyncio.Event()
            in_start = asyncio.Event()
            release_start = asyncio.Event()

            class StubAdapter:
                async def ensure_started(self, attempt_id, basis, binding):
                    in_start.set()
                    await release_start.wait()
                    return {"status": "BOUND", "native_ref": {"delegation_id": f"d-{i}", "instance_id": "i1"}}

                async def observe(self, attempt_id):
                    return {"status": "BOUND", "native_ref": {"delegation_id": f"d-{i}", "instance_id": "i1"}, "events": []}

                async def recovery_snapshot(self, attempt_id):
                    return {"events": []}

                async def deliver(self, delivery_id, native_ref, inp, basis):
                    deliver_seen.set()
                    return {"status": "QUEUED"}

            rt = Runtime(
                store,
                StubAdapter(),
                writer_epoch=epoch,
                resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}},
                interval=2.0,
                action_timeout=2.0,
            )
            await rt.start()
            res = rt.submit_plan(ctx, f"req-plan-{i}", 1, [_node()], [])
            tid = res["refs"]["n1"]
            await asyncio.wait_for(in_start.wait(), timeout=1.0)
            rt.append_context(ctx, f"req-ctx-{i}", tid, f"msg-{i}", "extra")
            release_start.set()
            await asyncio.wait_for(deliver_seen.wait(), timeout=0.5)
            await rt.close()
            conn.close()

    async def test_awc4_attempt_identity_preserved_across_recovery(self):
        """AWC-4: (attempt_id, original_attempt_id, generation, writer_epoch, quiet, native_ref) stay immutable."""
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        migrate(conn)
        store = Store(conn)
        epoch1 = store.acquire_writer("w04-e1")
        ctx1 = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": "ev-1", "writer_epoch": epoch1}
        ref = {"delegation_id": "d-1", "instance_id": "i1"}

        class StubAdapter:
            async def ensure_started(self, attempt_id, basis, binding):
                return {"status": "BOUND", "native_ref": ref}

            async def observe(self, attempt_id):
                return {"status": "BOUND", "native_ref": ref, "events": []}

            async def recovery_snapshot(self, attempt_id):
                return {"events": []}

        rt1 = Runtime(store, StubAdapter(), writer_epoch=epoch1, resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}})
        tid = rt1.submit_plan(ctx1, "req-1", 1, [_node()], [])["refs"]["n1"]
        await rt1.pump()
        a1 = store.get("attempts", store.get("tasks", tid)["current_attempt"])
        self.assertEqual(a1["original_attempt_id"], a1["attempt_id"])
        self.assertEqual(a1["generation"], 1)
        self.assertEqual(a1["writer_epoch"], epoch1)
        self.assertEqual(a1["native_ref"], ref)
        self.assertFalse(a1["quiet"])

        # Takeover by epoch2 preserves attempt1's immutable identity fields.
        epoch2 = store.acquire_writer("w04-e2")
        rt2 = Runtime(store, StubAdapter(), writer_epoch=epoch2, resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}})
        await rt2.pump()
        a1_after = store.get("attempts", a1["attempt_id"])
        self.assertEqual(a1_after["attempt_id"], a1["attempt_id"])
        self.assertEqual(a1_after["original_attempt_id"], a1["original_attempt_id"])
        self.assertEqual(a1_after["generation"], 1)
        self.assertEqual(a1_after["writer_epoch"], epoch1)
        self.assertEqual(a1_after["native_ref"], ref)
        self.assertEqual(a1_after["reconciled_epoch"], epoch2)
        conn.close()

    async def test_awc5_honest_persistent_wake_owner(self):
        """AWC-5: Runtime._command & GatewayService surface wake_owner_state (ACTIVE vs UNAVAILABLE_NO_OWNER)."""
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        migrate(conn)
        store = Store(conn)
        epoch = store.acquire_writer("w04-awc5")
        cfg = {
            "enabled": True,
            "execution_profiles": {"p": {"source_profile": "default"}},
            "environments": {"e": {"cwd": str(Path.cwd())}},
            "resource_capacities": {"cpu": 2},
        }
        policy = HostPolicy(SimpleNamespace(), cfg)
        rt = Runtime(store, None, writer_epoch=epoch, resolve_binding=policy.resolve_binding)
        ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": "ev-5", "writer_epoch": epoch}

        # Before start(): UNAVAILABLE_NO_OWNER + WAKE_OWNER_UNAVAILABLE (never silent ACCEPTED + waiting_reason=None).
        self.assertEqual(rt.wake_owner_state(), "UNAVAILABLE_NO_OWNER")
        stopped_resp = rt.submit_plan(ctx, "req-stopped", 1, [_node()], [])
        self.assertEqual(stopped_resp["outcome"], "ACCEPTED")
        self.assertEqual(stopped_resp["wake_owner_state"], "UNAVAILABLE_NO_OWNER")
        self.assertEqual(stopped_resp["waiting_reason"], "WAKE_OWNER_UNAVAILABLE")

        # Capabilities also reflect UNAVAILABLE_NO_OWNER before start.
        svc = GatewayService(rt, policy, asyncio.get_running_loop(), accepting=True)
        runner = SimpleNamespace(_mimi_orchestration=svc, _mimi_orchestration_reason=None)
        cap_before = capabilities(runner)
        self.assertEqual(cap_before["wake_owner_state"], "UNAVAILABLE_NO_OWNER")
        self.assertEqual(cap_before["waiting_reason"], "WAKE_OWNER_UNAVAILABLE")

        # After start(): ACTIVE + waiting_reason=None.
        await rt.start()
        self.assertEqual(rt.wake_owner_state(), "ACTIVE")
        cap_active = capabilities(runner)
        self.assertEqual(cap_active["wake_owner_state"], "ACTIVE")
        self.assertIsNone(cap_active["waiting_reason"])
        active_resp = rt.submit_plan(ctx, "req-active", 1, [_node("n2")], [])
        self.assertEqual(active_resp["outcome"], "ACCEPTED")
        self.assertEqual(active_resp["wake_owner_state"], "ACTIVE")
        self.assertIsNone(active_resp["waiting_reason"])

        await svc.close()
        self.assertEqual(rt.wake_owner_state(), "UNAVAILABLE_NO_OWNER")
        conn.close()

    async def test_awc7_oar_preflight_off_loop_and_bounded_action_timeout(self):
        """AWC-7: hung OAR preflight runs off-loop; independent session stays fast and action_timeout fires."""
        probe_hang_s = 1.2
        action_timeout_s = 0.35

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        migrate(conn)
        store = Store(conn)
        epoch = store.acquire_writer("w04-awc7-oar")

        def hung_sync_runner(argv, *, cwd=None, env=None, timeout=10.0, input=None):
            time.sleep(probe_hang_s)
            return SimpleNamespace(returncode=1, stdout="", stderr="timed out")

        oar = OarExecutorAdapter(
            connection=conn,
            store=store,
            runner=hung_sync_runner,
            which=lambda name: f"/usr/bin/{name}",
            cwd="/tmp",
            timeout=5.0,
        )
        rt = Runtime(
            store,
            oar,
            writer_epoch=epoch,
            resolve_binding=lambda t: {"backend_kind": "oar", "oar_runtime": "claude", "resource_capacities": {"oar-slots": 2}},
            interval=0.1,
            action_timeout=action_timeout_s,
        )
        ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": "ev-oar", "writer_epoch": epoch}
        rt.submit_plan(ctx, "req-oar", 1, [_node("n1", {"oar-slots": 1})], [])

        async def independent_session():
            t0 = time.monotonic()
            await asyncio.sleep(0.01)
            return time.monotonic() - t0

        t_start = time.monotonic()
        pump_task = asyncio.create_task(rt.pump())
        session_b_latency = await asyncio.create_task(independent_session())
        await pump_task
        total_pump_s = time.monotonic() - t_start
        conn.close()

        self.assertLess(session_b_latency, 0.2, f"event loop frozen: {session_b_latency:.4f}s")
        self.assertLess(total_pump_s, probe_hang_s * 0.8, f"action_timeout defeated: {total_pump_s:.4f}s")

    async def test_awc7_advance_probes_outside_session_db_lock(self):
        """AWC-7: Runtime._advance runs resolve_binding + ProcessBridge.preflight outside store.atomic()/host_db._lock."""
        probe_hang_s = 1.0
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        migrate(conn)
        shared_lock = threading.Lock()
        store = Store(conn, lock=shared_lock)
        epoch = store.acquire_writer("w04-awc7-lock")
        probe_entered = threading.Event()

        class SlowProbeProfile:
            name = "slow-tool"
            kind = "tool_exec"
            cwd = "/tmp"
            mcp_tool_scopes = ()

            def descriptor(self):
                return {"backend_kind": "process", "executor_ref": "slow-tool", "executor_revision": "r1", "execution_kind": "tool_exec"}

            def available(self):
                probe_entered.set()
                time.sleep(probe_hang_s)
                return False

            def build_argv(self, binding):
                return ("/bin/true",)

            def input_bytes(self, binding):
                return b"ok"

        pb = ProcessBridge(asyncio.get_running_loop(), {"slow-tool": SlowProbeProfile()}, authorize=lambda b, n: True)
        adapter = SimpleNamespace(process=pb, preflight=pb.preflight, preflight_async=pb.preflight_async)
        rt = Runtime(
            store,
            adapter,
            writer_epoch=epoch,
            resolve_binding=lambda t: {
                "backend_kind": "process",
                "executor_ref": "slow-tool",
                "executor_revision": "r1",
                "execution_kind": "tool_exec",
                "resource_capacities": {"process-slots": 1},
            },
            interval=0.1,
            action_timeout=0.35,
        )
        ctx = {"principal_ref": "p1", "scope_ref": "s1", "origin_event_id": "ev-lock", "writer_epoch": epoch}
        tid = rt.submit_plan(ctx, "req-lock", 1, [_node("n1", {"process-slots": 1})], [])["refs"]["n1"]

        session_b = {}

        def session_b_db_read():
            assert probe_entered.wait(timeout=2.0)
            t0 = time.monotonic()
            with shared_lock:
                conn.execute("SELECT 1").fetchone()
            session_b["latency_s"] = time.monotonic() - t0

        t_b = threading.Thread(target=session_b_db_read, daemon=True)
        t_b.start()
        t_pump0 = time.monotonic()
        await rt.pump()
        pump_s = time.monotonic() - t_pump0
        t_b.join(timeout=3.0)

        task = store.get("tasks", tid)
        self.assertLess(session_b.get("latency_s", 99.0), 0.1, f"DB lock held during preflight: {session_b}")
        self.assertLess(pump_s, probe_hang_s * 0.85, f"preflight timeout not bounded: {pump_s:.4f}s")
        self.assertEqual(task["waiting_reason"], "WAIT_CAPABILITY")
        self.assertEqual((task.get("repair_needed") or {}).get("phase"), "init_probe_timeout")
        conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
