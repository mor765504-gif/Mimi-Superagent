"""Standalone writer's real local recovery fence; no DB/provider effects."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from adapters.spool import FileSpool, SpoolBusy, spool_manager
from assisthub_core import contracts

spec = importlib.util.spec_from_file_location("standalone_spool_under_test", Path(__file__).with_name("lean_spool.py"))
writer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(writer)

NOW = "2026-09-22T08:00:00+00:00"


class StandaloneSpoolRecoveryTest(unittest.TestCase):
    def envelope(self):
        return writer.make_envelope("attendance", "event", "attendance_code", {"t": "中文"}, NOW)

    def test_canonical_append_is_readable_by_adapter_and_receipt_released(self):
        with tempfile.TemporaryDirectory() as root:
            envelope = self.envelope()
            written = writer.append_envelope(root, "attendance", envelope)
            raw = written.read_bytes()
            self.assertEqual(raw, contracts.canonical_json(envelope).encode())
            self.assertRegex(written.name, r"^\d{20}-\d{6}\.json$")
            for _ in range(2):
                with spool_manager(root).recovery():
                    self.assertEqual(written.read_bytes(), raw)
            spool = FileSpool(root, "attendance")
            calls = []
            def submit(e):
                calls.append(e)
                return {"receipt_id": "r1", "idempotency_key": e["idempotency_key"], "status": "accepted",
                        "content_hash": e["content_hash"], "recorded_at": NOW, "detail": None}
            self.assertEqual(spool.drain(submit), 1)
            self.assertEqual(spool.drain(submit), 0)
            self.assertEqual(calls, [json.loads(raw)])

    def test_shared_kernel_fence_in_both_directions_without_business_mutation(self):
        with tempfile.TemporaryDirectory() as root:
            manager = writer.spool_manager(root)
            with spool_manager(root).recovery():
                with self.assertRaises(writer.SpoolBusy):
                    writer.append_envelope(root, "attendance", self.envelope())
                self.assertEqual(sorted(p.name for p in Path(root).iterdir()), [".spool.lock"])
            with manager.writer():
                with self.assertRaises(SpoolBusy):
                    with spool_manager(root).recovery():
                        self.fail("recovery admitted while standalone writer active")

    def test_stop_join_outer_release_and_stale_token(self):
        with tempfile.TemporaryDirectory() as root:
            manager = writer.spool_manager(root)
            with manager.writer() as token:
                manager.stop()
                writer.append_envelope(root, "attendance", self.envelope(), token=token)
                self.assertTrue(manager.join(0))
                with self.assertRaises(SpoolBusy):
                    with spool_manager(root).recovery():
                        self.fail("join released a host-owned lock")
            with self.assertRaises(writer.InvalidLockToken):
                writer.append_envelope(root, "attendance", self.envelope(), token=token)
            with self.assertRaises(writer.SpoolStopped):
                writer.append_envelope(root, "attendance", self.envelope())
            with spool_manager(root).recovery():
                self.assertEqual(len(list((Path(root) / "attendance").glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
