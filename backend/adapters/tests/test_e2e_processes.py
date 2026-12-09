"""Process-level end to end: real Core server process + real drain process
over a real unix socket and SQLite file. Collector writes (Python mapping and
the Node spool writer) -> spool -> `python -m adapters.drain --once` ->
`python -m assisthub_core.server` -> source_events; Core down -> exit 2 and
data retained; Core back -> replay; resend -> no duplicate row."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from adapters.mapping.moodle import map_moodle_assignment
from adapters.spool.spool import FileSpool
from assisthub_core.store import open_reader

REPO = Path(__file__).resolve().parents[2]
NOW = "2026-09-22T08:00:00+00:00"
ITEM = {"externalId": 7001, "courseExternalId": "FIT5147", "title": "A3", "url": "https://moodle.invalid/a3",
        "dueAt": None, "dueText": "TBC", "submissionStatus": "not submitted"}


class ProcessEndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir="/tmp"))
        self.env = dict(os.environ, PYTHONPATH="%s:%s" % (REPO / "core", REPO), PYTHONDONTWRITEBYTECODE="1",
                        ASSISTHUB_DB_PATH=str(self.tmp / "core.db"), ASSISTHUB_BLOB_DIR=str(self.tmp / "blobs"),
                        ASSISTHUB_CORE_SOCKET=str(self.tmp / "core.sock"), ASSISTHUB_SPOOL_DIR=str(self.tmp / "spool"))
        self.server = None

    def tearDown(self):
        self.stop_core()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start_core(self):
        self.server = subprocess.Popen([sys.executable, "-m", "assisthub_core.server"], env=self.env,
                                       stderr=subprocess.PIPE)
        for _ in range(100):
            if (self.tmp / "core.sock").exists():
                return
            time.sleep(0.05)
        self.fail("core server did not create its socket")

    def stop_core(self):
        if self.server and self.server.poll() is None:
            self.server.send_signal(signal.SIGTERM)
            self.assertEqual(self.server.wait(10), 0)
            self.server.stderr.close()
        self.server = None

    def drain_once(self):
        return subprocess.run([sys.executable, "-m", "adapters.drain", "--once"], env=self.env,
                              capture_output=True, timeout=30).returncode

    def rows(self):
        conn = open_reader(self.tmp / "core.db")
        try:
            return conn.execute("SELECT idempotency_key, version FROM source_events ORDER BY 1, 2").fetchall()
        finally:
            conn.close()

    def queued(self, source):
        return FileSpool(self.tmp / "spool", source).status()["queued"]

    def test_outage_replay_duplicate_across_processes(self):
        moodle = FileSpool(self.tmp / "spool", "moodle")
        moodle.append(map_moodle_assignment(ITEM, NOW))

        # Core not running: drain reports unreachable, keeps the data
        self.assertEqual(self.drain_once(), 2)
        self.assertEqual(self.queued("moodle"), 1)
        status = json.loads((self.tmp / "spool" / "drain_status.json").read_text())
        self.assertFalse(status["core_reachable"])

        self.start_core()
        if shutil.which("node"):
            script = ("import {appendEnvelope, makeEnvelope} from %r;"
                      "await appendEnvelope(process.argv[1], 'whatsapp', makeEnvelope({source:'whatsapp',"
                      "sourceEventId:'g@g.us:M1', kind:'message', payload:{text_body:'周五前交报告'},"
                      "observedAt:'2026-09-22T08:00:00.000Z', occurredAt:null}));"
                      % (REPO / "adapters" / "spool-node" / "spool.mjs").as_uri())
            subprocess.run(["node", "--input-type=module", "-e", script, str(self.tmp / "spool")], check=True)
        self.assertEqual(self.drain_once(), 0)
        self.assertEqual(self.queued("moodle"), 0)
        expected = [("moodle:7001", 1)] + ([("whatsapp:g@g.us:M1", 1)] if shutil.which("node") else [])
        self.assertEqual(sorted(tuple(r) for r in self.rows()), sorted(expected))

        # collector resends the same item after a Core restart: released, no new row
        self.stop_core()
        self.start_core()
        moodle.append(map_moodle_assignment(ITEM, "2026-09-22T09:00:00+00:00"))
        self.assertEqual(self.drain_once(), 0)
        self.assertEqual(self.queued("moodle"), 0)
        self.assertEqual(sorted(tuple(r) for r in self.rows()), sorted(expected))


if __name__ == "__main__":
    unittest.main()
