"""Actual browser executable host contract; no Chrome or real providers."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from server.app import App, Request as AppRequest
from server.shared.transport import ApiError
from server.features.org_formal.registry import RegistryReader
from isolated_host import SYNTHETIC_SEATS


class BrowserComposition(unittest.TestCase):
    def test_synthetic_registry_uses_actual_reader_and_frozen_pngs(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as directory:
            registry = Path(directory)/'seats.json'
            registry.write_text(json.dumps(dict(seats=SYNTHETIC_SEATS)))
            data = RegistryReader(registry, source_kind='registry', source_id='isolated-synthetic-registry').read()
            seats = {s['seat_id']:s for s in data['seats']}
            self.assertEqual(set(seats), {'mimi','c0','law','sec'})
            for sid in ('law', 'sec'):
                self.assertEqual(seats[sid]['runtime_availability'], 'unknown')
                self.assertNotIn('permissions', seats[sid])
                self.assertEqual((ROOT/'web/assets/mimi'/f'{sid}.png').read_bytes()[:8], b'\x89PNG\r\n\x1a\n')

    def test_unbound_registry_stays_unbound(self):
        app = App()
        app.set_auth_provider(lambda request: dict(authenticated=True, principal='unbound', profile='test'))
        app.register_features()
        with self.assertRaises(ApiError) as raised:
            app.handle(AppRequest('GET', '/api/features/org_formal/registry', {}, {}))
        self.assertEqual(raised.exception.code, 'REGISTRY_NOT_CONFIGURED')

    def test_paired_executable_mutations_survive_restart(self):
        python = os.environ.get('UI26_PYTHON', sys.executable)
        backend = Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
        with tempfile.TemporaryDirectory(prefix='i0-browser-contract-', dir='/tmp') as directory:
            state = Path(directory)
            env = {k: os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR') if k in os.environ}
            env.update(HOME=str(state/'home'), HERMES_HOME=str(state/'hermes'), PYTHONDONTWRITEBYTECODE='1')
            command = [python, 'tools/run-ui26.py', '--python', python, '--backend', str(backend),
                       '--state-root', str(state), '--factory', 'tests/integration/ui26/isolated_host.py',
                       '--test-config', '--port', '18264']
            expected = sorted(line['feature_id'] for line in json.loads((ROOT/'docs/worklines/index.json').read_text())['lines'])
            for feature in expected:
                self.assertTrue((ROOT/'server/features'/feature/'feature.py').is_file(), feature)
            def cleanup(process):
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=5)
            def start(validate=None):
                self.assertFalse((ROOT/'../../control/STOP_REQUESTED').resolve().exists(), 'STOP_REQUESTED')
                with socket.socket() as probe:
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    probe.bind(('127.0.0.1', 18264))
                process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.addCleanup(cleanup, process)  # registered before ANY startup assertion
                try:
                    for _ in range(150):
                        if process.poll() is not None:
                            self.fail(process.communicate()[1].decode())
                        try:
                            with urlopen('http://127.0.0.1:18264/api/health', timeout=1) as response:
                                health = json.load(response)
                        except OSError:
                            time.sleep(.1)
                            continue
                        self.assertEqual(sorted(health['features']), expected)
                        self.assertFalse(health['fixture'])
                        if validate:
                            validate(health)
                        return process
                    self.fail('paired executable host startup timeout')
                except BaseException:
                    cleanup(process)
                    raise
            def stop(process):
                cleanup(process)
                self.assertEqual(process.returncode, 0)
            def call(path, body=None, auth=True):
                headers = {'Content-Type':'application/json'}
                if auth:
                    headers['Cookie'] = 'ui26_test_session=' + (state/'browser-session-token').read_text().strip()
                request = Request('http://127.0.0.1:18264'+path, headers=headers,
                                  data=json.dumps(body).encode() if body is not None else None)
                with urlopen(request, timeout=10) as response:
                    return json.load(response)
            # Exercise real startup assertion failure and prove immediate cleanup.
            with self.assertRaisesRegex(AssertionError, 'injected startup assertion'):
                start(lambda health: self.fail('injected startup assertion'))
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(('127.0.0.1', 18264))
            process = start()
            try:
                with self.assertRaises(HTTPError) as raised:
                    call('/api/features/org_formal/registry', auth=False)
                self.assertEqual(raised.exception.code, 401)
                raised.exception.close()
                registry = call('/api/features/org_formal/registry')
                self.assertEqual(registry['source']['id'], 'isolated-synthetic-registry')
                seats = {s['seat_id']:s for s in registry['seats']}
                for sid in ('law', 'sec'):
                    self.assertEqual(seats[sid]['runtime_availability'], 'unknown')
                    with urlopen('http://127.0.0.1:18264/web/assets/mimi/'+sid+'.png') as response:
                        self.assertEqual(response.read(8), b'\x89PNG\r\n\x1a\n')
                task = call('/api/features/mimi_tasks/commands/record_task', dict(title='I0 integrated task', request_key='task'))['task']
                result = call('/api/features/mimi_tasks/commands/complete_task', dict(task_id=task['task_id'], expected_version=task['version'], request_key='complete'))
                self.assertTrue(result['applied'])
                goal = call('/api/features/mimi_goals/command', dict(operation='create_goal', args=dict(title='I0 fixture goal', first_step='first', request_key='goal')))['goal']
                group = call('/api/features/groups/items', dict(name='I0 fixture group', members=[], request_key='group'))['item']
            finally:
                stop(process)
            process = start()
            try:
                self.assertTrue(any(t['original_id']==task['task_id'] and t['done'] for t in call('/api/features/mimi_tasks/items')['items']))
                self.assertTrue(any(g['goal_id']==goal['goal_id'] and g['steps'][0]['title']=='first' and not g['steps'][0]['done'] for g in call('/api/features/mimi_goals/items')['goals']))
                self.assertTrue(any(g['resource_id']==group['resource_id'] and g['session_id']==group['session_id'] for g in call('/api/features/groups/items')['items']))
            finally:
                stop(process)


if __name__ == '__main__':
    unittest.main()
