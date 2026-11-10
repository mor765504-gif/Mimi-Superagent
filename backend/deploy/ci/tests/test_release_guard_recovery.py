"""F2/F3/F6 regressions using real guard functions and synthetic service effects."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from deploy.ci import release_guard as guard
from deploy.ci.tests.test_release_guard import sample_approval, sample_policy

# Run these same assertions against the saved pre-repair implementation.
if os.environ.get("RELEASE_GUARD_BASELINE"):
    spec = importlib.util.spec_from_file_location("baseline_guard", os.environ["RELEASE_GUARD_BASELINE"])
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.policy = sample_policy(self.temp.name)
        self.approval = dict(sample_approval(), actions=["activate"])
        self.service = self.root / "opt/core"
        self.old = self.service / "releases" / ("1" * 40)
        self.new = self.service / "releases" / self.approval["commit_sha"]
        self.older = self.service / "releases" / ("0" * 40)
        for release in (self.old, self.new, self.older):
            release.mkdir(parents=True)
        self.current = self.service / "current"
        self.current.symlink_to(self.old)
        self.previous = self.service / "previous"
        self.previous.write_text(str(self.older))
        self.calls = []

    def run_action(self, runner, actions=None):
        approval = dict(self.approval, actions=actions or ["activate"])
        return guard.execute_release_action(approval, self.policy, dry_run=False,
                                            systemctl_runner=runner, now=1700000000)

    def success(self, args):
        self.calls.append(args)
        return 0, "active"

    def fail(self, args):
        self.calls.append(args)
        self.assertEqual(self.current.resolve(), self.new)
        self.assertEqual(self.previous.read_text(), str(self.older))
        return 1, "injected failure"

    def test_failed_activation_retry_then_rollback(self):
        with self.assertRaises(RuntimeError):
            self.run_action(self.fail)
        self.assertEqual(self.current.resolve(), self.old)
        self.assertEqual(self.previous.read_text(), str(self.older))
        self.run_action(self.success)
        self.assertEqual(self.previous.read_text(), str(self.old))
        self.run_action(self.success, ["rollback"])
        self.assertEqual(self.current.resolve(), self.old)

    def test_failed_first_activation_restores_absent_pointer(self):
        self.current.unlink()
        with self.assertRaises(RuntimeError):
            self.run_action(self.fail)
        self.assertFalse(self.current.exists())
        self.assertFalse(self.current.is_symlink())
        self.assertEqual(self.previous.read_text(), str(self.older))

    def test_unknown_runner_exception_restores_relative_pointer(self):
        self.current.unlink()
        self.current.symlink_to("releases/" + self.old.name)
        def unknown(args):
            raise TimeoutError("restart may have happened")
        with self.assertRaises(TimeoutError):
            self.run_action(unknown)
        self.assertEqual(os.readlink(self.current), "releases/" + self.old.name)
        self.assertEqual(self.previous.read_text(), str(self.older))

    def test_failed_rollback_preserves_current_and_previous(self):
        with self.assertRaises(RuntimeError):
            self.run_action(lambda args: (1, "rollback failed"), ["rollback"])
        self.assertEqual(self.current.resolve(), self.old)
        self.assertEqual(self.previous.read_text(), str(self.older))

    def test_same_current_activation_preserves_rollback_target(self):
        self.current.unlink()
        self.current.symlink_to(self.new)
        self.run_action(self.success)
        self.assertEqual(self.previous.read_text(), str(self.older))

    def test_late_restart_keeps_previous_until_success(self):
        def late(args):
            self.assertEqual(self.current.resolve(), self.new)
            self.assertEqual(self.previous.read_text(), str(self.older))
            return self.success(args)
        self.run_action(late)
        self.assertEqual(self.previous.read_text(), str(self.old))

    def process(self, runner, approval=None):
        policy_path = self.root / "policy.json"
        approval_path = self.root / "approval.json"
        policy_path.write_text(json.dumps(self.policy))
        approval_path.write_text(json.dumps(approval or self.approval))
        # Only signature transport is stubbed. No operator signing key is read.
        with patch.object(guard, "verify_release_signature", return_value=True):
            return guard.process_release_guard(str(policy_path), str(approval_path),
                signature_input=b"fixture", dry_run=False, now=1700000000,
                systemctl_runner=runner)

    def record(self):
        return json.loads((self.root / "state/nonces" / (self.approval["nonce"] + ".json")).read_text())

    def test_process_unknown_effect_retains_nonce_and_blocks_other_nonce(self):
        effects = []
        def unknown(args):
            effects.append(str(self.current.resolve()))
            raise TimeoutError("response lost after effect")
        with self.assertRaises(TimeoutError):
            self.process(unknown)
        record = self.record()
        self.assertEqual(record["status"], "RECONCILE_REQUIRED")
        self.assertTrue(record["attempt_id"])
        self.assertEqual(record["execution"]["pending"]["action"], "activate")
        self.assertIn("response lost", record["error"])
        self.assertEqual(record["execution"]["pending"]["original_current"], str(self.old))
        self.assertEqual(record["execution"]["pending"]["original_previous"], str(self.older))
        with patch.object(guard.time, "time", return_value=9999999999):
            with self.assertRaises(RuntimeError):
                self.process(unknown)
            with self.assertRaises(RuntimeError):
                self.process(unknown, dict(self.approval, nonce="different-nonce-123"))
        self.assertEqual(len(effects), 1)
        self.assertEqual(self.record(), record)
        self.assertEqual(self.current.resolve(), self.old)

    def test_partial_multiservice_receipt_keeps_success_and_pending(self):
        lean = self.root / "opt/lean"
        (lean / "releases" / self.new.name).mkdir(parents=True)
        (lean / "releases" / self.old.name).mkdir()
        (lean / "current").symlink_to(lean / "releases" / self.old.name)
        def mixed(args):
            return (1, "lean failure") if "lean" in args[1] else (0, "active")
        with self.assertRaises(RuntimeError):
            self.process(mixed, dict(self.approval, service_ids=["assisthub-core", "assisthub-lean"]))
        record = self.record()
        self.assertEqual(record["execution"]["services"]["assisthub-core"]["steps"][0]["status"], "ACTIVATED")
        pending = record["execution"]["pending"]
        self.assertEqual(pending["service_id"], "assisthub-lean")
        self.assertEqual(pending["action"], "activate")
        self.assertEqual(Path(pending["original_current"]).name, self.old.name)
        self.assertEqual(self.current.resolve(), self.new)
        self.assertEqual((lean / "current").resolve().name, self.old.name)

    def test_install_then_activation_failure_retains_installed_step(self):
        artifact = self.root / "fixture.zip"
        with zipfile.ZipFile(artifact, "w") as archive:
            archive.writestr("server.txt", b"fixture")
        approval = dict(self.approval, actions=["install", "activate"],
                        artifact_sha256=hashlib.sha256(artifact.read_bytes()).hexdigest())
        policy_path = self.root / "policy.json"
        approval_path = self.root / "approval.json"
        policy_path.write_text(json.dumps(self.policy))
        approval_path.write_text(json.dumps(approval))
        with patch.object(guard, "verify_release_signature", return_value=True):
            with self.assertRaises(RuntimeError):
                guard.process_release_guard(str(policy_path), str(approval_path),
                    signature_input=b"fixture", artifact_path=str(artifact),
                    dry_run=False, now=1700000000, systemctl_runner=self.fail)
        record = self.record()
        self.assertEqual(record["execution"]["services"]["assisthub-core"]["steps"][0]["status"], "INSTALLED")
        self.assertEqual(record["execution"]["pending"]["action"], "activate")
        self.assertEqual((self.new / "server.txt").read_bytes(), b"fixture")
        self.assertEqual(self.current.resolve(), self.old)

    def test_process_completed_race_returns_receipt_without_second_effect(self):
        first = self.process(self.success)
        with patch.object(guard.NonceStore, "lookup", return_value=None):
            second = self.process(self.success)
        self.assertEqual(second["status"], "IDEMPOTENT_RECEIPT")
        self.assertEqual(second["cached"], first["receipt"])
        self.assertEqual(len(self.calls), 1)

    def test_process_finalization_failure_does_not_repeat_effect(self):
        with patch.object(guard.NonceStore, "finalize", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                self.process(self.success)
        record = self.record()
        self.assertEqual(record["status"], "RECONCILE_REQUIRED")
        self.assertEqual(record["execution"]["services"]["assisthub-core"]["steps"][0]["status"], "ACTIVATED")
        with self.assertRaises(RuntimeError):
            self.process(self.success)
        self.assertEqual(len(self.calls), 1)

    def test_live_process_runner_after_ttl_finishes_without_overlap(self):
        entered = threading.Event()
        finish = threading.Event()
        receipts = []
        errors = []
        def slow_runner(args):
            self.calls.append(args)
            entered.set()
            if not finish.wait(timeout=5):
                raise TimeoutError("test synchronization")
            return 0, "active"
        def run():
            try:
                receipts.append(self.process(slow_runner))
            except BaseException as exc:
                errors.append(exc)
        thread = threading.Thread(target=run)
        thread.start()
        try:
            self.assertTrue(entered.wait(timeout=3))
            record = self.record()
            store = guard.NonceStore(self.policy["state_dir"])
            with patch.object(guard.time, "time", return_value=record["reserved_at"] + 301):
                with self.assertRaises(RuntimeError):
                    store.reserve(self.approval["nonce"], record["payload_hash"], self.approval)
                with self.assertRaises(RuntimeError):
                    store.reserve("other-live-nonce", "new-hash", self.approval)
            self.assertEqual(self.previous.read_text(), str(self.older))
        finally:
            finish.set()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(receipts[0]["receipt"]["attempt_id"], record["attempt_id"])
        self.assertEqual(self.previous.read_text(), str(self.old))


class NonceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = guard.NonceStore(self.temp.name)
        self.payload = sample_approval()
        self.nonce = self.payload["nonce"]

    def test_stale_owner_cannot_be_reclaimed_and_can_finish_late(self):
        with patch.object(guard.time, "time", return_value=1000):
            self.store.reserve(self.nonce, "hash", self.payload)
        original = Path(self.store._nonce_file(self.nonce)).read_bytes()
        contender = guard.NonceStore(self.temp.name)
        with patch.object(guard.time, "time", return_value=1301):
            with self.assertRaises(RuntimeError):
                contender.lookup(self.nonce, "hash")
            with self.assertRaises(RuntimeError):
                contender.reserve(self.nonce, "hash", self.payload)
            self.assertEqual(Path(self.store._nonce_file(self.nonce)).read_bytes(), original)
            receipt = self.store.finalize(self.nonce, "hash", self.payload, {"late": True})
        self.assertEqual(receipt["reserved_at"], 1000)
        self.assertEqual(receipt["attempt_id"], json.loads(original)["attempt_id"])
        self.assertEqual(contender.lookup(self.nonce, "hash"), receipt)

    def test_second_owner_cannot_finalize_or_release(self):
        self.store.reserve(self.nonce, "hash", self.payload)
        contender = guard.NonceStore(self.temp.name)
        with self.assertRaises(RuntimeError):
            contender.finalize(self.nonce, "hash", self.payload, {})
        with self.assertRaises(RuntimeError):
            contender.release(self.nonce, "intruder")

    def test_legacy_stale_nonce_requires_reconciliation(self):
        record = {"payload_hash": "hash", "status": "IN_PROGRESS", "reserved_at": 0}
        Path(self.store._nonce_file(self.nonce)).write_text(json.dumps(record))
        with self.assertRaises(RuntimeError):
            self.store.reserve(self.nonce, "hash", self.payload)

    def test_corrupt_nonce_is_preserved(self):
        path = Path(self.store._nonce_file(self.nonce))
        path.write_text("{")
        with self.assertRaises(RuntimeError):
            self.store.lookup(self.nonce, "hash")
        with self.assertRaises(RuntimeError):
            self.store.reserve(self.nonce, "hash", self.payload)
        self.assertEqual(path.read_text(), "{")

    def test_same_service_different_nonces_concurrent_admission(self):
        barrier = threading.Barrier(2)
        outcomes = []
        def compete(nonce):
            store = guard.NonceStore(self.temp.name)
            barrier.wait(timeout=3)
            try:
                store.reserve(nonce, "hash", self.payload)
                outcomes.append("reserved")
            except RuntimeError:
                outcomes.append("blocked")
        threads = [threading.Thread(target=compete, args=(f"nonce-{i:08}",)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(outcomes, ["reserved", "blocked"])

    def test_live_runner_after_ttl_blocks_admission_and_finishes_once(self):
        # A real waiting thread holds the simulated effect, with a fixture clock.
        self.store.reserve(self.nonce, "hash", self.payload)
        started = threading.Event()
        finish = threading.Event()
        results = []
        def slow_effect():
            started.set()
            if finish.wait(timeout=5):
                results.append(self.store.finalize(self.nonce, "hash", self.payload, {"effect": "done"}))
        thread = threading.Thread(target=slow_effect)
        thread.start()
        try:
            self.assertTrue(started.wait(timeout=2))
            with patch.object(guard.time, "time", return_value=9999999999):
                with self.assertRaises(RuntimeError):
                    guard.NonceStore(self.temp.name).reserve(self.nonce, "hash", self.payload)
        finally:
            finish.set()
            thread.join(timeout=5)
        self.assertEqual(len(results), 1)


class ArchiveModeTests(unittest.TestCase):
    def test_tar_and_zip_preserve_only_original_execution_bits(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            policy = sample_policy(temp)
            modes = [0o644, 0o755, 0o700, 0o654, 0o711, 0o6777, 0o7777, 0o666]
            for kind in ("tar", "zip"):
                artifact = root / ("artifact." + kind)
                if kind == "tar":
                    with tarfile.open(artifact, "w") as archive:
                        for mode in modes:
                            entry = tarfile.TarInfo(str(mode))
                            entry.size = 1
                            entry.mode = mode
                            archive.addfile(entry, io.BytesIO(b"x"))
                else:
                    with zipfile.ZipFile(artifact, "w") as archive:
                        for mode in modes:
                            entry = zipfile.ZipInfo(str(mode))
                            entry.create_system = 3
                            entry.external_attr = (0o100000 | mode) << 16
                            archive.writestr(entry, b"x")
                dest = root / kind
                guard.verify_and_unpack_artifact(str(artifact), hashlib.sha256(artifact.read_bytes()).hexdigest(), str(dest), policy)
                for mode in modes:
                    with self.subTest(kind=kind, mode=oct(mode)):
                        actual = (dest / str(mode)).stat().st_mode & 0o7777
                        self.assertEqual(actual, 0o644 | (mode & 0o111))
                        self.assertEqual(actual & 0o7022, 0)

    def test_tar_link_and_traversal_guards_remain(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, member_type in (("../escape", tarfile.REGTYPE), ("/escape", tarfile.REGTYPE), ("link", tarfile.SYMTYPE), ("hard", tarfile.LNKTYPE)):
                with self.subTest(name=name):
                    artifact = root / "bad.tar"
                    with tarfile.open(artifact, "w") as archive:
                        entry = tarfile.TarInfo(name)
                        entry.type = member_type
                        entry.linkname = "../outside"
                        archive.addfile(entry)
                    with self.assertRaises(ValueError):
                        guard.verify_and_unpack_artifact(str(artifact), hashlib.sha256(artifact.read_bytes()).hexdigest(), str(root / "dest"), sample_policy(temp))


if __name__ == "__main__":
    unittest.main()
