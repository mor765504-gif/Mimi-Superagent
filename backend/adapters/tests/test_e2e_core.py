"""End-to-end over the real pieces: collector mapping -> durable spool -> Core
Store.ingest -> receipt -> spool release; Core outage then replay; usage into
the same Core DB -> get_ai_cost."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from adapters.mapping.moodle import map_moodle_assignment
from adapters.spool.spool import FileSpool
from assisthub_core.contracts import USAGE_FIELDS
from assisthub_core.store import Store
from assisthub_core.usage import ledger, query

NOW = "2026-09-22T08:00:00+00:00"
ITEM = {"externalId": 991, "courseExternalId": "FIT5147", "title": "A2",
        "url": "https://moodle.invalid/a2", "dueAt": "2026-10-01T23:55:00+11:00",
        "dueText": "Wed 1 Oct", "submissionStatus": "not submitted"}


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = Store(self.tmp / "core.db", self.tmp / "blobs")
        self.spool = FileSpool(self.tmp / "spool", "moodle")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def count(self):
        return self.store.conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]

    def test_outage_replay_and_duplicate(self):
        self.spool.append(map_moodle_assignment(ITEM, NOW))

        def down(_):
            raise ConnectionError("core down")
        self.assertEqual(self.spool.drain(down), 0)
        self.assertEqual(self.spool.status()["queued"], 1)  # retained, not lost

        self.assertEqual(self.spool.drain(self.store.ingest), 1)
        self.assertEqual(self.spool.status()["queued"], 0)
        self.assertEqual(self.count(), 1)

        # collector re-sends the same item: released as duplicate, no new row
        self.spool.append(map_moodle_assignment(ITEM, "2026-09-22T08:15:00+00:00"))
        self.assertEqual(self.spool.drain(self.store.ingest), 1)
        self.assertEqual(self.count(), 1)

        # status change on Moodle: same key, new content -> version 2
        changed = dict(ITEM, submissionStatus="submitted")
        self.spool.append(map_moodle_assignment(changed, NOW))
        self.spool.drain(self.store.ingest)
        self.assertEqual(self.store.conn.execute(
            "SELECT MAX(version) FROM source_events WHERE idempotency_key='moodle:991'").fetchone()[0], 2)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_node_appended_envelope_ingests(self):
        root = Path(__file__).resolve().parents[1] / "spool-node" / "spool.mjs"
        script = ("import {appendEnvelope, makeEnvelope} from %r;"
                  "await appendEnvelope(process.argv[1], 'whatsapp', makeEnvelope({source:'whatsapp',"
                  "sourceEventId:'jid@s.whatsapp.net:ABC', kind:'message', payload:{text_body:'明天交作业'},"
                  "observedAt:'2026-09-22T08:00:00.000Z', occurredAt:null}));" % root.as_uri())
        subprocess.run(["node", "--input-type=module", "-e", script, str(self.tmp / "spool")], check=True)
        wa = FileSpool(self.tmp / "spool", "whatsapp")
        self.assertEqual(wa.drain(self.store.ingest), 1)
        self.assertEqual(self.count(), 1)

    def test_usage_lands_in_core_and_unknown_is_not_zero(self):
        u = dict.fromkeys(USAGE_FIELDS)
        u.update(attempt_id="att-1", subsystem="attendance", provider="deepseek", billing_mode="api",
                 started_at=NOW, cost_status="unknown", input_tokens=900, output_tokens=40)
        ledger.record(self.store.conn, u)
        r = query.get_ai_cost(self.store.conn, "2026-09-22T00:00:00Z", "2026-09-23T00:00:00Z")
        self.assertEqual(r["data"]["unknown_cost_calls"], 1)
        self.assertTrue(r["coverage_gaps"])


if __name__ == "__main__":
    unittest.main()
