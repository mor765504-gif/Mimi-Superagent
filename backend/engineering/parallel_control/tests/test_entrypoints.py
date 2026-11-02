"""P8 wrapper/local target exclusion; only temporary synthetic driver scripts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from engineering.parallel_control import cli

ROOT = Path(__file__).resolve().parents[3]
WRAPPER = ROOT / 'deploy/gha/controlled-run.sh'

BINDING = '''from pathlib import Path
import json
import sys
from engineering.parallel_control.cli import ControlHost
from engineering.parallel_control.authority import Authority, Grant, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import ResourceClaim, HostClockSample
from engineering.parallel_control.store import Store
from engineering.parallel_control.service import ControlClient, ControlService
from engineering.parallel_control.effects import ActionBinding, EffectPort, P1EffectAdapter

def bind(state_root):
    target = Path({target!r})
    resource = ResourceClaim(resource_id='target:fake', mode='exclusive', scope='host:fake')
    auth = Authority((RepoBinding(repo_id='r', root=target, resources=(resource,)),),
        (PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),
         PrincipalBinding(principal_ref='sink', role='EXECUTOR', repo_id='r', grant_ref='sink-grant')),
        (Grant(grant_ref='effect-grant', principal_ref='c0', repo_id='r', actions=('accept_operation',),
               operation_ids=('op1',), resource_ids=('target:fake',)),
         Grant(grant_ref='sink-grant', principal_ref='sink', repo_id='r',
               actions=('settle_operation','release_resources','append_observation'),
               operation_ids=('op1',), resource_ids=('target:fake',))),
        clock=lambda: HostClockSample(wall_time=1., monotonic_time=1., boot_id='p8-synthetic'))
    auth.bootstrap('c0')
    store = Store(state_root, auth)
    service = ControlService(store, state_root / 'control.sock', auth).start()
    client = ControlClient(service.socket_path, auth.bind_channel('sink'))
    def readback(op):
        path = target / 'receipt'
        if not path.exists(): return None
        data = json.loads(path.read_text())
        if data['digest'] != op.payload_digest: raise ValueError('wrong receipt')
        return data['state'], (str(path),)
    action = ActionBinding(name='fake', target_ref='target:fake',
        argv=(sys.executable, str(target / 'driver.py'), str(target)), cwd=target,
        target_version=lambda: 'v1', readback=readback)
    port = EffectPort(P1EffectAdapter(auth, client, 'r', 'sink'), (action,),
                      state_root / 'effects', Path({locks!r}))
    def close():
        port.close(); service.close(); store.close()
    return ControlHost(repo_id='r', client=client, store=store, authority=auth,
        effects=port, features={{'controlled_effects': True}}, close=close)
'''
DRIVER = '''import json, os, pathlib, sys, time
root = pathlib.Path(sys.argv[1])
with (root / 'count').open('a') as stream: stream.write('called\\n')
(root / 'started').write_text('started')
while not (root / 'finish').exists(): time.sleep(.01)
(root / 'receipt').write_text(json.dumps({'digest': os.environ['P3_PAYLOAD_DIGEST'], 'state': 'SUCCEEDED'}))
'''


class EntrypointTests(unittest.TestCase):
    def test_capability_manifest_marks_uncontrolled_surfaces(self):
        self.assertTrue(hasattr(cli, 'capability_manifest'), 'entrypoints need an honest capability manifest')
        manifest = cli.capability_manifest()
        entries = {row['entrypoint']: row for row in manifest['entrypoints']}
        for name in ('vps-run.yml', 'deploy/gha/RUN', 'manual-ssh', 'direct-local-script'):
            self.assertEqual(entries[name]['enforcement_mode'], 'ADVISORY')
            self.assertFalse(entries[name]['guarded'])
        for name in ('controlled-run.sh', 'cli controlled-run'):
            self.assertTrue(entries[name]['guarded'])
            self.assertEqual(entries[name]['enforcement_mode'], 'ADVISORY')
        self.assertFalse(entries['vps-run.yml']['connected'])

    def make_host(self, root, target, locks):
        root.mkdir(mode=0o700)
        (root / 'approved').mkdir(mode=0o700)
        binding = root / 'host_binding.py'
        binding.write_text(BINDING.format(target=str(target), locks=str(locks)))
        binding.chmod(0o600)
        # Compute the binding digest without invoking any driver.
        from engineering.parallel_control.effects import ActionBinding
        action = ActionBinding(name='fake', target_ref='target:fake',
                               argv=(sys.executable, str(target / 'driver.py'), str(target)),
                               cwd=target, target_version=lambda: 'v1', readback=lambda _: None)
        descriptor = {'principal_ref': 'c0', 'controller_epoch': 1,
                      'operation': {'op_id': 'op1', 'kind': 'fake', 'target_ref': 'target:fake',
                                    'payload_digest': action.payload_digest, 'expected_target_version': 'v1',
                                    'grant_ref': 'effect-grant', 'executor_ref': 'sink', 'state': 'PREPARED',
                                    'result_refs': []}}
        path = root / 'approved' / 'fake.json'
        path.write_text(json.dumps(descriptor))
        path.chmod(0o600)
        return path

    def test_all_advertised_entrypoints(self):
        self.assertTrue(hasattr(cli, 'ControlHost'), 'both entrypoints must use P3 host bindings')
        with tempfile.TemporaryDirectory(prefix='p8-', dir='/tmp') as tmp:
            base = Path(tmp).resolve()
            target = base / 'target'; target.mkdir()
            locks = base / 'locks'
            (target / 'driver.py').write_text(DRIVER)
            first = base / 'ci'; second = base / 'local'
            self.make_host(first, target, locks)
            self.make_host(second, target, locks)
            env = dict(os.environ, PARALLEL_CONTROL_PYTHON=sys.executable)
            process = subprocess.Popen([str(WRAPPER), str(first), 'fake.json'], cwd=ROOT, env=env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True)
            try:
                deadline = time.monotonic() + 5
                while not (target / 'started').exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.01)
                diagnostic = ''
                if process.poll() is not None:
                    out, err = process.communicate(timeout=8)
                    diagnostic = '\n' + out + err
                self.assertTrue((target / 'started').exists(),
                                'wrapper must execute the fake driver' + diagnostic)
                denied = subprocess.run([sys.executable, '-m', 'engineering.parallel_control.cli',
                                         '--state-root', str(second), 'controlled-run', '--descriptor', 'fake.json'],
                                        cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True)
                self.assertNotEqual(denied.returncode, 0, denied.stdout)
                self.assertIn('physical target is still locked', denied.stdout)
                self.assertEqual((target / 'count').read_text().splitlines(), ['called'])
            finally:
                (target / 'finish').write_text('finish')
                out, err = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 0, out + err)
            self.assertEqual(json.loads(out)['state'], 'SUCCEEDED')
            replay = subprocess.run([str(WRAPPER), str(first), 'fake.json'], cwd=ROOT, env=env,
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
            self.assertEqual((target / 'count').read_text().splitlines(), ['called'], 'same op must not relaunch')
            accepted = subprocess.run([sys.executable, '-m', 'engineering.parallel_control.cli',
                                       '--state-root', str(second), 'controlled-run', '--descriptor', 'fake.json'],
                                      cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            self.assertEqual(len((target / 'count').read_text().splitlines()), 2)

    def test_descriptor_cannot_choose_shell_or_escape_approval_root(self):
        self.assertTrue(hasattr(cli, 'ControlHost'), 'descriptor must be checked before host code executes')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); (root / 'approved').mkdir(mode=0o700)
            outside = root / 'outside.json'; outside.write_text('{}'); outside.chmod(0o600)
            link = root / 'approved/link.json'; link.symlink_to(outside)
            for descriptor in ('../outside.json', str(outside), 'link.json'):
                result = subprocess.run([str(WRAPPER), str(root), descriptor], cwd=ROOT,
                    env=dict(os.environ, PARALLEL_CONTROL_PYTHON=sys.executable),
                    stdin=subprocess.DEVNULL, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
            path = root / 'approved/shell.json'
            path.write_text(json.dumps({'shell': 'touch should-never-exist', 'approved': True}))
            path.chmod(0o600)
            result = subprocess.run([str(WRAPPER), str(root), 'shell.json'], cwd=ROOT,
                env=dict(os.environ, PARALLEL_CONTROL_PYTHON=sys.executable),
                stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((ROOT / 'should-never-exist').exists())

if __name__ == '__main__':
    unittest.main()
