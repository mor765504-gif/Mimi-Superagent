"""V17R W04 tests for AWC-1, AWC-2, AWC-3, and AWC-6 (ChatService, RunController, Routines)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / "core"), str(ROOT / "frontend"), str(ROOT / "deploy" / "hermes")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_routines import RoutineError, RoutineService
from deploy.hermes import ui26_routines_hook as hooks
from deploy.hermes.ui26_routines import HermesJobs, RoutineConsumer
from deploy.mimi_cli.mimi_routine_features import RoutineFeatures
from server.app import Request
from server.features.target_role.feature import ChatService
from server.features.target_role.hermes import HermesClient


class _FakeSSEStream:
    def __init__(self, frames: list[bytes], *, hold_before_end: threading.Event | None = None):
        self._frames = list(frames)
        self._hold = hold_before_end
        self._idx = 0
        self.closed = False

    def readline(self, _limit: int = -1) -> bytes:
        if self._idx < len(self._frames):
            line = self._frames[self._idx]
            self._idx += 1
            return line
        if self._hold is not None:
            self._hold.wait(timeout=3.0)
            self._hold = None
        return b""

    def close(self) -> None:
        self.closed = True


class _FakeHermesClient(HermesClient):
    def __init__(
        self,
        *,
        on_post_stream=None,
        on_post_sync=None,
        run_status_map: dict[str, dict] | None = None,
        fail_run_readback: bool = False,
    ):
        super().__init__("http://127.0.0.1:19999/p/default", {"Authorization": "Bearer test"})
        self.on_post_stream = on_post_stream
        self.on_post_sync = on_post_sync
        self.run_status_map = run_status_map if run_status_map is not None else {}
        self.fail_run_readback = fail_run_readback
        self.post_calls: list[dict] = []
        self._lock = threading.Lock()
        self._seq = 0

    def for_session(self, sid):
        return self

    def with_headers(self, extra):
        return self

    def open(self, method, path, body=None, stream=False):
        if method == "GET" and path.endswith("/messages"):
            sid = path.split("/api/sessions/")[1].split("/messages")[0]
            return {"session_id": sid, "data": []}
        if method == "GET" and path.startswith("/v1/runs/"):
            rid = path.split("/v1/runs/")[1]
            if self.fail_run_readback:
                raise RuntimeError("upstream_readback_unavailable")
            return self.run_status_map.get(rid, {"run_id": rid, "status": "completed", "session_id": "s1"})
        if method == "POST" and path.endswith("/chat"):
            with self._lock:
                self._seq += 1
                rid = f"sync_{self._seq}"
                self.post_calls.append({"run_id": rid, "path": path, "body": body, "stream": False})
            if callable(self.on_post_sync):
                return self.on_post_sync(rid, path, body)
            return {"session_id": "s1", "message": {"role": "assistant", "content": "ok"}}
        if method == "POST" and path.endswith("/chat/stream"):
            with self._lock:
                self._seq += 1
                rid = f"run_{self._seq}"
                self.post_calls.append({"run_id": rid, "path": path, "body": body, "stream": True})
            if callable(self.on_post_stream):
                return self.on_post_stream(rid, path, body)
            self.run_status_map[rid] = {"run_id": rid, "status": "completed", "session_id": "s1"}
            return _FakeSSEStream([
                b"event: run.started\n",
                f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                b"\n",
                b"event: run.completed\n",
                f'data: {{"run_id":"{rid}","session_id":"s1","output":"ok"}}\n'.encode(),
                b"\n",
            ])
        raise AssertionError(f"Unexpected open({method}, {path})")


class TestW04ChatWakeAndRunControl(unittest.TestCase):
    AUTH = {"authenticated": True, "principal": "owner", "profile": "default", "allowed_sessions": ["s1"]}

    def test_awc1_drain_exit_lost_wake_20x(self):
        """AWC-1: 20/20 enqueues arriving during drain-exit never strand."""
        for i in range(20):
            client = _FakeHermesClient()
            svc = ChatService({"hermes": client})
            orig_pop = svc.run_control.queues.pop_next_for_dispatch
            entered_none = threading.Event()
            release_drain = threading.Event()
            armed = {"once": True}

            def hooked_pop(scope):
                res = orig_pop(scope)
                if res is None and armed["once"]:
                    armed["once"] = False
                    entered_none.set()
                    release_drain.wait(timeout=2.0)
                return res

            svc.run_control.queues.pop_next_for_dispatch = hooked_pop
            q_scope = svc._queue_scope(self.AUTH, "s1")
            item_cancel, _ = svc.run_control.queues.enqueue(q_scope, session_id="s1", text=f"ephemeral-{i}")
            with svc.guard:
                svc._draining_queues.add(q_scope)
            svc.run_control.queues.cancel(q_scope, item_cancel["queue_id"])
            t = threading.Thread(target=svc._drain_next_queued, args=(self.AUTH, "s1"), daemon=True)
            t.start()
            self.assertTrue(entered_none.wait(timeout=2.0))

            req = Request("POST", "/api/features/target_role/sessions/s1/queue", {}, {}, {"text": f"msg-{i}"}, auth=self.AUTH)
            sc, resp = svc.enqueue_message(req, "s1")
            self.assertEqual(sc, 201)
            release_drain.set()
            t.join(timeout=2.0)

            deadline = time.monotonic() + 2.0
            while len(client.post_calls) < 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(client.post_calls), 1, f"iter {i} stranded")
            q_state = svc.get_queue(Request("GET", "/api/features/target_role/sessions/s1/queue", {}, {}, None, auth=self.AUTH), "s1")
            accepted_item = next(it for it in q_state["items"] if it["queue_id"] == resp["item"]["queue_id"])
            self.assertEqual(accepted_item["status"], "dispatched")

    def test_awc2_pre_stream_starting_reservation_20x_and_non_stream_drain(self):
        """AWC-2: 20/20 enqueues during POST /chat/stream observe STARTING reservation and never false-fail 409."""
        for i in range(20):
            in_post = threading.Event()
            release_post = threading.Event()
            turn1_done = threading.Event()

            def on_post(rid, path, body):
                if rid == "run_1":
                    in_post.set()
                    release_post.wait(timeout=2.0)
                return _FakeSSEStream([
                    b"event: run.started\n",
                    f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                    b"\n",
                    b"event: run.completed\n",
                    f'data: {{"run_id":"{rid}","session_id":"s1","output":"ok"}}\n'.encode(),
                    b"\n",
                ])

            client = _FakeHermesClient(on_post_stream=on_post)
            svc = ChatService({"hermes": client})

            def run_turn1():
                req = Request("POST", "/api/features/target_role/sessions/s1/chat/stream", {}, {}, {"message": "turn1"}, auth=self.AUTH)
                req.u01_stream = True
                resp = svc.chat(req, "s1")
                for _ in resp.body:
                    pass
                turn1_done.set()

            t1 = threading.Thread(target=run_turn1, daemon=True)
            t1.start()
            self.assertTrue(in_post.wait(timeout=2.0))

            # Active slot MUST already be visible with phase='STARTING' before POST returns.
            active = svc.run_control.active_run_for_session("owner", "default", "s1")
            self.assertIsNotNone(active)
            self.assertEqual(active.phase, "STARTING")

            req2 = Request("POST", "/api/features/target_role/sessions/s1/queue", {}, {}, {"text": f"turn2-{i}"}, auth=self.AUTH)
            sc, enq = svc.enqueue_message(req2, "s1")
            self.assertEqual(sc, 201)
            self.assertEqual(enq["active_phase"], "STARTING")
            qid = enq["item"]["queue_id"]

            time.sleep(0.02)
            release_post.set()
            self.assertTrue(turn1_done.wait(timeout=2.0))

            deadline = time.monotonic() + 2.0
            while len(client.post_calls) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(client.post_calls), 2, f"iter {i} failed to drain turn2")
            q_state = svc.get_queue(Request("GET", "/api/features/target_role/sessions/s1/queue", {}, {}, None, auth=self.AUTH), "s1")
            it2 = next(it for it in q_state["items"] if it["queue_id"] == qid)
            self.assertEqual(it2["status"], "dispatched")

        # Non-streaming chat() MUST also reserve pre-stream and drain queued items on release.
        in_sync = threading.Event()
        release_sync = threading.Event()

        def on_sync(rid, path, body):
            in_sync.set()
            release_sync.wait(timeout=2.0)
            return {"session_id": "s1", "message": {"role": "assistant", "content": "sync-ok"}}

        client = _FakeHermesClient(on_post_sync=on_sync)
        svc = ChatService({"hermes": client})
        sync_done = threading.Event()

        def run_sync():
            req = Request("POST", "/api/features/target_role/sessions/s1/chat", {}, {}, {"message": "sync1"}, auth=self.AUTH)
            req.u01_stream = False
            svc.chat(req, "s1")
            sync_done.set()

        ts = threading.Thread(target=run_sync, daemon=True)
        ts.start()
        self.assertTrue(in_sync.wait(timeout=2.0))
        sc, enq = svc.enqueue_message(
            Request("POST", "/api/features/target_role/sessions/s1/queue", {}, {}, {"text": "after-sync"}, auth=self.AUTH),
            "s1",
        )
        self.assertEqual(sc, 201)
        release_sync.set()
        self.assertTrue(sync_done.wait(timeout=2.0))
        deadline = time.monotonic() + 2.0
        while len(client.post_calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(client.post_calls), 2)

    def test_awc3_unknown_transitions_to_reconcile_and_stopping_holds_slot(self):
        """AWC-3: unknown outcome sets WAITING_PREVIOUS_RUN_RECONCILE (never idle); stopping holds active slot."""
        # Part A: 20x unknown outcome -> explicit WAITING_PREVIOUS_RUN_RECONCILE, then recovery via readback.
        for i in range(20):
            hold = threading.Event()

            def on_post(rid, path, body):
                if rid == "run_1":
                    return _FakeSSEStream([
                        b"event: run.started\n",
                        f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                        b"\n",
                    ], hold_before_end=hold)
                return _FakeSSEStream([
                    b"event: run.started\n",
                    f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                    b"\n",
                    b"event: run.completed\n",
                    f'data: {{"run_id":"{rid}","session_id":"s1","output":"ok"}}\n'.encode(),
                    b"\n",
                ])

            client = _FakeHermesClient(on_post_stream=on_post, fail_run_readback=True)
            svc = ChatService({"hermes": client})
            req1 = Request("POST", "/api/features/target_role/sessions/s1/chat/stream", {}, {}, {"message": "turn1"}, auth=self.AUTH)
            req1.u01_stream = True
            resp1 = svc.chat(req1, "s1")
            sc, enq = svc.enqueue_message(
                Request("POST", "/api/features/target_role/sessions/s1/queue", {}, {}, {"text": f"q-{i}"}, auth=self.AUTH),
                "s1",
            )
            self.assertEqual(sc, 201)
            qid = enq["item"]["queue_id"]
            hold.set()
            for _ in resp1.body:
                pass
            time.sleep(0.02)

            q_state = svc.get_queue(Request("GET", "/api/features/target_role/sessions/s1/queue", {}, {}, None, auth=self.AUTH), "s1")
            self.assertEqual(q_state["active_status"], "reconciling")
            self.assertEqual(q_state["waiting_reason"], "WAITING_PREVIOUS_RUN_RECONCILE")
            it = next(x for x in q_state["items"] if x["queue_id"] == qid)
            self.assertEqual(it["status"], "queued")
            self.assertEqual(it["waiting_reason"], "WAITING_PREVIOUS_RUN_RECONCILE")

            # Now readback recovers terminal status -> clears reconcile and auto-drains queued item!
            client.fail_run_readback = False
            client.run_status_map["run_1"] = {"run_id": "run_1", "status": "completed", "session_id": "s1"}
            svc.run(Request("GET", "/api/features/target_role/sessions/s1/runs/run_1", {}, {}, None, auth=self.AUTH), "s1", "run_1")
            deadline = time.monotonic() + 2.0
            while len(client.post_calls) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(client.post_calls), 2)

        # Part B: status='stopping' MUST NOT release active slot when SSE disconnects before terminal.
        hold_stop = threading.Event()

        def on_post_stopping(rid, path, body):
            if rid == "run_1":
                return _FakeSSEStream([
                    b"event: run.started\n",
                    f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                    b"\n",
                    b"event: run.stopping\n",
                    f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                    b"\n",
                ], hold_before_end=hold_stop)
            return _FakeSSEStream([
                b"event: run.started\n",
                f'data: {{"run_id":"{rid}","session_id":"s1"}}\n'.encode(),
                b"\n",
                b"event: run.completed\n",
                f'data: {{"run_id":"{rid}","session_id":"s1","output":"ok"}}\n'.encode(),
                b"\n",
            ])

        client = _FakeHermesClient(
            on_post_stream=on_post_stopping,
            run_status_map={"run_1": {"run_id": "run_1", "status": "stopping", "session_id": "s1"}},
        )
        svc = ChatService({"hermes": client})
        req1 = Request("POST", "/api/features/target_role/sessions/s1/chat/stream", {}, {}, {"message": "turn1"}, auth=self.AUTH)
        req1.u01_stream = True
        resp1 = svc.chat(req1, "s1")
        svc.enqueue_message(
            Request("POST", "/api/features/target_role/sessions/s1/queue", {}, {}, {"text": "after-stop"}, auth=self.AUTH),
            "s1",
        )
        hold_stop.set()
        for _ in resp1.body:
            pass
        time.sleep(0.03)
        # Active slot is STILL held while stopping; queued turn did NOT prematurely fire.
        active = svc.run_control.active_run_for_session("owner", "default", "s1")
        self.assertIsNotNone(active)
        self.assertEqual(active.status, "stopping")
        self.assertEqual(len(client.post_calls), 1)

        # Once readback settles to terminal cancelled, slot releases and queued turn fires!
        client.run_status_map["run_1"] = {"run_id": "run_1", "status": "cancelled", "session_id": "s1"}
        svc.run(Request("GET", "/api/features/target_role/sessions/s1/runs/run_1", {}, {}, None, auth=self.AUTH), "s1", "run_1")
        deadline = time.monotonic() + 2.0
        while len(client.post_calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(client.post_calls), 2)


class TestW04RoutineIsolation(unittest.TestCase):
    def test_awc6_deleted_and_broken_jobs_isolated_per_job(self):
        """AWC-6: Deleting or breaking one bound job never blocks healthy cron jobs or reconciliation."""
        with tempfile.TemporaryDirectory(prefix="w04_awc6_") as td:
            tmp = Path(td).resolve()
            home = tmp / "hermes-home"
            (home / "cron" / "output").mkdir(parents=True, exist_ok=True)
            store = CoreStore(tmp / "core.db", tmp / "blobs")
            try:
                jobs_db = {
                    "job_a": {"id": "job_a", "name": "A", "enabled": True, "paused": False, "schedule": {"kind": "interval", "minutes": 5}},
                    "job_b": {"id": "job_b", "name": "B", "enabled": True, "paused": False, "schedule": {"kind": "interval", "minutes": 5}},
                    "job_c": {"id": "job_c", "name": "C", "enabled": True, "paused": False, "schedule": {"kind": "interval", "minutes": 5}},
                }

                class _Http404(RuntimeError):
                    status = 404

                def fake_request(path, method="GET", body=None):
                    if path.startswith("/api/jobs/"):
                        jid = path[len("/api/jobs/"):].split("/")[0]
                        if jid not in jobs_db:
                            raise _Http404(f"Job not found: {jid}")
                        return {"job": jobs_db[jid]}
                    return {"jobs": list(jobs_db.values())}

                identity = {"authenticated": True, "principal": "owner", "profile": "default", "routine_producer": True}
                bindings = [
                    {"provider": "hermes", "job_id": "job_a", "principals": ["owner"], "profile": "default", "name": "A", "owner": "seat-a", "timezone": "UTC", "history_complete": True},
                    {"provider": "hermes", "job_id": "job_b", "principals": ["owner"], "profile": "default", "name": "B", "owner": "seat-b", "timezone": "UTC", "history_complete": True},
                    {"provider": "hermes", "job_id": "job_c", "principals": ["owner"], "profile": "default", "name": "C", "owner": "seat-c", "timezone": "UTC", "history_complete": True},
                ]
                hermes_jobs = HermesJobs(fake_request, hooks.NativeResults(home / "cron/output"))
                service = RoutineService(store, {"hermes": hermes_jobs}, bindings)
                port = hooks.NativeServicePort(service, identity)
                consumer = RoutineConsumer(port, [identity])

                # Delete job_a and break job_c (missing boolean enabled).
                del jobs_db["job_a"]
                jobs_db["job_c"] = {"id": "job_c", "name": "Broken"}

                # HermesJobs.read distinguishes 404 as JOB_DELETED.
                with self.assertRaises(RoutineError) as del_ctx:
                    hermes_jobs.read("job_a")
                self.assertEqual(del_ctx.exception.code, "JOB_DELETED")
                self.assertEqual(del_ctx.exception.status, 404)

                # RoutineService.poll isolates job_a (deleted) and job_c (error) while keeping job_b healthy!
                polled = service.poll(identity)["items"]
                by_id = {item["job_id"]: item for item in polled}
                self.assertEqual(by_id["job_a"]["status"], "deleted")
                self.assertTrue(by_id["job_a"]["deleted"])
                self.assertEqual(by_id["job_a"]["error_code"], "JOB_DELETED")
                self.assertEqual(by_id["job_c"]["status"], "error")
                self.assertEqual(by_id["job_c"]["error_code"], "INVALID_SOURCE")
                self.assertTrue(by_id["job_b"]["enabled"])

                # observe_tick MUST NOT fail or suppress scheduler_tick when job_a is deleted!
                old_home = os.environ.get("HERMES_HOME")
                os.environ["HERMES_HOME"] = str(home)
                old_hook = hooks._HOOK
                try:
                    hook = hooks.NativeRoutineHook(consumer, port, home, {"job_a", "job_b", "job_c"})
                    hooks._HOOK = hook
                    tick_calls = 0

                    @hooks.observe_tick
                    def wrapped_scheduler_tick():
                        nonlocal tick_calls
                        tick_calls += 1
                        return 1

                    self.assertEqual(wrapped_scheduler_tick(), 1)
                    self.assertEqual(tick_calls, 1)

                    # RoutineFeatures._reconcile_authorized isolates deleted/404 job without crashing.
                    features = RoutineFeatures(
                        home=home,
                        request=fake_request,
                        bindings=bindings,
                        producer_selector="producer",
                    )

                    class _PerJobHook:
                        def __init__(self):
                            self.job_ids = {"job_a", "job_b"}
                            self.seen = []

                        def tick(self):
                            jid = next(iter(self.job_ids))
                            self.seen.append(jid)
                            if jid == "job_a":
                                raise RoutineError("JOB_DELETED", "deleted", 404)

                    pjh = _PerJobHook()
                    features._hook = pjh
                    features._services = {
                        "ui26.routine_identity": lambda _: identity,
                        "routines_guard": SimpleNamespace(bindings=service.bindings),
                    }
                    deferred = features._reconcile_authorized()
                    self.assertEqual(deferred, ["job_a"])
                    self.assertEqual(pjh.seen, ["job_a", "job_b"])
                finally:
                    hooks._HOOK = old_hook
                    if old_home is None:
                        os.environ.pop("HERMES_HOME", None)
                    else:
                        os.environ["HERMES_HOME"] = old_home
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
