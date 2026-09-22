import tempfile
import time
import unittest

from assisthub_core import jobs as j
from assisthub_core import store as s


class JobsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="assisthub-jobs-")
        self.st = s.Store(self.tmp + "/core.db", self.tmp + "/blobs")

    def tearDown(self):
        self.st.close()

    def test_enqueue_and_lease(self):
        job_id = j.enqueue(self.st, "send_email", {"to": "a@b.com"})
        leased = j.lease(self.st, "send_email", lease_seconds=5)
        self.assertIsNotNone(leased)
        self.assertEqual(leased["id"], job_id)
        self.assertEqual(leased["state"], "leased")
        self.assertTrue(leased["attempt_id"])

    def test_lease_returns_none_when_empty(self):
        self.assertIsNone(j.lease(self.st, "nothing_here", lease_seconds=5))

    def test_enqueue_dedupe_key_returns_same_job(self):
        id1 = j.enqueue(self.st, "sync", {"x": 1}, dedupe_key="sync:1")
        id2 = j.enqueue(self.st, "sync", {"x": 2}, dedupe_key="sync:1")
        self.assertEqual(id1, id2)
        count = self.st.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(count, 1)

    def test_complete_fences_by_attempt_id(self):
        job_id = j.enqueue(self.st, "kind_a", {})
        leased = j.lease(self.st, "kind_a", lease_seconds=5)
        j.complete(self.st, job_id, leased["attempt_id"], {"ok": True})
        row = self.st.conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row[0], "done")

    def test_stale_attempt_cannot_overwrite(self):
        job_id = j.enqueue(self.st, "kind_b", {})
        leased1 = j.lease(self.st, "kind_b", lease_seconds=0)  # expires immediately
        time.sleep(0.05)
        leased2 = j.lease(self.st, "kind_b", lease_seconds=5)
        self.assertIsNotNone(leased2)
        self.assertNotEqual(leased1["attempt_id"], leased2["attempt_id"])
        with self.assertRaises(j.StaleAttemptError):
            j.complete(self.st, job_id, leased1["attempt_id"], {"ok": True})
        # the current attempt can still complete it
        j.complete(self.st, job_id, leased2["attempt_id"], {"ok": True})
        row = self.st.conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row[0], "done")

    def test_expired_lease_is_releasable(self):
        job_id = j.enqueue(self.st, "kind_c", {})
        leased1 = j.lease(self.st, "kind_c", lease_seconds=0)
        time.sleep(0.05)
        leased2 = j.lease(self.st, "kind_c", lease_seconds=5)
        self.assertIsNotNone(leased2)
        self.assertEqual(leased2["id"], job_id)

    def test_fail_requeues_until_max_attempts_then_failed(self):
        job_id = j.enqueue(self.st, "kind_d", {}, max_attempts=2)
        leased1 = j.lease(self.st, "kind_d", lease_seconds=5)
        j.fail(self.st, job_id, leased1["attempt_id"], "boom")
        row = self.st.conn.execute("SELECT state, attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row[0], "queued")
        self.assertEqual(row[1], 1)

        leased2 = j.lease(self.st, "kind_d", lease_seconds=5)
        j.fail(self.st, job_id, leased2["attempt_id"], "boom again")
        row = self.st.conn.execute("SELECT state, attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row[0], "failed")
        self.assertEqual(row[1], 2)

    def test_fail_fences_by_attempt_id(self):
        job_id = j.enqueue(self.st, "kind_e", {})
        leased = j.lease(self.st, "kind_e", lease_seconds=5)
        with self.assertRaises(j.StaleAttemptError):
            j.fail(self.st, job_id, "not-the-real-attempt", "boom")


if __name__ == "__main__":
    unittest.main()
