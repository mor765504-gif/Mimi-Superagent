import os
import shutil
import tempfile
import time
import unittest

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

    def test_spool_full_is_reported_not_silently_dropped(self):
        small = FileSpool(self.root, "whatsapp-limited", max_files=2)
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
