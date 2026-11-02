import errno
import importlib.util
import os
import stat
import shutil
import tempfile
import time
import unittest
import json
import subprocess
import sys
import threading
from pathlib import Path
from unittest import mock

from assisthub_core import contracts as c
from adapters.spool import FileSpool, SpoolFull

NOW = "2026-09-22T08:00:00+00:00"


def env(source_event_id="m1", text="hello"):
    return c.make_envelope("whatsapp", source_event_id, "message", {"t": text}, NOW)


class FakeCore:
    """Stand-in for Lane A's ingest(envelope) -> receipt, built only against
    the frozen receipt contract (RECEIPT_FIELDS / RECEIPT_STATUSES)."""

    def __init__(self):
        self.calls = []
        self.committed = {}  # idempotency_key -> content_hash
        self.fail_next = 0
        self.reject_keys = set()

    def submit(self, envelope):
        self.calls.append(envelope)
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("core_unavailable")
        key = envelope["idempotency_key"]
        if key in self.reject_keys:
            return c.validate_receipt({
                "receipt_id": None, "idempotency_key": key, "status": "rejected",
                "content_hash": envelope["content_hash"], "recorded_at": NOW, "detail": "bad payload",
            })
        if key in self.committed:
            status = "duplicate" if self.committed[key] == envelope["content_hash"] else "conflict"
        else:
            status = "accepted"
        self.committed[key] = envelope["content_hash"]
        return c.validate_receipt({
            "receipt_id": "r-%s" % key, "idempotency_key": key, "status": status,
            "content_hash": envelope["content_hash"], "recorded_at": NOW, "detail": None,
        })


class SpoolTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="litpipe-spool-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.spool = FileSpool(self.root, "whatsapp")
        self.core = FakeCore()

    def test_append_then_drain_accepts(self):
        self.spool.append(env("m1"))
        self.spool.append(env("m2"))
        drained = self.spool.drain(self.core.submit)
        self.assertEqual(drained, 2)
        self.assertEqual(self.spool.status()["queued"], 0)
        self.assertEqual([e["source_event_id"] for e in self.core.calls], ["m1", "m2"])

    def test_replay_after_fake_core_outage_retains_files_then_drains(self):
        self.spool.append(env("m1"))
        self.spool.append(env("m2"))
        self.core.fail_next = 1  # first submit call raises; drain must stop, keep both files
        drained = self.spool.drain(self.core.submit)
        self.assertEqual(drained, 0)
        self.assertEqual(self.spool.status()["queued"], 2)
        self.assertIn("core_unavailable", self.spool.status()["last_error"])
        # Core recovers; second drain call submits both oldest-first.
        drained2 = self.spool.drain(self.core.submit)
        self.assertEqual(drained2, 2)
        self.assertEqual(self.spool.status()["queued"], 0)

    def test_duplicate_receipt_releases_file(self):
        e = env("m1")
        self.spool.append(e)
        self.spool.drain(self.core.submit)
        self.assertEqual(self.spool.status()["queued"], 0)
        # Re-append the identical envelope (as if collector retried); Core
        # reports 'duplicate' and the spool must still release the file.
        self.spool.append(e)
        drained = self.spool.drain(self.core.submit)
        self.assertEqual(drained, 1)
        self.assertEqual(self.spool.status()["queued"], 0)

    def test_rejected_moves_to_dead_letter(self):
        e = env("bad")
        self.core.reject_keys.add(e["idempotency_key"])
        self.spool.append(e)
        drained = self.spool.drain(self.core.submit)
        self.assertEqual(drained, 1)
        status = self.spool.status()
        self.assertEqual(status["queued"], 0)
        self.assertEqual(status["dead_letter"], 1)

    def test_successful_retry_clears_last_error_but_later_failure_is_retained(self):
        self.spool.append(env("first"))
        self.spool.append(env("second"))
        self.core.fail_next = 1
        self.assertEqual(self.spool.drain(self.core.submit), 0)
        self.assertEqual(self.spool.status()["last_error"], "core_unavailable")
        self.assertEqual(self.spool.drain(self.core.submit, limit=1), 1)
        self.assertIsNone(self.spool.status()["last_error"])
        self.core.fail_next = 1
        self.assertEqual(self.spool.drain(self.core.submit), 0)
        self.assertEqual(self.spool.status()["last_error"], "core_unavailable")
        self.assertEqual(self.spool.drain(self.core.submit), 1)
        self.assertIsNone(self.spool.status()["last_error"])
        self.assertEqual(self.spool.drain(self.core.submit), 0)
        self.assertIsNone(self.spool.status()["last_error"])

    def test_spool_full_is_reported_not_silently_dropped(self):
        small = FileSpool(Path(self.root) / "limited", "whatsapp", max_files=2)
        small.append(env("a"))
        small.append(env("b"))
        with self.assertRaises(SpoolFull):
            small.append(env("c"))
        # The third envelope was never written: still exactly 2 queued.
        self.assertEqual(small.status()["queued"], 2)

    def test_crash_between_write_and_rename_leaves_no_half_file_visible(self):
        # Simulate a process that died after writing the temp file but before
        # the atomic rename: a stray .tmp file sits in the spool directory.
        stray = os.path.join(self.spool.dir, "00000000000000000000-000000.tmp")
        with open(stray, "w") as f:
            f.write("{incomplete")
        self.spool.append(env("m1"))
        status = self.spool.status()
        self.assertEqual(status["queued"], 1)  # stray .tmp not counted
        drained = self.spool.drain(self.core.submit)
        self.assertEqual(drained, 1)
        self.assertTrue(os.path.exists(stray))  # stray file untouched, not treated as an envelope

    def test_oldest_first_order_is_stable(self):
        for i in range(5):
            self.spool.append(env("m%d" % i))
        self.spool.drain(self.core.submit)
        self.assertEqual([e["source_event_id"] for e in self.core.calls],
                          ["m%d" % i for i in range(5)])

    def test_status_reports_oldest_age_and_last_error(self):
        self.spool.append(env("m1"))
        status = self.spool.status()
        self.assertIsNone(status["last_error"])
        self.assertGreaterEqual(status["oldest_age_s"], 0)
        self.core.fail_next = 1
        self.spool.drain(self.core.submit)
        self.assertIsNotNone(self.spool.status()["last_error"])


if __name__ == "__main__":
    unittest.main()


class SpoolFileModeTest(unittest.TestCase):
    def test_hardened_mkdir_allows_both_python_writers_and_drain(self):
        repo = Path(__file__).resolve().parents[2]
        spec = importlib.util.spec_from_file_location(
            "hardened_lean_spool", repo / "attendance/extractor/attendance/lean_spool.py")
        standalone = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(standalone)
        mkdir = os.mkdir

        def hardened_mkdir(path, mode=0o777, *, dir_fd=None):
            if mode & 0o6000:
                raise PermissionError(errno.EPERM, "RestrictSUIDSGID", path)
            return mkdir(path, mode, dir_fd=dir_fd)

        for writer in ("adapter", "standalone"):
            for existing in (False, True):
                with self.subTest(writer=writer, existing=existing), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp) / "parent" / "spool"
                    if existing:
                        root.mkdir(parents=True)
                        root.chmod(0o710)
                        before = root.stat()
                    old_umask = os.umask(0o027)
                    try:
                        with mock.patch.object(os, "mkdir", side_effect=hardened_mkdir) as calls:
                            envelope = env("hardened")
                            if writer == "standalone":
                                standalone.append_envelope(root, "whatsapp", envelope)
                                spool = FileSpool(root, "whatsapp")
                            else:
                                spool = FileSpool(root, "whatsapp")
                                spool.append(envelope)
                            core = FakeCore()
                            self.assertEqual(spool.drain(core.submit), 1)
                            self.assertEqual(spool.status()["queued"], 0)
                            self.assertEqual(core.calls, [envelope])
                            self.assertGreater(calls.call_count, 0)
                        after = root.stat()
                        self.assertEqual(stat.S_IMODE(after.st_mode),
                                         stat.S_IMODE(before.st_mode) if existing else 0o750)
                        if existing:
                            self.assertEqual(after.st_gid, before.st_gid)
                    finally:
                        os.umask(old_umask)

    def test_spool_files_are_group_readable_for_the_drain(self):
        import stat, tempfile
        from adapters.spool.spool import FileSpool
        from assisthub_core.contracts import make_envelope
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as root:
                sp = FileSpool(root, "manual")
                sp.append(make_envelope("manual", "m1", "note", {"t": 1}, "2026-09-22T08:00:00+00:00"))
                f = next(p for p in sp.dir.iterdir() if p.is_file())
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o640)
        finally:
            os.umask(old)


class SpoolRecoveryFenceTest(unittest.TestCase):
    def test_filename_allocation_and_pending_usage_payload_are_unchanged(self):
        import itertools
        import adapters.spool.spool as module
        envelope = c.make_envelope("whatsapp", "pending", "message", {
            "pending_usage": {"attempt_id": "a1", "cost": None, "status": "unknown"},
        }, NOW)
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            with mock.patch.object(module.time, "time_ns", return_value=123456789), \
                    mock.patch.object(module, "_counter", itertools.count(17)):
                paths = [spool.append(envelope), spool.append(envelope)]
            self.assertEqual([p.name for p in paths], ["00000000000123456789-000017.json",
                                                      "00000000000123456789-000018.json"])
            for _ in range(2):
                with spool.manager.recovery():
                    for path in paths:
                        self.assertEqual(path.read_bytes(), c.canonical_json(envelope).encode())
            core = FakeCore()
            self.assertEqual(spool.drain(core.submit), 2)
            self.assertEqual(core.calls, [envelope, envelope])
            self.assertIsNone(core.calls[0]["payload"]["pending_usage"]["cost"])

    def test_symlink_queue_entry_is_not_submitted(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            external = Path(root) / "external"
            external.write_text(c.canonical_json(env()))
            link = spool.dir / "00000000000000000000-000000.json"
            link.symlink_to(external)
            core = FakeCore()
            self.assertEqual(spool.drain(core.submit), 0)
            self.assertEqual(core.calls, [])
            self.assertTrue(link.is_symlink())
            self.assertTrue(external.exists())

    def test_no_process_global_hooks_on_import_or_operation(self):
        script = '''
from concurrent.futures import ThreadPoolExecutor
import random, signal, os, tempfile
before = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
fork = os.fork
def forbidden(*a, **kw):
    raise AssertionError("library registered a fork hook")
os.register_at_fork = forbidden
from adapters.spool import FileSpool
with tempfile.TemporaryDirectory() as root:
    FileSpool(root, "whatsapp")
assert os.fork is fork
assert before == {s: signal.getsignal(s) for s in before}
'''
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(hasattr(os, "fork"), "POSIX fork probe")
    def test_inherited_active_token_refused_without_unlocking_parent(self):
        import adapters.spool as api
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            with spool.manager.writer() as token:
                pid = os.fork()  # deliberate violation, child must fail closed
                if pid == 0:
                    try:
                        spool.append(env(), token=token)
                    except api.InvalidLockToken:
                        os._exit(0)
                    except BaseException:
                        os._exit(2)
                    os._exit(3)
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 0)
                probe = subprocess.run([sys.executable, "-c", '''
import sys
from adapters.spool import spool_manager, SpoolBusy
try:
    with spool_manager(sys.argv[1]).recovery():
        pass
except SpoolBusy:
    sys.exit(0)
sys.exit(1)
''', root], capture_output=True, timeout=10)
                self.assertEqual(probe.returncode, 0, probe.stderr)
                spool.append(env(), token=token)
            with spool.manager.recovery():
                self.assertEqual(spool.status()["queued"], 1)

    def test_shared_fence_and_node_copy_do_not_diverge(self):
        repo = Path(__file__).resolve().parents[2]
        source = (repo / "adapters/spool/spool.py").read_text()
        copy = (repo / "attendance/extractor/attendance/lean_spool.py").read_text()
        def shared(text):
            return text.split("# BEGIN SHARED STDLIB SPOOL FENCE", 1)[1].split("# END SHARED STDLIB SPOOL FENCE", 1)[0]
        self.assertEqual(shared(source), shared(copy))
        authoritative = (repo / "adapters/spool-node/spool.mjs").read_bytes()
        copied = (repo / "attendance/moodle/lean_spool.mjs").read_bytes()
        self.assertEqual(authoritative, copied[copied.index(b"// Node equivalent of adapters/spool/spool.py"):])

    def test_frozen_hash_fixture_without_regeneration(self):
        fixture = Path(__file__).resolve().parents[1] / "spool-node/fixtures/hash_fixture.json"
        cases = json.loads(fixture.read_bytes())
        self.assertEqual(len(cases), 8)
        for case in cases:
            self.assertEqual(c.content_hash(case["payload"]), case["expected_hash"])

    def test_unknown_close_poison_is_not_retried_or_reported_drained(self):
        import adapters.spool as api
        import adapters.spool.spool as module
        with tempfile.TemporaryDirectory() as root:
            manager = api.spool_manager(root)
            close = os.close
            attempts = []
            def uncertain(fd):
                attempts.append(fd)
                close(fd)
                raise OSError("injected close outcome unknown")
            with mock.patch.object(module.os, "close", uncertain):
                with self.assertRaises(api.LockCleanupError):
                    with manager.writer():
                        pass
            self.assertEqual(len(attempts), 1)
            for action in (lambda: manager.join(0), lambda: FileSpool(root, "whatsapp")):
                with self.assertRaises(api.LockCleanupError):
                    action()
            self.assertEqual(len(attempts), 1)

    def test_tokens_bound_to_thread_root_identity_and_lifetime(self):
        import adapters.spool as api
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as other:
            spool, other_spool = FileSpool(root, "whatsapp"), FileSpool(other, "whatsapp")
            with spool.manager.writer() as token:
                for bad in (True, object(), {}, []):
                    with self.assertRaises(api.InvalidLockToken):
                        spool.append(env(), token=bad)
                with self.assertRaises(api.InvalidLockToken):
                    other_spool.append(env(), token=token)
                errors = []
                def append():
                    try:
                        spool.append(env(), token=token)
                    except BaseException as exc:
                        errors.append(exc)
                thread = threading.Thread(target=append)
                thread.start()
                thread.join(5)
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], api.InvalidLockToken)
            with self.assertRaises(api.InvalidLockToken):
                spool.append(env(), token=token)
            self.assertEqual(spool.status()["queued"], 0)

    def test_crash_after_core_commit_replays_duplicate_without_second_commit(self):
        # Real abrupt process exit at the uncertain receipt boundary. The Core
        # port is a durable synthetic ledger, not a production service.
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            queued = spool.append(env())
            original, name = queued.read_bytes(), queued.name
            script = '''
import json, os, sys
from pathlib import Path
from adapters.spool import FileSpool
root = Path(sys.argv[1])
def submit(e):
    with (root / "fake-core-ledger").open("w") as f:
        json.dump({e["idempotency_key"]: e["content_hash"]}, f)
        f.flush()
        os.fsync(f.fileno())
    os._exit(73)
FileSpool(root, "whatsapp").drain(submit)
'''
            crashed = subprocess.run([sys.executable, "-c", script, root], capture_output=True, timeout=10)
            self.assertEqual(crashed.returncode, 73, crashed.stderr)
            for _ in range(2):
                with spool.manager.recovery():
                    self.assertEqual(queued.read_bytes(), original)
                    self.assertEqual(queued.name, name)
            core = FakeCore()
            core.committed.update(json.loads((Path(root) / "fake-core-ledger").read_text()))
            receipts = []
            def retry(e):
                receipt = core.submit(e)
                receipts.append(receipt)
                return receipt
            self.assertEqual(spool.drain(retry), 1)
            self.assertEqual(spool.drain(retry), 0)
            self.assertEqual(len(core.calls), 1)
            self.assertEqual(len(core.committed), 1)
            self.assertEqual(receipts, [{"receipt_id": "r-whatsapp:m1", "idempotency_key": "whatsapp:m1",
                                        "status": "duplicate", "content_hash": env()["content_hash"],
                                        "recorded_at": NOW, "detail": None}])

    def test_real_crash_before_rename_preserves_unknown_temp(self):
        with tempfile.TemporaryDirectory() as root:
            script = '''
import os, sys
from adapters.spool import FileSpool
from assisthub_core.contracts import make_envelope
spool = FileSpool(sys.argv[1], "whatsapp")
os.rename = lambda *a, **kw: os._exit(74)
spool.append(make_envelope("whatsapp", "lost", "message", {"t": "hello"}, "2026-09-22T08:00:00+00:00"))
'''
            crashed = subprocess.run([sys.executable, "-c", script, root], capture_output=True, timeout=10)
            self.assertEqual(crashed.returncode, 74, crashed.stderr)
            spool = FileSpool(root, "whatsapp")
            tmp = list(spool.dir.glob("*.tmp"))
            self.assertEqual(len(tmp), 1)
            before = tmp[0].read_bytes()
            for _ in range(2):
                with spool.manager.recovery():
                    self.assertEqual(tmp[0].read_bytes(), before)
            core = FakeCore()
            self.assertEqual(spool.drain(core.submit), 0)
            self.assertEqual(core.calls, [])
            self.assertTrue(tmp[0].exists())

    def test_corrupt_envelope_tail_is_preserved_without_submission(self):
        damaged = dict(env("tail"), content_hash="sha256:" + "0" * 64)
        for data in (json.dumps(damaged).encode(), b'{"contract_version":', b'null', b'\xff'):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as root:
                spool = FileSpool(root, "whatsapp")
                first = spool.append(env("first"))
                tail = spool.append(env("tail"))
                tail.write_bytes(data)
                core = FakeCore()
                self.assertEqual(spool.drain(core.submit), 1)
                self.assertFalse(first.exists())
                self.assertEqual(tail.read_bytes(), data)
                self.assertEqual(len(core.calls), 1)
                self.assertIn("unreadable", spool.status()["last_error"])

    def test_invalid_or_unbound_receipt_never_releases(self):
        for change in ({"idempotency_key": "other:key"}, {"content_hash": "sha256:wrong"},
                       {"receipt_id": None}, {"status": "unknown"}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as root:
                spool = FileSpool(root, "whatsapp")
                queued = spool.append(env())
                core = FakeCore()
                receipt = dict(core.submit(env()), **change)
                self.assertEqual(spool.drain(lambda _: receipt), 0)
                self.assertTrue(queued.exists())
                self.assertIsNotNone(spool.status()["last_error"])
        for receipt in (None, [], {"status": "accepted"}):
            with self.subTest(receipt=receipt), tempfile.TemporaryDirectory() as root:
                spool = FileSpool(root, "whatsapp")
                queued = spool.append(env())
                self.assertEqual(spool.drain(lambda _: receipt), 0)
                self.assertTrue(queued.exists())

    def test_concurrent_drainer_refused_before_second_submit(self):
        import adapters.spool as api
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            spool.append(env())
            admitted, finish = threading.Event(), threading.Event()
            core, errors = FakeCore(), []
            def submit(e):
                admitted.set()
                self.assertTrue(finish.wait(5))
                return core.submit(e)
            def drain():
                try:
                    spool.drain(submit)
                except BaseException as exc:
                    errors.append(exc)
            thread = threading.Thread(target=drain)
            thread.start()
            try:
                self.assertTrue(admitted.wait(5))
                with self.assertRaises(api.SpoolBusy):
                    spool.drain(core.submit)
                self.assertEqual(core.calls, [])
            finally:
                finish.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len(core.calls), 1)

    def test_stop_drains_current_receipt_and_retains_next_entry(self):
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            first, second = spool.append(env("one")), spool.append(env("two"))
            entered, finish = threading.Event(), threading.Event()
            core, result = FakeCore(), []
            def submit(e):
                entered.set()
                if not finish.wait(5):
                    raise RuntimeError("test timeout")
                return core.submit(e)
            thread = threading.Thread(target=lambda: result.append(spool.drain(submit)))
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                spool.manager.stop()
                self.assertFalse(spool.manager.join(0))
            finally:
                finish.set()
                thread.join(5)
            self.assertEqual(result, [1])
            self.assertTrue(spool.manager.join(0))
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())

    def test_outer_lease_survives_join_and_released_token_is_fenced(self):
        import adapters.spool as api
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            manager = spool.manager
            with manager.writer() as token:
                manager.stop()
                spool.append(env(), token=token)  # admitted host scope can finish
                self.assertTrue(manager.join(0))
                # Another module/process cannot recover while the host owns SH.
                errors = []
                def recover():
                    try:
                        with manager.recovery():
                            pass
                    except BaseException as exc:
                        errors.append(exc)
                thread = threading.Thread(target=recover)
                thread.start()
                thread.join(5)
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], api.SpoolBusy)
            with self.assertRaises(api.InvalidLockToken):
                spool.append(env("late"), token=token)
            for _ in range(2):
                with manager.recovery():
                    self.assertEqual(spool.status()["queued"], 1)

    def test_real_recovery_lock_refuses_append_without_business_changes(self):
        import fcntl
        from pathlib import Path
        import adapters.spool as api
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            with open(Path(root) / ".spool.lock", "a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                before = sorted(p.name for p in spool.dir.rglob("*"))
                with self.assertRaises(getattr(api, "SpoolBusy", RuntimeError)):
                    spool.append(env())
                self.assertEqual(sorted(p.name for p in spool.dir.rglob("*")), before)

    def test_stop_closes_admission_and_join_does_not_reopen(self):
        import adapters.spool as api
        with tempfile.TemporaryDirectory() as root:
            spool = FileSpool(root, "whatsapp")
            manager = api.spool_manager(root)
            manager.stop()
            self.assertTrue(manager.join(0))
            with self.assertRaises(api.SpoolStopped):
                spool.append(env())
            with self.assertRaises(api.SpoolStopped):
                FileSpool(root, "new-source")


class SpoolRecoveryInteropTest(unittest.TestCase):
    """Real Python/Node processes and kernel locks; synthetic envelopes/Core."""

    def run_node(self, script, *args, expected=0):
        node = os.environ.get("SPOOL_NODE_BINARY") or shutil.which("node")
        self.assertIsNotNone(node, "node executable required for spool interoperability")
        result = subprocess.run([node, "--input-type=module", "-e", script, *map(str, args)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout

    @property
    def modules(self):
        repo = Path(__file__).resolve().parents[2]
        return [repo / "adapters/spool-node/spool.mjs", repo / "attendance/moodle/lean_spool.mjs"]

    def test_python_write_node_read_recovery_bytes_sequence_and_receipt(self):
        for module in self.modules:
            with self.subTest(module=str(module)), tempfile.TemporaryDirectory() as root:
                spool = FileSpool(root, "whatsapp")
                paths = [spool.append(env(str(i), "恢复 中文 🚀")) for i in range(2)]
                before = {p.name: p.read_bytes() for p in paths}
                script = '''
import fs from "node:fs/promises";
import path from "node:path";
const api = await import(process.argv[1]);
const root = process.argv[2];
const manager = api.spoolManager(root);
let rows;
for (let i = 0; i < 2; i++) {
  await manager.withRecovery(async () => {
    rows = [];
    for (const name of (await fs.readdir(path.join(root, "whatsapp"))).filter(n => n.endsWith(".json")).sort()) {
      const raw = await fs.readFile(path.join(root, "whatsapp", name), "utf8");
      const envelope = JSON.parse(raw);
      if (raw !== api.canonicalJson(envelope) || envelope.content_hash !== api.contentHash(envelope.payload)) throw Error("hash/byte drift");
      rows.push({name, raw, envelope});
    }
  });
}
console.log(JSON.stringify(rows));
'''
                rows = json.loads(self.run_node(script, module.as_uri(), root))
                self.assertEqual([r["name"] for r in rows], [p.name for p in paths])
                for row, p in zip(rows, paths):
                    self.assertEqual(row["raw"].encode(), before[p.name])
                    self.assertEqual(row["envelope"]["content_hash"], env("0", "恢复 中文 🚀")["content_hash"])
                core, receipts = FakeCore(), []
                def submit(e):
                    receipt = core.submit(e)
                    receipts.append(receipt)
                    return receipt
                self.assertEqual(spool.drain(submit), 2)
                self.assertEqual([r["idempotency_key"] for r in receipts], ["whatsapp:0", "whatsapp:1"])
                self.assertEqual([r["status"] for r in receipts], ["accepted", "accepted"])
                self.assertEqual(spool.drain(submit), 0)

    def test_node_crash_python_read_recovery_and_both_fence_directions(self):
        import adapters.spool as api
        for module in self.modules:
            with self.subTest(module=str(module)), tempfile.TemporaryDirectory() as root:
                script = '''
const api = await import(process.argv[1]);
const root = process.argv[2];
await api.spoolManager(root).withWriter(async () => {
  for (let i = 0; i < 2; i++) await api.appendEnvelope(root, "whatsapp", api.makeEnvelope({source: "whatsapp",
    sourceEventId: String(i), kind: "message", payload: {t: "恢复 中文 🚀"}, observedAt: "2026-09-22T08:00:00+00:00"}));
  process.exit(75); // real process exit with an outer writer still held
});
'''
                self.run_node(script, module.as_uri(), root, expected=75)
                spool = FileSpool(root, "whatsapp")
                paths = spool._envelope_files()
                before = {p.name: p.read_bytes() for p in paths}
                self.assertEqual(len(before), 2)
                for _ in range(2):
                    with spool.manager.recovery():
                        for i, p in enumerate(paths):
                            self.assertEqual(p.read_bytes(), before[p.name])
                            self.assertEqual(p.read_bytes(), c.canonical_json(env(str(i), "恢复 中文 🚀")).encode())
                        refused = '''
const api = await import(process.argv[1]);
const manager = api.spoolManager(process.argv[2]);
try { await manager.withWriter(() => {}); process.exit(2); }
catch (e) { if (!(e instanceof api.SpoolBusy)) throw e; }
'''
                        self.run_node(refused, module.as_uri(), root)
                # Conversely a Python SH lease must reject Node EX recovery.
                with spool.manager.writer():
                    self.run_node('''
const api = await import(process.argv[1]);
try { await api.spoolManager(process.argv[2]).withRecovery(() => {}); process.exit(2); }
catch (e) { if (!(e instanceof api.SpoolBusy)) throw e; }
''', module.as_uri(), root)
                core, receipts = FakeCore(), []
                def submit(e):
                    receipt = core.submit(e)
                    receipts.append(receipt)
                    return receipt
                self.assertEqual(spool.drain(submit), 2)
                self.assertEqual([r["idempotency_key"] for r in receipts], ["whatsapp:0", "whatsapp:1"])
                for receipt in receipts:
                    c.validate_receipt(receipt)
                    self.assertEqual(receipt["status"], "accepted")
                    self.assertEqual(receipt["content_hash"], env("0", "恢复 中文 🚀")["content_hash"])
                self.assertEqual(spool.drain(submit), 0)
