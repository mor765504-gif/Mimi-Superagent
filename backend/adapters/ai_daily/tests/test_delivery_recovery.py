"""Durable regressions promoted from the original adapter triage evidence."""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from adapters.tests.test_ai_daily import SAMPLE, MORNING
from adapters.ai_daily import cli
from adapters.lark_status.lark import LarkUnknown, LarkRejected
from adapters.lark_status.state import StateStore

class Regressions(unittest.TestCase):

    def test_F01_partial_targets(self):
        with tempfile.TemporaryDirectory() as d:
            store = StateStore(Path(d) / 'daily.json')
            calls = []

            class Lark:

                def send_card(self, cid, card, uuid):
                    calls.append((cid, uuid))
                    if cid == 'b' and len(calls) == 2:
                        raise LarkRejected(400, 'rejected')
                    return 'message'
            first = cli.run_daily(lambda: SAMPLE, Lark(), store, 'a,b', now=MORNING)
            self.assertEqual(first['issue'], 'rejected')
            cli.run_daily(lambda: SAMPLE, Lark(), store, 'a,b', now=MORNING + timedelta(minutes=1))
            self.assertEqual([c for c, u in calls], ['a', 'b', 'b'])
            self.assertEqual(store.load()['issues']['2026-09-23']['outcome'], 'ok')

    def test_F01_unknown_target_identity(self):
        with tempfile.TemporaryDirectory() as d:
            store = StateStore(Path(d) / 'daily.json')
            calls = []

            class Lark:

                def send_card(self, cid, card, uuid):
                    calls.append((cid, uuid))
                    raise LarkUnknown('lost')
            for minute in (0, 1):
                cli.run_daily(lambda: SAMPLE, Lark(), store, 'a,b', now=MORNING + timedelta(minutes=minute))
            self.assertEqual(calls[:2], calls[2:])
            self.assertNotEqual(calls[0][1], calls[1][1])

    def test_F02_original_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            store = StateStore(Path(d) / 'daily.json')
            calls = []

            class Lark:

                def send_card(self, *args):
                    calls.append(args)
                    raise LarkUnknown('lost')
            for minute in (0, 59, 60, 61, 120):
                cli.run_daily(lambda: SAMPLE, Lark(), store, 'a', now=MORNING + timedelta(minutes=minute))
            self.assertEqual(len(calls), 2)
            self.assertEqual(store.load()['issues']['2026-09-23']['targets']['a']['at'], MORNING.isoformat())

    def test_F02_unknown_rejection_retains_original_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            store = StateStore(Path(d) / 'daily.json')
            calls = []

            class Lark:

                def send_card(self, *args):
                    calls.append(args)
                    if len(calls) == 1:
                        raise LarkUnknown('lost')
                    raise LarkRejected(403, 'retry rejected')
            for minute in (0, 30, 61):
                result = cli.run_daily(lambda: SAMPLE, Lark(), store, 'a', now=MORNING + timedelta(minutes=minute))
                self.assertEqual(result['issue'], 'unknown')
            self.assertEqual(len(calls), 2)
            target = store.load()['issues']['2026-09-23']['targets']['a']
            self.assertEqual(target['outcome'], 'unknown')
            self.assertEqual(target['at'], MORNING.isoformat())

    def test_F02_interrupted_send_and_legacy_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            store = StateStore(Path(d) / 'daily.json')

            class Lark:

                def send_card(self, *args):
                    raise KeyboardInterrupt()
            with self.assertRaises(KeyboardInterrupt):
                cli.run_daily(lambda: SAMPLE, Lark(), store, 'a', now=MORNING)
            state = store.load()
            self.assertEqual(state['issues']['2026-09-23']['targets']['a']['outcome'], 'unknown')
            state['issues']['2026-09-23'] = {'outcome': 'unknown', 'uuid': 'original', 'at': MORNING.isoformat()}
            store.save(state)
            self.assertEqual(cli.run_daily(lambda: SAMPLE, Lark(), store, 'a', now=MORNING)['issue'], 'unknown')
            self.assertEqual(store.load(), state)

class OriginalBodyBinding(unittest.TestCase):

    def test_restart_changed_feed_and_renderer_keep_exact_http_body(self):
        import json
        from unittest.mock import patch
        from adapters.lark_status.lark import LarkClient
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'daily.json'
            bodies = []

            def http(method, url, headers, body, timeout):
                if '/auth/' in url:
                    return (200, b'{"code":0,"tenant_access_token":"fake","expire":7200}')
                checkpoint = StateStore(path).load()['issues'][MORNING.date().isoformat()]
                payload = json.loads(body)
                self.assertEqual(checkpoint['binding']['content'], payload['content'])
                self.assertEqual(checkpoint['targets'][payload['receive_id']]['uuid'], payload['uuid'])
                self.assertEqual(checkpoint['targets'][payload['receive_id']]['outcome'], 'unknown')
                bodies.append(body)
                raise LarkUnknown('response lost')
            for minute in (0, 1, 59, 60, 61, 120):
                transport = LarkClient('fake-app', 'fake-secret', http=http)
                if minute == 0:
                    result = cli.run_daily(lambda: SAMPLE, transport, StateStore(path), 'a,a,b,a', MORNING)
                    original = StateStore(path).load()['issues']['2026-09-23']
                else:
                    with patch.object(cli.card, 'render_issue', side_effect=AssertionError('rerender')):
                        result = cli.run_daily(lambda: SAMPLE.replace(b'Model-X', b'CHANGED'), transport, StateStore(path), 'b,a,b', MORNING + timedelta(minutes=minute))
                self.assertEqual(result['issue'], 'unknown')
            self.assertEqual(len(bodies), 6)
            self.assertEqual(bodies[0], bodies[3])
            self.assertEqual(bodies[0], bodies[5])
            self.assertEqual(bodies[1], bodies[2])
            self.assertEqual(bodies[1], bodies[4])
            final = StateStore(path).load()['issues']['2026-09-23']
            self.assertEqual(final['binding'], original['binding'])
            self.assertEqual(final['at'], original['at'])
            self.assertEqual(final['uuid'], original['uuid'])
            self.assertEqual(final['targets'], original['targets'])

    def test_process_interruption_then_new_process_reuses_original_bytes(self):
        import json
        import os
        import subprocess
        import sys
        child = """
import json, os, socket, sys
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
from adapters.tests.test_ai_daily import SAMPLE, MORNING
from adapters.ai_daily import cli
from adapters.lark_status.state import StateStore
from adapters.lark_status.lark import LarkClient, LarkUnknown
path, log, phase = sys.argv[1:]
def http(method, url, headers, body, timeout):
    if '/auth/' in url:
        return 200, b'{"code":0,"tenant_access_token":"fake","expire":7200}'
    state = StateStore(path).load()['issues']['2026-09-23']
    assert json.loads(body)['content'] == state['binding']['content']
    with open(log, 'a') as stream:
        stream.write(json.dumps(body.decode()) + '\\n')
    if phase == 'first': os._exit(23)
    raise LarkUnknown('lost')
raw = SAMPLE if phase == 'first' else SAMPLE.replace(b'Model-X', b'CHANGED')
with patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')):
    cli.run_daily(lambda: raw, LarkClient('fake', 'fake', http=http), StateStore(path),
                  'a,a', MORNING + timedelta(minutes=0 if phase == 'first' else 1))
"""
        with tempfile.TemporaryDirectory() as directory:
            path, log = (Path(directory) / 'state.json', Path(directory) / 'bodies.jsonl')
            root = Path(__file__).resolve().parents[3]
            env = dict(os.environ, PYTHONPATH=str(root) + os.pathsep + str(root / 'core'))
            for phase, expected_exit in (('first', 23), ('retry', 0)):
                result = subprocess.run([sys.executable, '-c', child, str(path), str(log), phase], cwd=root, env=env, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, expected_exit, result.stderr)
            bodies = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(len(bodies), 2)
            self.assertEqual(bodies[0], bodies[1])
            target = StateStore(path).load()['issues']['2026-09-23']['targets']['a']
            self.assertEqual(target['at'], MORNING.isoformat())
            self.assertEqual(target['outcome'], 'unknown')

    def test_legacy_target_unknown_without_body_is_preserved_without_fetch(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / 'daily.json')
            with store.locked():
                state = store.load()
                state['issues'] = {'2026-09-23': {'outcome': 'unknown', 'at': MORNING.isoformat(), 'targets': {'a': {'outcome': 'unknown', 'at': MORNING.isoformat(), 'uuid': 'old-uncertain-uuid'}}}}
                store.save(state)
            fetch = Mock(side_effect=AssertionError('must not regenerate legacy body'))
            transport = Mock()
            for minute in (1, 59, 60):
                self.assertEqual(cli.run_daily(fetch, transport, StateStore(store.path), 'a,a', MORNING + timedelta(minutes=minute))['issue'], 'unknown')
                self.assertEqual(store.load(), state)
            fetch.assert_not_called()
            transport.send_card.assert_not_called()

    def test_checkpoint_failure_prevents_send(self):
        from unittest.mock import Mock, patch
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / 'daily.json')
            transport = Mock()
            with patch.object(store, 'save', side_effect=OSError('durability barrier failed')):
                with self.assertRaises(OSError):
                    cli.run_daily(lambda: SAMPLE, transport, store, 'a', MORNING)
            transport.send_card.assert_not_called()

    def test_contradictory_binding_and_clock_rollback_preserve_unknown(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / 'daily.json')
            transport = Mock()
            transport.send_card.side_effect = LarkUnknown('lost')
            cli.run_daily(lambda: SAMPLE, transport, store, 'a', MORNING)
            state = store.load()
            fetch = Mock(side_effect=AssertionError('retry fetched current issue'))
            transport.reset_mock()
            result = cli.run_daily(fetch, transport, StateStore(store.path), 'a',
                                   MORNING - timedelta(minutes=1))
            self.assertEqual(result['issue'], 'unknown')
            self.assertEqual(store.load(), state)
            with store.locked():
                state['issues']['2026-09-23']['binding']['issue']['date'] = '2026-09-22'
                store.save(state)
            result = cli.run_daily(fetch, transport, StateStore(store.path), 'a',
                                   MORNING + timedelta(minutes=1))
            self.assertEqual(result['issue'], 'unknown')
            self.assertEqual(store.load(), state)
            fetch.assert_not_called()
            transport.send_card.assert_not_called()
