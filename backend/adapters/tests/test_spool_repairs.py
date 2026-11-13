"""Regressions for adapter audit A01/A06/A07/A08, local ports only."""

import concurrent.futures
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from assisthub_core import contracts as c, core_protocol as protocol
from adapters.spool import FileSpool, SpoolFull
from adapters.drain.backoff import compute_backoff
from adapters.tests.test_spool import FakeCore, env


class RepairTest(unittest.TestCase):
    def test_unicode_keys_native_node_append_python_drain_both_copies(self):
        repo = Path(__file__).resolve().parents[2]
        payload = {
            "\ue000": "BMP",
            "\U00010000": "supplementary",
            "nested": [{"\U0001f680": 2, "\uffff": 1, "1": 3}],
        }
        for module in (
            repo / "adapters/spool-node/spool.mjs",
            repo / "attendance/moodle/lean_spool.mjs",
        ):
            with self.subTest(module=module), tempfile.TemporaryDirectory() as root:
                script = """
const api = await import(process.argv[1]);
const payload = JSON.parse(process.argv[3]);
const e = api.makeEnvelope({source: 'whatsapp', sourceEventId: 'unicode', kind: 'message',
    payload, observedAt: '2026-11-11T00:00:00Z'});
await api.appendEnvelope(process.argv[2], 'whatsapp', e);
console.log(api.canonicalJson(payload));
"""
                result = subprocess.run(
                    [
                        shutil.which("node"),
                        "--input-type=module",
                        "-e",
                        script,
                        module.as_uri(),
                        root,
                        json.dumps(payload),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), c.canonical_json(payload))
                spool = FileSpool(root, "whatsapp")
                envelope = json.loads(next(spool.dir.glob("*.json")).read_text())
                self.assertEqual(envelope["content_hash"], c.content_hash(payload))
                self.assertEqual(spool.drain(FakeCore().submit), 1)

    def test_concurrent_file_and_byte_capacity(self):
        for capacity in (
            {"max_files": 1},
            {"max_bytes": len(c.canonical_json(env()).encode())},
        ):
            with self.subTest(capacity=capacity), tempfile.TemporaryDirectory() as root:
                spools = [FileSpool(root, "whatsapp", **capacity) for _ in range(12)]
                barrier = threading.Barrier(len(spools))

                def append(spool):
                    barrier.wait(5)
                    try:
                        spool.append(env())
                        return True
                    except SpoolFull:
                        return False

                with concurrent.futures.ThreadPoolExecutor(len(spools)) as pool:
                    self.assertEqual(sum(pool.map(append, spools)), 1)
                self.assertEqual(spools[0].status()["queued"], 1)
                with spools[0].manager.recovery():
                    pass

    def test_publication_serializes_other_process_and_standalone(self):
        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            script = """
import importlib.util,sys
spec=importlib.util.spec_from_file_location('lean',sys.argv[2]);lean=importlib.util.module_from_spec(spec);spec.loader.exec_module(lean)
from adapters.tests.test_spool import env
lean.append_envelope(sys.argv[1],'whatsapp',env())
"""
            import sys

            with spool.manager.operation(), spool.manager.publication("whatsapp"):
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        script,
                        root,
                        str(repo / "attendance/extractor/attendance/lean_spool.py"),
                    ]
                )
                try:
                    time.sleep(0.1)
                    self.assertIsNone(proc.poll())
                    self.assertEqual(spool.status()["queued"], 0)
                finally:
                    self.addCleanup(
                        lambda: proc.kill() if proc.poll() is None else None
                    )
            self.assertEqual(proc.wait(5), 0)
            self.assertEqual(spool.status()["queued"], 1)

    def test_extreme_backoff_is_capped(self):
        for attempt in (1024, 10**100):
            self.assertEqual(compute_backoff(attempt, rng=lambda: 1), 60)
            self.assertEqual(compute_backoff(attempt, base=0, rng=lambda: 1), 0)
        self.assertEqual(
            compute_backoff(2000, base=5e-324, cap=1e308, rng=lambda: 1),
            __import__("math").ldexp(5e-324, 2000),
        )

    def test_multiprocess_capacity_and_node_publication_fence(self):
        import sys

        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp", max_files=1)
            script = """
import sys
from adapters.spool import FileSpool,SpoolFull
from adapters.tests.test_spool import env
try: FileSpool(sys.argv[1],'whatsapp',max_files=1).append(env())
except SpoolFull: sys.exit(7)
"""
            with spool.manager.operation(), spool.manager.publication("whatsapp"):
                processes = [
                    subprocess.Popen([sys.executable, "-c", script, root])
                    for _ in range(4)
                ]
                time.sleep(0.1)
                self.assertTrue(all(p.poll() is None for p in processes))
            self.assertEqual(sorted(p.wait(5) for p in processes), [0, 7, 7, 7])
            self.assertEqual(spool.status()["queued"], 1)
            for module in (
                repo / "adapters/spool-node/spool.mjs",
                repo / "attendance/moodle/lean_spool.mjs",
            ):
                node = """
const api=await import(process.argv[1]);
await api.appendEnvelope(process.argv[2], 'whatsapp', api.makeEnvelope({source:'whatsapp',
sourceEventId:'node',kind:'message',payload:{},observedAt:'2026-11-11T00:00:00Z'}));
"""
                before = spool.status()["queued"]
                with spool.manager.operation(), spool.manager.publication("whatsapp"):
                    proc = subprocess.Popen(
                        [
                            shutil.which("node"),
                            "--input-type=module",
                            "-e",
                            node,
                            module.as_uri(),
                            root,
                        ]
                    )
                    time.sleep(0.1)
                    self.assertIsNone(proc.poll())
                    self.assertEqual(spool.status()["queued"], before)
                self.assertEqual(proc.wait(5), 0)
                self.assertEqual(spool.status()["queued"], before + 1)

    def test_publication_lock_mode_and_symlink_refusal(self):
        import stat
        from adapters.spool import InvalidLockToken

        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            old_umask = os.umask(0o077)
            try:
                spool.append(env())
            finally:
                os.umask(old_umask)
            lock = Path(root) / ".spool-append-whatsapp.lock"
            self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o660)
            with spool.manager.recovery():
                lock.unlink()
                target = Path(root) / "external"
                target.write_bytes(b"untouched")
                lock.symlink_to(target)
            with self.assertRaises((OSError, InvalidLockToken)):
                spool.append(env())
            self.assertEqual(target.read_bytes(), b"untouched")
            self.assertTrue(spool.manager.join(0))

    def test_fast_generic_callable_with_timeout_succeeds(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            for index in range(4):
                spool.append(env(str(index)))
            core = FakeCore()
            self.assertEqual(spool.drain(core.submit, timeout=1), 4)
            self.assertEqual(len(core.calls), 4)
            self.assertEqual(spool.status()["queued"], 0)
            self.assertTrue(spool.manager.join(1))

    def test_timed_callback_retains_lifecycle_and_process_lease_then_late_ack(self):
        import sys
        from adapters.spool import SpoolBusy

        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            first = spool.append(env("first"))
            spool.append(env("second"))
            entered, finish = threading.Event(), threading.Event()
            calls = []
            core = FakeCore()

            def submit(envelope):
                calls.append(envelope)
                entered.set()
                finish.wait(5)
                return core.submit(envelope)

            try:
                start = time.monotonic()
                self.assertEqual(spool.drain(submit, timeout=0.03), 0)
                self.assertLess(time.monotonic() - start, 0.3)
                self.assertTrue(entered.wait(1))
                self.assertTrue(first.exists())
                self.assertFalse(spool.manager.join(0))
                for _ in range(10):
                    other = FileSpool(root, "whatsapp")
                    with self.assertRaises(SpoolBusy):
                        other.drain(submit, timeout=0.01)
                self.assertEqual(len(calls), 1)
                script = """
import sys
from adapters.spool import FileSpool,SpoolBusy
spool=FileSpool(sys.argv[1],'whatsapp')
try:spool.drain(lambda e:None,timeout=.01)
except SpoolBusy:sys.exit(0)
sys.exit(2)
"""
                result = subprocess.run(
                    [sys.executable, "-c", script, root], capture_output=True, timeout=5
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                with self.assertRaises(SpoolBusy):
                    with spool.manager.recovery():
                        pass
                spool.manager.stop()
                self.assertFalse(spool.manager.join(0.01))
            finally:
                finish.set()
                self.assertTrue(spool.manager.join(3))
            self.assertFalse(first.exists())
            self.assertEqual(spool.status()["queued"], 1)
            self.assertEqual(spool.status()["submission_outcome"], "late_completion")
            self.assertEqual(len(calls), 1)
            with spool.manager.recovery():
                pass

    def test_late_bad_ack_and_changed_original_are_retained(self):
        for mode in ("bad_ack", "replaced_file", "exception"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as root:
                spool = FileSpool(root, "whatsapp")
                original = spool.append(env())
                finish = threading.Event()

                def submit(envelope):
                    finish.wait(3)
                    if mode == "exception":
                        raise RuntimeError("unknown effect")
                    if mode == "replaced_file":
                        replacement = original.with_suffix(".tmp")
                        replacement.write_bytes(original.read_bytes())
                        replacement.replace(original)
                    receipt = FakeCore().submit(envelope)
                    if mode == "bad_ack":
                        receipt["content_hash"] = "sha256:" + "0" * 64
                    return receipt

                try:
                    self.assertEqual(spool.drain(submit, timeout=0.01), 0)
                finally:
                    finish.set()
                    self.assertTrue(spool.manager.join(3))
                self.assertTrue(original.exists())
                self.assertIsNotNone(spool.status()["last_error"])
                # The completed unknown operation does not add a manual fence.
                self.assertEqual(spool.drain(FakeCore().submit, timeout=1), 1)

    def test_timed_worker_close_uncertainty_poison_is_not_retried(self):
        import adapters.spool.spool as module
        from adapters.spool import LockCleanupError

        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            spool.append(env())
            finish = threading.Event()
            core = FakeCore()

            def submit(envelope):
                finish.wait(3)
                return core.submit(envelope)

            self.assertEqual(spool.drain(submit, timeout=0.01), 0)
            close = os.close
            attempts = []

            def uncertain(fd):
                attempts.append(fd)
                close(fd)
                raise OSError("injected close uncertainty")

            # Callback has already been issued. Its next close is the drain
            # directory fsync descriptor, owned by the manager in this thread.
            with mock.patch.object(module.os, "close", uncertain):
                finish.set()
                deadline = time.monotonic() + 3
                while spool.manager._failure is None and time.monotonic() < deadline:
                    time.sleep(0.005)
                with self.assertRaises(LockCleanupError):
                    spool.manager.join(1)
            self.assertEqual(len(attempts), 1)

    def test_process_exit_does_not_atexit_join_unresolved_callback(self):
        import sys

        with tempfile.TemporaryDirectory() as root:
            script = """
import sys,threading
from adapters.spool import FileSpool
from adapters.tests.test_spool import env
s=FileSpool(sys.argv[1],'whatsapp');s.append(env())
entered=threading.Event()
def submit(e):
    entered.set()
    threading.Event().wait()
assert s.drain(submit,timeout=.03)==0
assert entered.wait(1)
assert not s.manager.join(0)
"""
            result = subprocess.run(
                [sys.executable, "-c", script, root], capture_output=True, timeout=3
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            # Process death releases OS leases. Original identity can replay.
            spool = FileSpool(root, "whatsapp")
            self.assertEqual(spool.drain(FakeCore().submit, timeout=1), 1)

    def test_real_core_lost_ack_process_restart_replays_one_business_commit(self):
        import sys
        from adapters.tests.test_e2e_processes import ProcessEndToEndTest
        from assisthub_core.store import open_reader

        harness = ProcessEndToEndTest()
        harness.setUp()
        try:
            harness.start_core()
            spool = FileSpool(harness.tmp / "spool", "whatsapp")
            queued = spool.append(env("lost-ack"))
            original = queued.read_bytes()
            proxy = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            proxy.bind(str(harness.tmp / "lost.sock"))
            proxy.listen(1)
            proxy.settimeout(5)
            errors = []
            committed = threading.Event()

            def lose_ack():
                try:
                    with proxy.accept()[0] as conn:
                        request = bytearray()
                        while not request.endswith(b"\n"):
                            request.extend(conn.recv(65536))
                        envelope = json.loads(request)["args"]["envelope"]
                        receipt = protocol.CoreClient(harness.tmp / "core.sock").ingest(
                            envelope
                        )
                        self.assertEqual(receipt["status"], "accepted")
                        committed.set()
                        # The real Core durable ACK is deliberately lost here.
                except BaseException as exc:
                    errors.append(exc)

            peer = threading.Thread(target=lose_ack)
            peer.start()
            try:
                script = """
import sys
from adapters.spool import FileSpool
from assisthub_core.core_protocol import CoreClient
spool=FileSpool(sys.argv[1],'whatsapp')
assert spool.drain(CoreClient(sys.argv[2]).ingest,timeout=1)==0
assert spool.manager.join(2)
assert spool.status()['queued']==1
"""
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(harness.tmp / "spool"),
                        str(harness.tmp / "lost.sock"),
                    ],
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(committed.wait(1))
            finally:
                peer.join(5)
                proxy.close()
            self.assertFalse(peer.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(queued.read_bytes(), original)
            reopened = FileSpool(harness.tmp / "spool", "whatsapp")
            receipts = []

            def retry(envelope):
                receipt = protocol.CoreClient(harness.tmp / "core.sock").ingest(
                    envelope
                )
                receipts.append(receipt)
                return receipt

            self.assertEqual(reopened.drain(retry, timeout=2), 1)
            self.assertEqual(receipts[0]["status"], "duplicate")
            self.assertEqual(
                receipts[0]["idempotency_key"], json.loads(original)["idempotency_key"]
            )
            self.assertEqual(
                receipts[0]["content_hash"], json.loads(original)["content_hash"]
            )
            reader = open_reader(harness.tmp / "core.db")
            try:
                rows = reader.execute(
                    "SELECT idempotency_key,version FROM source_events"
                ).fetchall()
                self.assertEqual(
                    [tuple(row) for row in rows], [("whatsapp:lost-ack", 1)]
                )
            finally:
                reader.close()
        finally:
            harness.tearDown()

    def test_timed_mutated_submission_identity_cannot_release_original(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            path = spool.append(env())
            original = path.read_bytes()

            def mutate(envelope):
                envelope["idempotency_key"] = "whatsapp:other"
                envelope["source_event_id"] = "other"
                return FakeCore().submit(envelope)

            self.assertEqual(spool.drain(mutate, timeout=1), 0)
            self.assertEqual(path.read_bytes(), original)
            self.assertIn("identity/hash mismatch", spool.status()["last_error"])

    def test_timed_startup_failure_releases_descriptor_and_operation(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            spool.append(env())
            with mock.patch.object(
                threading.Thread, "start", side_effect=RuntimeError("start failed")
            ):
                with self.assertRaisesRegex(RuntimeError, "start failed"):
                    spool.drain(FakeCore().submit, timeout=1)
            self.assertTrue(spool.manager.join(0))
            with spool.manager.recovery():
                pass
            self.assertEqual(spool.drain(FakeCore().submit, timeout=1), 1)

    def test_timed_call_can_release_caller_outer_lease_without_detaching_worker(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            spool.append(env())
            finish = threading.Event()

            def submit(envelope):
                finish.wait(3)
                return FakeCore().submit(envelope)

            try:
                with spool.manager.writer() as token:
                    self.assertEqual(spool.drain(submit, timeout=0.01, token=token), 0)
                self.assertFalse(spool.manager.join(0))
                from adapters.spool import SpoolBusy

                with self.assertRaises(SpoolBusy):
                    with spool.manager.recovery():
                        pass
            finally:
                finish.set()
                self.assertTrue(spool.manager.join(3))
            self.assertEqual(spool.status()["queued"], 0)
            with spool.manager.recovery():
                pass

    def test_timeout_is_per_callback_and_limit_is_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            for index in range(4):
                spool.append(env(str(index)))
            core = FakeCore()

            def submit(envelope):
                time.sleep(0.03)
                return core.submit(envelope)

            self.assertEqual(spool.drain(submit, timeout=0.1, limit=3), 3)
            self.assertEqual(spool.status()["queued"], 1)
            self.assertEqual(len(core.calls), 3)
            self.assertEqual(spool.drain(submit, timeout=0.1), 1)
