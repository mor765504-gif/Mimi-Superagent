"""SQLite/race tests use labelled fake ports; native seam test extracts real source."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

NATIVE = load("native_executor")
BRIDGE = load("native_bridge")
BASIS = {"task_revision": 1, "dependency_results": {}, "required_input_ids": []}


class FakeBridge:
    instance_id = "fixture-host"
    def __init__(self):
        self.starts = []
    def attach(self, executor):
        self.executor = executor
    def preflight(self, binding):
        return None
    def start(self, *args):
        self.starts.append(args)
    def stop(self, attempt_id):
        return True
    async def reconcile(self, attempt_id, row):
        pass
    def snapshot(self, attempt_id):
        return {"fixture": True}


class NativeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = sqlite3.connect(str(Path(self.tmp.name) / "host.db"))
        self.addCleanup(self.db.close)
        for sql in NATIVE.migration_sql():
            self.db.execute(sql)
        self.db.commit()
        self.events = []
        self.bridge = FakeBridge()
        self.adapter = NATIVE.NativeExecutor(self.db, self.bridge, self.events.append)

    async def start(self):
        return await self.adapter.ensure_started("a", BASIS, {"profile": "authorized"})

    async def test_concurrent_start_response_lost_and_binding_conflict(self):
        replies = await asyncio.gather(*(self.start() for _ in range(20)))
        self.assertEqual(len(self.bridge.starts), 1)
        self.assertTrue(all(r == replies[0] for r in replies))
        conflict = await self.adapter.ensure_started("a", dict(BASIS, task_revision=2), {"profile": "authorized"})
        self.assertEqual(conflict["status"], "CONFLICT")
        self.assertEqual(len(self.bridge.starts), 1)

    async def test_terminal_replay_preserves_original_receipt(self):
        await self.start()
        self.adapter.event("a", "execution_finished", {"receipt_id": "r", "result_ref": "r", "receipt": {"text": "original"}, "basis": BASIS})
        self.adapter.event("a", "execution_finished", {"receipt": {"text": "replacement"}})
        self.assertEqual((await self.start())["status"], "TERMINAL")
        self.assertEqual(self.events[0]["receipt"]["text"], "original")
        self.assertEqual(len(self.bridge.starts), 1)

    async def test_projection_failure_reopen_and_replay(self):
        await self.start()
        def unavailable(event):
            raise RuntimeError("projection unavailable")
        self.adapter.record_native_event = unavailable
        self.adapter.event("a", "execution_started", {"basis": BASIS})
        self.assertEqual(self.db.execute("SELECT applied FROM mimi_native_events").fetchone()[0], 0)
        self.adapter = NATIVE.NativeExecutor(self.db, self.bridge, self.events.append)
        await self.adapter.replay_events()
        self.assertEqual(len(self.events), 1)
        await self.adapter.replay_events()
        self.assertEqual(len(self.events), 1)

    async def test_host_nonreentrant_lock_and_retry_unprojected_fact(self):
        import threading
        lock = threading.Lock()
        calls = []
        def project(event):
            assert lock.acquire(blocking=False), "projection called while native lock held"
            lock.release()
            if not calls:
                calls.append("failed")
                raise RuntimeError("temporary projection gap")
            calls.append(event)
        self.adapter = NATIVE.NativeExecutor(self.db, self.bridge, project, lock=lock)
        await self.start()
        first = self.adapter.event("a", "execution_started", {"basis": BASIS})
        assert len(self.adapter.read_events("a")) == 1
        assert self.adapter.read_native_result(first["native_ref"]["delegation_id"]) is None
        second = self.adapter.event("a", "execution_started", {"basis": BASIS})
        assert second == first and len(calls) == 2
        self.adapter.event("a", "execution_started", {"basis": BASIS})
        assert len(calls) == 2
        assert self.db.execute("SELECT applied FROM mimi_native_events").fetchone()[0] == 1

    async def test_host_restart_does_not_start_unknown_binding(self):
        await self.start()
        self.bridge.instance_id = "new-host"
        self.assertEqual((await self.start())["status"], "RECONCILING")
        self.assertEqual((await self.adapter.observe("a"))["status"], "UNKNOWN")
        self.assertEqual(len(self.bridge.starts), 1)

    async def test_stop_race_started_does_not_clear_stop(self):
        started = await self.start()
        await self.adapter.request_stop("a", started["native_ref"], "stop-1")
        self.adapter.event("a", "execution_started", {"basis": BASIS})
        self.assertEqual((await self.adapter.observe("a"))["status"], "STOPPING")
        self.assertEqual(self.adapter._row("a")["stop_id"], "stop-1")
        wrong = await self.adapter.request_stop("a", {"delegation_id": "other"}, "stop-2")
        self.assertEqual(wrong["error"], "NATIVE_BINDING_MISMATCH")

    async def test_no_commit_or_launch_inside_caller_transaction(self):
        self.db.execute("BEGIN")
        with self.assertRaisesRegex(RuntimeError, "inside caller transaction"):
            await self.start()
        self.assertTrue(self.db.in_transaction)
        self.db.rollback()
        self.assertEqual(self.bridge.starts, [])

    async def test_rejected_capacity_can_retry_only_proven_unstarted(self):
        await self.start()
        self.adapter.waiting("a", "WAIT_RESOURCE")
        self.assertEqual((await self.adapter.observe("a"))["status"], "NOT_STARTED")
        await self.start()
        self.assertEqual(len(self.bridge.starts), 2)
        self.assertEqual(self.bridge.starts[0][3], self.bridge.starts[1][3])

    async def test_deliver_delegates_to_c(self):
        class FakeInput:
            async def deliver(self, *args):
                return {"status": "QUEUED", "args": args}
        self.adapter.input_adapter = FakeInput()
        reply = await self.adapter.deliver("d", {"session_id": "s"}, {"message_id": "m"}, BASIS)
        self.assertEqual(reply["status"], "QUEUED")
        self.assertEqual(reply["args"][0], "d")

    async def test_threaded_native_receipts_and_background_quiet(self):
        await self.start()
        bridge = BRIDGE.HermesNativeBridge(asyncio.get_running_loop(), lambda b: {})
        bridge.attach(self.adapter)
        self.adapter.bridge = bridge
        ref = self.adapter._row("a")["native_ref"]
        ticket = BRIDGE._Ticket(bridge, "a", BASIS, ref, {})
        child = types.SimpleNamespace(session_id="s", _subagent_id="child", _mimi_native_cleaned=True, _mimi_native_closed=True)
        ticket.track_child(child)
        bridge.tickets["a"] = ticket
        running = [object()]
        registry = types.SimpleNamespace(running_owned_by=lambda owner: running, get=lambda sid: None)
        module = types.ModuleType("tools.process_registry")
        module.process_registry = registry
        with patch.dict(sys.modules, {"tools.process_registry": module}):
            receipt = {"results": [{"status": "completed", "summary": "fake model result"}]}
            await asyncio.to_thread(ticket.run, object(), lambda *a, **kw: receipt)
            self.assertEqual([e["kind"] for e in self.events], ["execution_started", "execution_finished"])
            running.clear()
            await bridge.reconcile("a", self.adapter._row("a"))
            self.assertEqual(self.events[-1]["kind"], "execution_quiet")
            self.assertEqual(self.events[1]["receipt"], receipt)

    async def test_deferred_native_worker_blocks_quiet(self):
        from concurrent.futures import Future
        bridge = BRIDGE.HermesNativeBridge(asyncio.get_running_loop(), lambda b: {})
        ticket = BRIDGE._Ticket(bridge, "a", BASIS, {}, {})
        pending = Future()
        child = types.SimpleNamespace(session_id="s", _subagent_id="child", _mimi_native_cleaned=True, _mimi_native_closed=True,
                                      _mimi_native_pending_future=pending)
        ticket.track_child(child)
        module = types.ModuleType("tools.process_registry")
        module.process_registry = types.SimpleNamespace(running_owned_by=lambda owner: [])
        with patch.dict(sys.modules, {"tools.process_registry": module}):
            self.assertIsNone(ticket.quiet_evidence())
            pending.set_result(None)
            self.assertIsNotNone(ticket.quiet_evidence())


if __name__ == "__main__":
    unittest.main()

class RealNativeSeamTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_patched_dispatch_and_async_admission_with_fake_model(self):
        """Actual pinned Hermes functions; fake provider/child and native DB port.

        Exercises native capacity rejection and asynchronous runner handoff, not
        an invented fake dispatch interface. B persistence uses real SQLite.
        """
        import ast
        import contextlib
        import contextvars
        import os
        import threading
        import time
        from concurrent.futures import ThreadPoolExecutor
        from typing import Any, Callable, Dict, List, Optional
        source = os.environ.get("HERMES_SOURCE")
        if not source:
            self.skipTest("HERMES_SOURCE required for real-source lifecycle test")
        spec = importlib.util.spec_from_file_location("patch_native", ROOT.parents[1] / "patch_hermes_orchestration_native.py")
        patcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(patcher)
        with tempfile.TemporaryDirectory() as temp:
            for relative in patcher.CHANGES:
                target = Path(temp) / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text((Path(source) / relative).read_text())
            patcher.patch(temp)
            dispatch_source = (Path(temp) / "tools/delegate_tool_dispatch.py").read_text()
        def extract(text, names, namespace):
            nodes = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name in names]
            exec(compile(ast.Module(body=nodes, type_ignores=[]), "actual-hermes-source", "exec"), namespace)
        pool = ThreadPoolExecutor(max_workers=2)
        db = sqlite3.connect(":memory:")
        for sql in NATIVE.migration_sql():
            db.execute(sql)
        db.commit()
        events, persisted = [], []
        entered, release = threading.Event(), threading.Event()
        native_ns = dict(Any=Any, Callable=Callable, Dict=Dict, List=List, Optional=Optional,
                         time=time, contextvars=contextvars, _records_lock=threading.Lock(),
                         _records={}, _ACTIVE_STATES={"running"}, _LIVE_STATES={"running"},
                         _capture_routing_origin=lambda: {}, _persist_dispatch=persisted.append,
                         _get_executor=lambda n: pool, _batch_status=lambda r: "completed",
                         _batch_crash=lambda e,d: {"error":e}, _single_crash=lambda e,d: {"error":e},
                         propagate_context_to_thread=lambda fn: fn,
                         _ensure_stale_monitor=lambda: None, _finalize=lambda *args: None)
        extract((Path(source) / "tools/async_delegation.py").read_text(), {"_dispatch_admitted"}, native_ns)
        retirement = types.SimpleNamespace(acquire=lambda: None, release=lambda: None)
        retirement_module = types.ModuleType("hermes_cli.backend_retirement")
        retirement_module.retirement = retirement
        async_module = types.ModuleType("tools.async_delegation")
        def native_dispatch(**kw):
            kw.update(goal="", capacity_error="full")
            return native_ns["_dispatch_admitted"](**kw)
        async_module.dispatch_async_delegation_batch = native_dispatch
        child_module = types.ModuleType("tools.delegate_tool_child_run")
        child_module._detach_child = lambda *a: None
        child_module._close_child = lambda *a: None
        child_module._signal_child_stop = lambda *a: None
        process_module = types.ModuleType("tools.process_registry")
        process_module.process_registry = types.SimpleNamespace(running_owned_by=lambda owner: [])
        dispatch_module = types.ModuleType("tools.delegate_tool_dispatch")
        dispatch_ns = dispatch_module.__dict__
        dispatch_ns.update(_Batch=object, Optional=Optional, _signal_child_stop=lambda *a: None,
                           _batch_progress_token=lambda c: ((), False))
        def fake_model(unit, **kw):
            entered.set()
            release.wait(2)
            unit.children[0][2]._mimi_native_cleaned = True
            unit.children[0][2]._mimi_native_closed = True
            return {"results": [{"status": "completed", "summary": "fake provider"}]}
        dispatch_ns["_execute_and_aggregate"] = fake_model
        extract(dispatch_source, {"_dispatch_unit"}, dispatch_ns)
        modules = {"tools.async_delegation": async_module, "tools.delegate_tool_child_run": child_module,
                   "tools.process_registry": process_module, "tools.delegate_tool_dispatch": dispatch_module,
                   "hermes_cli.backend_retirement": retirement_module}
        bridge = BRIDGE.HermesNativeBridge(asyncio.get_running_loop(), lambda b: {})
        adapter = NATIVE.NativeExecutor(db, FakeBridge(), events.append)
        await adapter.ensure_started("a", BASIS, {})
        bridge.attach(adapter)
        ticket = BRIDGE._Ticket(bridge, "a", BASIS, adapter._row("a")["native_ref"], {
            "session_key":"s", "origin_ui_session_id":"s", "origin_session_id":"s", "max_async_children":1})
        child = types.SimpleNamespace(session_id="native-session", _subagent_id="native-child")
        batch = types.SimpleNamespace(children=[(0,{"goal":"goal"},child)], task_list=[{"goal":"goal"}],
                                     context=None, top_role="leaf", creds={"model":"fixture-model"},
                                     live_writers=[], parent_agent=types.SimpleNamespace(session_id="parent"))
        try:
            with patch.dict(sys.modules, modules):
                answer = json.loads(await asyncio.to_thread(ticket.dispatch, batch))
                self.assertEqual(answer["status"], "dispatched")
                await asyncio.to_thread(entered.wait, 1)
                self.assertTrue(entered.is_set())
                self.assertFalse(ticket.finished)
                self.assertEqual(events[0]["kind"], "execution_started")
                rejected = native_dispatch(delegation_id="different", goals=["g"], context=None,
                    toolsets=None, role="leaf", model="fixture", session_key="s", parent_session_id="p",
                    origin_ui_session_id="s", origin_session_id="s", max_async_children=1,
                    runner=lambda: self.fail("capacity rejection must not run model"), interrupt_fn=None, progress_fn=None)
                self.assertEqual(rejected["status"], "rejected")
                release.set()
                for _ in range(100):
                    if ticket.quiet:
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(ticket.quiet)
                self.assertEqual([e["kind"] for e in events], ["execution_started", "execution_finished", "execution_quiet"])
                self.assertEqual(len(persisted), 1)
        finally:
            release.set()
            await asyncio.to_thread(pool.shutdown)
            db.close()
