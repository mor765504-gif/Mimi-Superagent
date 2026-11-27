"""V17R W05 Recall, Partial Fan-In, Late Real Result, Effect-Safe Retry & Goal Truth Tests."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import sys
import tempfile
import threading
import unittest
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[5]
for _p in (
    _REPO_ROOT,
    _REPO_ROOT / "deploy" / "hermes" / "plugins",
    _REPO_ROOT / "deploy" / "hermes",
    _REPO_ROOT / "deploy" / "mimi_cli",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mimi_orchestration import gateway as mo_gateway
from mimi_orchestration import native_executor as mo_native_executor
from mimi_orchestration import schema as mo_schema
from mimi_orchestration.native_bridge import HermesNativeBridge
from mimi_orchestration.native_executor import NativeExecutor
from mimi_orchestration.oar_adapter import OarExecutorAdapter, OarProfile
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.store import Store


def _make_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    mo_schema.migrate(conn)
    for sql in mo_native_executor.migration_sql():
        conn.execute(sql)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS async_delegations ("
        "delegation_id TEXT PRIMARY KEY, state TEXT NOT NULL, result_json TEXT)"
    )
    conn.commit()
    return conn


def _node(
    key: str,
    *,
    expected: str = "OK",
    rule_kind: str = "native_check",
    verifier_name: str = "token_ok",
    resource_claims: dict[str, int] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "node_key": key,
        "goal": f"goal-{key}",
        "context_refs": [],
        "result_rule": {"kind": rule_kind, "name": verifier_name, "expected": expected},
        "execution_profile_ref": "authorized",
        "environment_ref": "env",
        "resource_claims": resource_claims if resource_claims is not None else {"cpu": 1},
    }
    out.update(extra)
    return out


def _ctx(epoch: int) -> dict[str, Any]:
    return {"principal_ref": "u1", "scope_ref": "s1", "origin_event_id": "origin:1", "writer_epoch": epoch}


def _token_verifier(task: dict[str, Any], event: dict[str, Any]) -> bool:
    expected = task["result_rule"].get("expected")
    rows = (event.get("receipt") or {}).get("results") or []
    return len(rows) == 1 and rows[0].get("status") == "completed" and expected in str(rows[0].get("summary", ""))


class _FakeAdapter:
    def __init__(self, rt_holder: list[Runtime]):
        self.rt_holder = rt_holder
        self.started: list[str] = []
        self.seq: dict[str, int] = {}

    def _next(self, aid: str) -> int:
        self.seq[aid] = self.seq.get(aid, 0) + 1
        return self.seq[aid]

    async def ensure_started(self, attempt_id: str, basis: dict[str, Any], execution_binding: dict[str, Any]) -> dict[str, Any]:
        if attempt_id not in self.started:
            self.started.append(attempt_id)
        ref = {"delegation_id": f"del-{attempt_id}"}
        self.rt_holder[0].record_native_event({
            "event_id": f"ev:{attempt_id}:start:{self._next(attempt_id)}",
            "attempt_id": attempt_id,
            "native_seq": self._next(attempt_id),
            "native_ref": ref,
            "kind": "execution_started",
            "evidence_ref": "native:start",
            "basis": basis,
        })
        return {"status": "BOUND", "native_ref": ref}

    async def observe(self, attempt_id: str) -> dict[str, Any]:
        return {"status": "RUNNING", "evidence_ref": "obs"}

    async def recovery_snapshot(self, attempt_id: str) -> dict[str, Any]:
        return {"events": []}

    async def deliver(self, delivery_id: str, native_ref: dict[str, Any], inp: dict[str, Any], basis: dict[str, Any]) -> dict[str, Any]:
        return {"status": "QUEUED"}

    async def request_stop(self, attempt_id: str, native_ref: dict[str, Any], stop_id: str) -> dict[str, Any]:
        return {"status": "STOP_REQUESTED"}

    def emit_finish(
        self,
        attempt_id: str,
        *,
        summary: str,
        basis: dict[str, Any],
        quiet: bool = True,
        receipt_id: str | None = None,
        result_capsule: dict[str, Any] | None = None,
    ) -> None:
        rt = self.rt_holder[0]
        att = rt.store.get("attempts", attempt_id)
        ref = att["native_ref"]
        rid = receipt_id or f"rcpt:{attempt_id}:{self._next(attempt_id)}"
        ev: dict[str, Any] = {
            "event_id": f"ev:{attempt_id}:fin:{self._next(attempt_id)}",
            "attempt_id": attempt_id,
            "native_seq": self._next(attempt_id),
            "native_ref": ref,
            "kind": "execution_finished",
            "evidence_ref": f"native:{rid}",
            "receipt_id": rid,
            "result_ref": f"res:{rid}",
            "basis": basis,
            "receipt": {"results": [{"status": "completed", "summary": summary}]},
        }
        if result_capsule is not None:
            ev["result_capsule"] = result_capsule
        rt.record_native_event(ev)
        if quiet:
            rt.record_native_event({
                "event_id": f"ev:{attempt_id}:quiet:{self._next(attempt_id)}",
                "attempt_id": attempt_id,
                "native_seq": self._next(attempt_id),
                "native_ref": ref,
                "kind": "execution_quiet",
                "evidence_ref": f"native:quiet:{attempt_id}",
            })

    def emit_error(self, attempt_id: str, error: str = "boom", quiet: bool = True) -> None:
        rt = self.rt_holder[0]
        att = rt.store.get("attempts", attempt_id)
        ref = att["native_ref"]
        rt.record_native_event({
            "event_id": f"ev:{attempt_id}:err:{self._next(attempt_id)}",
            "attempt_id": attempt_id,
            "native_seq": self._next(attempt_id),
            "native_ref": ref,
            "kind": "execution_error",
            "evidence_ref": f"native:err:{attempt_id}",
            "error": error,
        })
        if quiet:
            rt.record_native_event({
                "event_id": f"ev:{attempt_id}:quiet:{self._next(attempt_id)}",
                "attempt_id": attempt_id,
                "native_seq": self._next(attempt_id),
                "native_ref": ref,
                "kind": "execution_quiet",
                "evidence_ref": f"native:quiet:{attempt_id}",
            })


@dataclass
class _FakeCmdResult:
    returncode: int
    stdout: str
    stderr: str = ""


def _oar_runner(stdout_json: str):
    def run(argv, **kwargs):
        cmd = [str(x) for x in argv]
        if any(x.endswith("node") for x in cmd[:1]) and "-v" in cmd:
            return _FakeCmdResult(0, "v24.1.0")
        if "version" in cmd or "--version" in cmd or "-v" in cmd:
            return _FakeCmdResult(0, "0.130.1")
        if "orient" in cmd or "doctor" in cmd or "status" in cmd or "auth" in cmd:
            return _FakeCmdResult(0, json.dumps({"status": "ready", "authenticated": True, "auth_state": "authenticated"}))
        return _FakeCmdResult(0, stdout_json)
    return run


class V17RW05RecallTests(unittest.IsolatedAsyncioTestCase):
    async def test_w05_1_start_gateway_wires_notify_and_capsule_reader(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "gw.db"
            (Path(td) / "config.yaml").write_text("mimi_orchestration:\n  enabled: true\n  accepting: true\n", encoding="utf-8")
            conn = _make_db(db_path)

            class FakeHostDB:
                def __init__(self, c):
                    self._conn = c
                    self._lock = threading.RLock()

            class FakeRunner:
                def __init__(self, hdb):
                    self._session_db = hdb

            old_home = os.environ.get("HERMES_HOME")
            os.environ["HERMES_HOME"] = td
            try:
                runner = FakeRunner(FakeHostDB(conn))
                await mo_gateway.start_gateway(runner)
                svc = runner._mimi_orchestration
                rt = svc.runtime
                self.assertIsNotNone(rt.notify)
                self.assertIsNotNone(rt.capsule_reader)
                self.assertIn("result_capsule", mo_gateway.EDGE["properties"]["result_gate"]["enum"])
                self.assertIn("artifact_contract", svc.policy.verifiers)

                rt.verifiers["token_ok"] = _token_verifier
                rt.resolve_binding = lambda t: {"kind": "hermes_native", "resource_capacities": {"cpu": 1}}
                rt.submit_plan(_ctx(rt.writer_epoch), "req-gw-1", 1, [_node("t1", expected="FINAL_GW_OK")], [])
                with rt.store.atomic(rt.writer_epoch):
                    rt._advance()
                    att = rt.store.all("attempts")[0]
                    att["native_ref"] = {"delegation_id": "del-gw-1"}
                    rt.store.put("attempts", att["attempt_id"], att)
                rt.record_native_event({
                    "event_id": "ev-gw-fin",
                    "attempt_id": att["attempt_id"],
                    "native_seq": 1,
                    "native_ref": att["native_ref"],
                    "kind": "execution_finished",
                    "evidence_ref": "native:gw1",
                    "receipt_id": "rcpt-gw1",
                    "result_ref": "res-gw1",
                    "basis": att["basis"],
                    "receipt": {"results": [{"status": "completed", "summary": "FINAL_GW_OK"}]},
                })
                rt.record_native_event({
                    "event_id": "ev-gw-quiet",
                    "attempt_id": att["attempt_id"],
                    "native_seq": 2,
                    "native_ref": att["native_ref"],
                    "kind": "execution_quiet",
                    "evidence_ref": "native:gw1q",
                })
                with rt.store.atomic(rt.writer_epoch):
                    for act in rt.store.all("actions"):
                        if act["kind"] == "start":
                            act["state"] = "DONE"
                            rt.store.put("actions", act["action_id"], act)
                await rt.pump()
                notify_acts = [a for a in rt.store.all("actions") if a["kind"] == "notify"]
                self.assertEqual(len(notify_acts), 1)
                self.assertEqual(notify_acts[0]["state"], "DONE")
                self.assertEqual(notify_acts[0]["last_status"], "DONE")
                self.assertTrue(notify_acts[0].get("delivered"))
                self.assertEqual(len(svc.policy.delivered_notifications), 1)
                await mo_gateway.stop_gateway(runner)
            finally:
                if old_home is None:
                    os.environ.pop("HERMES_HOME", None)
                else:
                    os.environ["HERMES_HOME"] = old_home
            conn.close()

    async def test_w05_1_notify_return_rejects_ack_only_and_empty(self):
        with tempfile.TemporaryDirectory() as td:
            conn = _make_db(Path(td) / "notify.db")
            lock = threading.RLock()
            store = Store(conn, lock=lock)
            epoch = store.acquire_writer("w05-notify")
            holder: list[Runtime] = []
            adapter = _FakeAdapter(holder)
            returns = [
                {"status": "ack_only", "text": "收到", "delivered": False},
                {"status": "DONE", "text": "   "},
                {"status": "DONE", "text": "收到"},
                {"status": "DONE", "delivered": True, "text": "Final verified answer"},
            ]

            async def flaky_notify(payload: dict[str, Any]) -> dict[str, Any]:
                return returns.pop(0)

            rt = Runtime(
                store,
                adapter,
                writer_epoch=epoch,
                resolve_binding=lambda t: {"resource_capacities": {"cpu": 2}},
                verifiers={"token_ok": _token_verifier},
                notify=flaky_notify,
                interval=0.005,
            )
            holder.append(rt)
            rt.submit_plan(_ctx(epoch), "req-n", 1, [_node("t1", expected="FINAL")], [])
            await rt.pump()
            att = store.all("attempts")[0]
            adapter.emit_finish(att["attempt_id"], summary="FINAL", basis=att["basis"], quiet=True)

            # First 3 notify attempts (ack_only, empty, "收到") must stay PENDING/WAIT_NOTIFICATION
            for _ in range(3):
                await rt.pump()
                act = [a for a in store.all("actions") if a["kind"] == "notify"][0]
                self.assertEqual(act["state"], "PENDING")
                self.assertEqual(act["last_status"], "WAIT_NOTIFICATION")
                await asyncio.sleep(0.01)

            # 4th attempt delivers real final answer -> DONE
            await rt.pump()
            act = [a for a in store.all("actions") if a["kind"] == "notify"][0]
            self.assertEqual(act["state"], "DONE")
            self.assertTrue(act["delivered"])
            conn.close()

    async def test_w05_1_20x_cold_recovery_quiet_and_oar_durable_pending_outputs(self):
        loop = asyncio.get_running_loop()
        for idx in range(20):
            with tempfile.TemporaryDirectory() as td:
                # 1) HermesNativeBridge cold recovery from completed async_delegations emits execution_quiet
                db_path = Path(td) / f"cold_{idx}.db"
                conn1 = _make_db(db_path)
                lock1 = threading.RLock()
                store1 = Store(conn1, lock=lock1)
                epoch1 = store1.acquire_writer(f"p1-{idx}")
                bridge1 = HermesNativeBridge(loop, lambda b: {"parent": None})
                rt1 = Runtime(
                    store1,
                    None,
                    writer_epoch=epoch1,
                    resolve_binding=lambda t: {"kind": "hermes_native", "resource_capacities": {"cpu": 1}},
                    verifiers={"token_ok": _token_verifier},
                    interval=0.02,
                )
                exec1 = NativeExecutor(conn1, bridge1, rt1.record_native_event, lock=lock1)
                rt1.adapter = exec1
                refs = rt1.submit_plan(
                    _ctx(epoch1),
                    f"req-cold-{idx}",
                    1,
                    [
                        _node("t1", expected=f"TOKEN_R09_{idx}", resource_claims={"cpu": 1}),
                        _node("t2", expected="SIBLING", resource_claims={"cpu": 1}),
                    ],
                    [],
                )["refs"]
                with store1.atomic(epoch1):
                    rt1._advance()
                a1 = [a for a in store1.all("attempts") if a["task_id"] == refs["t1"]][0]
                aid1 = a1["attempt_id"]
                did = f"deleg-{aid1}"
                native_ref = {"delegation_id": did}
                with lock1:
                    conn1.execute(
                        "INSERT INTO mimi_native_bindings(attempt_id, native_ref, phase, content) VALUES(?,?,?,?)",
                        (aid1, json.dumps(native_ref), "RUNNING", json.dumps({"basis": a1["basis"], "execution_binding": {"kind": "hermes_native"}})),
                    )
                    conn1.execute(
                        "INSERT INTO async_delegations(delegation_id, state, result_json) VALUES(?,?,?)",
                        (did, "completed", json.dumps({"results": [{"status": "completed", "summary": f"TOKEN_R09_{idx}"}]})),
                    )
                    conn1.commit()
                with store1.atomic(epoch1):
                    a1["native_ref"] = native_ref
                    a1["phase"] = "RUNNING"
                    a1["observed"] = True
                    store1.put("attempts", aid1, a1)
                    for act in store1.all("actions"):
                        act["state"] = "DONE"
                        store1.put("actions", act["action_id"], act)
                conn1.close()

                conn2 = _make_db(db_path)
                lock2 = threading.RLock()
                store2 = Store(conn2, lock=lock2)
                epoch2 = store2.acquire_writer(f"p2-{idx}")
                bridge2 = HermesNativeBridge(loop, lambda b: {"parent": None})
                notified: list[dict[str, Any]] = []

                async def ok_notify(payload: dict[str, Any]) -> dict[str, Any]:
                    notified.append(payload)
                    return {"delivered": True}

                rt2 = Runtime(
                    store2,
                    None,
                    writer_epoch=epoch2,
                    resolve_binding=lambda t: {"kind": "hermes_native", "resource_capacities": {"cpu": 1}},
                    verifiers={"token_ok": _token_verifier},
                    notify=ok_notify,
                    interval=0.02,
                )
                exec2 = NativeExecutor(conn2, bridge2, rt2.record_native_event, lock=lock2)
                rt2.adapter = exec2
                await exec2.replay_events()
                for _ in range(4):
                    await rt2.pump()
                t1_after = store2.get("tasks", refs["t1"])
                a1_after = store2.get("attempts", aid1)
                t2_after = store2.get("tasks", refs["t2"])
                self.assertEqual(t1_after["disposition"], "SATISFIED")
                self.assertTrue(a1_after["quiet"])
                self.assertTrue(t1_after.get("goal_satisfied"))
                self.assertNotEqual(t2_after["waiting_reason"], "WAIT_RESOURCE")
                self.assertEqual(len(notified), 1)
                conn2.close()

                # 2) OarExecutorAdapter durable SQLite pending output survives kill before observe()
                oar_db = Path(td) / f"oar_{idx}.db"
                wd = Path(td) / f"wd_{idx}"
                wd.mkdir()
                profile = OarProfile(name="oar-sync", runtime="claude", cwd=str(wd), oar_bin=None, enforce_pin=False, check_npx=False)
                completed_json = json.dumps({"status": "completed", "summary": f"OAR_SURVIVED_{idx}", "quiet": True})
                basis = {"task_revision": 1, "dependency_results": {}, "required_input_ids": []}
                binding = {**profile.descriptor(), "goal": "work", "prompt": "work", "principal_ref": "p1", "scope_ref": "s1", "task_id": f"t-oar-{idx}"}

                oc1 = _make_db(oar_db)
                ol1 = threading.RLock()
                oar1 = OarExecutorAdapter(
                    connection=oc1,
                    store=Store(oc1, lock=ol1),
                    lock=ol1,
                    runner=_oar_runner(completed_json),
                    which=lambda n: f"/usr/bin/{n}",
                    profiles={"oar-sync": profile},
                    authorize=lambda *a, **kw: True,
                    enforce_pin=False,
                    check_npx=False,
                )
                start_res = await oar1.ensure_started(f"att-oar-{idx}", basis, binding)
                self.assertEqual(start_res["status"], "BOUND")
                self.assertNotIn(f"att-oar-{idx}", oar1._pending_outputs)
                oc1.close()

                oc2 = _make_db(oar_db)
                ol2 = threading.RLock()
                events2: list[dict[str, Any]] = []
                oar2 = OarExecutorAdapter(
                    connection=oc2,
                    store=Store(oc2, lock=ol2),
                    lock=ol2,
                    runner=_oar_runner(completed_json),
                    which=lambda n: f"/usr/bin/{n}",
                    profiles={"oar-sync": profile},
                    authorize=lambda *a, **kw: True,
                    record_native_event=lambda ev: events2.append(ev),
                    enforce_pin=False,
                    check_npx=False,
                )
                obs = await oar2.observe(f"att-oar-{idx}")
                self.assertEqual(obs["status"], "COMPLETED")
                self.assertEqual(obs["result_capsule"]["body"], f"OAR_SURVIVED_{idx}")
                self.assertTrue(obs["quiet"])
                self.assertIn("execution_finished", [e["kind"] for e in events2])
                self.assertIn("execution_quiet", [e["kind"] for e in events2])
                oc2.close()

    async def test_w05_2_20x_15way_partial_fan_in_out_of_order_and_queue_separation(self):
        rng = random.Random(20261127)
        for run_idx in range(20):
            with tempfile.TemporaryDirectory() as td:
                conn = _make_db(Path(td) / f"fanin_{run_idx}.db")
                lock = threading.RLock()
                store = Store(conn, lock=lock)
                epoch = store.acquire_writer(f"w05-r10-{run_idx}")
                holder: list[Runtime] = []
                adapter = _FakeAdapter(holder)
                rt = Runtime(
                    store,
                    adapter,
                    writer_epoch=epoch,
                    resolve_binding=lambda t: {"resource_capacities": {"cpu": 4}},
                    verifiers={"token_ok": _token_verifier},
                    interval=0.02,
                )
                holder.append(rt)

                nodes = [_node(f"sub_{i:02d}", expected=f"TOKEN_{i:02d}") for i in range(1, 16)]
                nodes.append(_node("parent_synth", expected="SYNTH_DONE"))
                edges = [{"upstream": f"sub_{i:02d}", "downstream": "parent_synth", "result_gate": "result_verified"} for i in range(1, 16)]
                refs = rt.submit_plan(_ctx(epoch), f"req-r10-{run_idx}", 1, nodes, edges)["refs"]
                id_to_key = {v: k for k, v in refs.items()}
                await rt.pump()

                all_keys = [f"sub_{i:02d}" for i in range(1, 16)]
                picked = rng.sample(all_keys, 3)
                fail_keys = set(picked[:2])
                keep_running_keys = {picked[2]}

                for _ in range(15):
                    running = [
                        a for a in store.all("attempts")
                        if a["phase"] == "RUNNING" and not a["quiet"]
                        and id_to_key[a["task_id"]] not in keep_running_keys
                        and id_to_key[a["task_id"]] != "parent_synth"
                    ]
                    if not running:
                        break
                    rng.shuffle(running)
                    for att in running:
                        key = id_to_key[att["task_id"]]
                        idx = int(key.split("_")[1])
                        if key in fail_keys:
                            adapter.emit_error(att["attempt_id"], error=f"err_{key}", quiet=True)
                            with store.atomic(epoch):
                                t = store.get("tasks", att["task_id"])
                                t["waiting_reason"] = "WAIT_PROVIDER"
                                t["repair_needed"] = {"kind": "provider_failed", "attempt_id": att["attempt_id"]}
                                store.put("tasks", att["task_id"], t)
                        else:
                            adapter.emit_finish(att["attempt_id"], summary=f"result TOKEN_{idx:02d}", basis=att["basis"], quiet=True)
                    await rt.pump()

                parent_task = store.get("tasks", refs["parent_synth"])
                basis = rt._basis(parent_task)
                self.assertIsNotNone(basis)
                self.assertTrue(basis.get("partial_fan_in"))
                self.assertEqual(len(basis["dependency_results"]), 12)
                self.assertEqual({d["task_id"] for d in basis["failed_dependencies"]}, {refs[k] for k in fail_keys})
                self.assertEqual({d["task_id"] for d in basis["pending_dependencies"]}, {refs[k] for k in keep_running_keys})

                parent_inputs = [i for i in store.all("inputs") if i["task_id"] == refs["parent_synth"] and i["kind"] == "dependency_result"]
                self.assertEqual(len(parent_inputs), 12)
                parent_summaries = " ".join(str(i["content_ref"].get("summary", "")) for i in parent_inputs)
                for key in all_keys:
                    idx = int(key.split("_")[1])
                    tok = f"TOKEN_{idx:02d}"
                    if key not in fail_keys and key not in keep_running_keys:
                        self.assertIn(tok, parent_summaries)

                console = rt.console_snapshot()
                failure_ids = {f["task_id"] for f in console["failures"]}
                queued_ids = {q["task_id"] for q in console["queues"]}
                self.assertEqual(failure_ids & queued_ids, set())
                conn.close()

    async def test_w05_3_late_real_result_duplicate_guard_effect_class_and_goal_truth(self):
        loop = asyncio.get_running_loop()
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            # 1) NativeExecutor.event placeholder vs late real completion
            db_ne = _make_db(wd / "ne.db")
            lock_ne = threading.RLock()
            projected: list[dict[str, Any]] = []
            bridge = HermesNativeBridge(loop, lambda b: {"parent": None})
            ne = NativeExecutor(db_ne, bridge, lambda ev: projected.append(ev), lock=lock_ne)
            db_ne.execute(
                "INSERT INTO mimi_native_bindings(attempt_id, native_ref, phase, content) VALUES(?,?,?,?)",
                ("att-late", json.dumps({"delegation_id": "del-late"}), "RUNNING", json.dumps({})),
            )
            db_ne.commit()
            ev1 = ne.event("att-late", "execution_finished", {
                "receipt_id": "del-late:placeholder",
                "result_ref": "del-late:placeholder",
                "receipt": {"results": [{"status": "timeout", "summary": "STALLED"}]},
            })
            ev2 = ne.event("att-late", "execution_finished", {
                "receipt_id": "del-late:real",
                "result_ref": "del-late:real",
                "receipt": {"results": [{"status": "completed", "summary": "REAL_LATE_TOKEN"}]},
            })
            ev2_dup = ne.event("att-late", "execution_finished", {
                "receipt_id": "del-late:real",
                "result_ref": "del-late:real",
                "receipt": {"results": [{"status": "completed", "summary": "REAL_LATE_TOKEN"}]},
            })
            self.assertNotEqual(ev1["event_id"], ev2["event_id"])
            self.assertEqual(ev2["result_ref"], "del-late:real")
            self.assertEqual(ev2_dup["event_id"], ev2["event_id"])
            self.assertEqual(len(projected), 2)
            db_ne.close()

            # 2) Runtime._project duplicate guard + quiet active_workers + effect_class stranded retry gate
            conn = _make_db(wd / "rt.db")
            lock = threading.RLock()
            store = Store(conn, lock=lock)
            epoch = store.acquire_writer("w05-r11-r22")
            holder: list[Runtime] = []
            adapter = _FakeAdapter(holder)
            rt = Runtime(
                store,
                adapter,
                writer_epoch=epoch,
                resolve_binding=lambda t: {"resource_capacities": {"cpu": 6}},
                verifiers={"token_ok": _token_verifier},
                recovery_cooldown=0.0,
                max_zero_progress_retries=2,
                interval=0.02,
            )
            holder.append(rt)
            refs = rt.submit_plan(
                _ctx(epoch),
                "req-r11",
                1,
                [
                    _node("ok_task", expected="REAL_OK"),
                    _node("effect_default", expected="EFF"),
                    _node("effect_explicit", expected="EFF2", effect_class="external_write"),
                    _node("safe_read", expected="READ_OK", effect_class="read_only"),
                    _node("bg_task", expected="MSG_DONE"),
                ],
                [],
            )["refs"]
            await rt.pump()

            att_ok = [a for a in store.all("attempts") if a["task_id"] == refs["ok_task"]][0]
            adapter.emit_finish(att_ok["attempt_id"], summary="REAL_OK", basis=att_ok["basis"], quiet=True, receipt_id="rcpt-real")
            real_res_id = store.get("tasks", refs["ok_task"])["result_id"]
            # Late invalid duplicate must NOT overwrite SATISFIED task
            adapter.emit_finish(
                att_ok["attempt_id"],
                summary="STALE_BAD",
                basis=att_ok["basis"],
                quiet=False,
                receipt_id="rcpt-stale-bad",
                result_capsule={"schema_version": "bad"},
            )
            t_ok = store.get("tasks", refs["ok_task"])
            self.assertEqual(t_ok["disposition"], "SATISFIED")
            self.assertEqual(t_ok["result_id"], real_res_id)
            self.assertIsNone(t_ok["waiting_reason"])
            self.assertIsNone(t_ok["repair_needed"])

            # Effect-class gate on stranded_recovery
            att_edef = [a for a in store.all("attempts") if a["task_id"] == refs["effect_default"]][0]
            att_eexp = [a for a in store.all("attempts") if a["task_id"] == refs["effect_explicit"]][0]
            att_safe = [a for a in store.all("attempts") if a["task_id"] == refs["safe_read"]][0]
            adapter.emit_error(att_edef["attempt_id"], error="network_timeout", quiet=True)
            adapter.emit_error(att_eexp["attempt_id"], error="network_timeout", quiet=True)
            adapter.emit_error(att_safe["attempt_id"], error="network_timeout", quiet=True)
            await rt.pump()
            self.assertEqual(len([a for a in store.all("attempts") if a["task_id"] == refs["effect_default"]]), 1)
            self.assertEqual(store.get("tasks", refs["effect_default"])["repair_needed"]["kind"], "effect_class_blocks_auto_retry")
            self.assertEqual(len([a for a in store.all("attempts") if a["task_id"] == refs["effect_explicit"]]), 1)
            self.assertEqual(len([a for a in store.all("attempts") if a["task_id"] == refs["safe_read"]]), 2)
            self.assertEqual(store.get("tasks", refs["safe_read"])["last_recovery_reason"], "stranded_recovery")

            # Non-quiet completion stays in active_workers & is NOT premature NATIVE_SATISFIED
            att_bg = [a for a in store.all("attempts") if a["task_id"] == refs["bg_task"]][0]
            adapter.emit_finish(att_bg["attempt_id"], summary="MSG_DONE", basis=att_bg["basis"], quiet=False)
            console = rt.console_snapshot()
            bg_view = [t for t in console["task_tree"] if t["task_id"] == refs["bg_task"]][0]
            self.assertEqual(bg_view["state"], "NATIVE_AWAITING_QUIET")
            self.assertFalse(bg_view["goal_satisfied"])
            self.assertIn(refs["bg_task"], [w["task_id"] for w in console["active_workers"]])
            # Once execution_quiet arrives, transitions to NATIVE_SATISFIED & leaves active_workers
            rt.record_native_event({
                "event_id": "ev:bg:quiet",
                "attempt_id": att_bg["attempt_id"],
                "native_seq": 99,
                "native_ref": att_bg["native_ref"],
                "kind": "execution_quiet",
                "evidence_ref": "native:bg:quiet",
            })
            console2 = rt.console_snapshot()
            bg_view2 = [t for t in console2["task_tree"] if t["task_id"] == refs["bg_task"]][0]
            self.assertEqual(bg_view2["state"], "NATIVE_SATISFIED")
            self.assertTrue(bg_view2["goal_satisfied"])
            self.assertNotIn(refs["bg_task"], [w["task_id"] for w in console2["active_workers"]])
            conn.close()

            # 3) Built-in artifact_contract verifier & OarExecutorAdapter._finalize_completed quiet check
            hp = mo_gateway.HostPolicy(object(), {}, None)
            self.assertIn("artifact_contract", hp.verifiers)
            missing_task = {
                "cwd": str(wd),
                "result_rule": {"kind": "artifact_contract", "name": "artifact_contract", "refs": ["missing.pdf"]},
            }
            empty_exit0_ev = {"receipt": {"results": [{"status": "completed", "summary": ""}]}}
            self.assertFalse(hp.verifiers["artifact_contract"](missing_task, empty_exit0_ev))

            real_file = wd / "report.csv"
            real_bytes = b"col1,col2\n1,2\n"
            real_file.write_bytes(real_bytes)
            real_sha = hashlib.sha256(real_bytes).hexdigest()
            wrong_sha = hashlib.sha256(b"other").hexdigest()
            self.assertFalse(hp.verifiers["artifact_contract"](
                {"cwd": str(wd), "result_rule": {"kind": "artifact_contract", "name": "artifact_contract", "refs": [f"report.csv@sha256:{wrong_sha}"]}},
                empty_exit0_ev,
            ))
            self.assertTrue(hp.verifiers["artifact_contract"](
                {"cwd": str(wd), "result_rule": {"kind": "artifact_contract", "name": "artifact_contract", "refs": [f"report.csv@sha256:{real_sha}"]}},
                empty_exit0_ev,
            ))

            # OAR _finalize_completed without quiet confirmation must NOT emit execution_quiet
            oar_conn = _make_db(wd / "oar_q.db")
            oar_lock = threading.RLock()
            oar_events: list[dict[str, Any]] = []
            profile = OarProfile(name="oar-q", runtime="claude", cwd=str(wd), oar_bin=None, enforce_pin=False, check_npx=False)
            oar = OarExecutorAdapter(
                connection=oar_conn,
                store=Store(oar_conn, lock=oar_lock),
                lock=oar_lock,
                runner=_oar_runner(json.dumps({"status": "completed", "summary": "done"})),
                which=lambda n: f"/usr/bin/{n}",
                profiles={"oar-q": profile},
                authorize=lambda *a, **kw: True,
                record_native_event=lambda ev: oar_events.append(ev),
                enforce_pin=False,
                check_npx=False,
            )
            await oar.ensure_started(
                "att-oar-q",
                {"task_revision": 1, "dependency_results": {}, "required_input_ids": []},
                {**profile.descriptor(), "task_id": "tq", "goal": "g", "prompt": "g", "principal_ref": "p", "scope_ref": "s"},
            )
            obs = await oar.observe("att-oar-q")
            self.assertEqual(obs["status"], "COMPLETED")
            self.assertFalse(obs["quiet"])
            self.assertIn("execution_finished", [e["kind"] for e in oar_events])
            self.assertNotIn("execution_quiet", [e["kind"] for e in oar_events])
            oar_conn.close()


if __name__ == "__main__":
    unittest.main()
