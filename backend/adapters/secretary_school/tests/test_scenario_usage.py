"""Real subprocess spool -> existing Core writer; no provider/network requests."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from adapters.intelligence.usage import UsageSink, map_usage
from assisthub_core.skills_release.runtime import TrustedScenarioCommand
from assisthub_core.store import Store

REPO = Path(__file__).resolve().parents[3]


class ScenarioUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=REPO)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(self.store.close)
        self.spool = self.root/'usage'
        self.sink = UsageSink(self.store.record_usage, self.spool)
        self.replays = []

    def command(self, exit_code=0):
        record = map_usage({}, attempt_id='scenario-fixture-attempt',
            started_at='2026-09-30T00:00:00+00:00', requested_model='fixture/offline', outcome='uncertain')
        script = self.root/'probe'
        script.write_text('#!'+sys.executable+'\n'+
            'import sys,json\n'+
            'sys.path[:0]='+repr([str(REPO),str(REPO/'core')])+'\n'+
            'from adapters.intelligence.usage import UsageSink\n'+
            'request=json.load(sys.stdin)\n'+
            'UsageSink(lambda record: None,'+repr(str(self.spool))+').record(json.loads('+repr(json.dumps(record))+'))\n'+
            'print(json.dumps({"status":"ok","observed":"trigger","evidence":["fixture-only"]}))\n'+
            'sys.exit('+str(exit_code)+')\n')
        script.chmod(0o700)
        return TrustedScenarioCommand([str(script)], replay=self.replay)

    def replay(self):
        # A separate thread must be able to take the writer lock during callback.
        # This catches holding even a reentrant Store lock across the subprocess.
        self.assertFalse(self.store.conn.in_transaction)
        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(self.sink.replay()))
        worker.start();worker.join(timeout=2)
        self.assertFalse(worker.is_alive(), 'scenario replay called under Store lock')
        self.replays.extend(outcome)

    def test_successful_subprocess_replays_once_without_store_lock(self):
        command = self.command()
        result = command.run({}, 'positive')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(self.replays, [1])
        self.assertEqual(self.sink.replay(), 0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 1)
        row = self.store.conn.execute('SELECT cost_usd,input_tokens FROM usage_ledger').fetchone()
        self.assertEqual(tuple(row), (None, None))

    def test_failed_subprocess_still_replays_uncertain_usage(self):
        result = self.command(exit_code=1).run({}, 'positive')
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(self.replays, [1])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 1)

    def test_timeout_replays_without_retrying_subprocess(self):
        command = self.command()
        with patch('assisthub_core.skills_release.runtime.subprocess.run',
                   side_effect=subprocess.TimeoutExpired(command.command, 30)) as run:
            self.assertEqual(command.run({}, 'positive')['status'], 'unknown')
        run.assert_called_once()
        self.assertEqual(self.replays, [0])

    def test_replay_failure_cannot_report_pass_or_retry_probe(self):
        command = self.command()
        def failed(): raise OSError('private accounting diagnostic')
        command.replay = failed
        with patch('assisthub_core.skills_release.runtime.subprocess.run', wraps=subprocess.run) as run:
            result = command.run({}, 'positive')
        run.assert_called_once()
        self.assertEqual(result, {'status':'unknown','observed':None,'evidence':[]})
        self.assertEqual(len(list(self.spool.glob('*.json'))), 1)
        self.assertEqual(self.sink.replay(), 1)

