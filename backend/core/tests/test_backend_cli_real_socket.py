"""Public CLI → live, current Core over AF_UNIX; not an installed/full-runtime test."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


def stage_backend(source, stage):
    # Copy source, not links to the checkout. No UI, test fixtures, site packages,
    # ambient HOME or credentials are part of either child interpreter.
    for package in ('core/assisthub_core', 'adapters/capability_contracts', 'deploy/mimi_cli'):
        for path in (source / package).rglob('*'):
            rel = path.relative_to(source)
            if 'tests' in rel.parts or path.suffix not in {'.py', '.sql'}:
                continue
            target = stage / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    for resource in ('adapters/__init__.py', 'core/assisthub_core/travel/airport_timezones.json'):
        shutil.copyfile(source / resource, stage / resource)


class PublicBackendCLI(unittest.TestCase):
    def test_public_subprocess_real_core_current_stale_revoked_offline(self):
        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory(prefix='mcli-', dir='/tmp') as tmp:
            home = Path(tmp).resolve()
            stage = home / 'source'
            stage_backend(repo, stage)
            shutil.copyfile(__file__, stage / 'socket_case.py')
            env = dict(PATH=os.defpath, HOME=str(home), PYTHONDONTWRITEBYTECODE='1',
                       PYTHONPATH=os.pathsep.join(map(str, (stage, stage / 'core'))))
            result = subprocess.run([sys.executable, '-S', '-m', 'unittest',
                                     'socket_case.PublicBackendCLI.exercise'],
                                    cwd=stage, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)

    def exercise(self):
        # Called only by the staged interpreter above, not discovered a second time.
        from contextlib import closing
        from dataclasses import replace
        from importlib.util import find_spec
        from secrets import token_hex
        from assisthub_core.server import CoreServer
        from assisthub_core.tools.authority import CAPABILITIES, HostIdentity, bind_local_client
        from deploy.mimi_cli.invocation_bootstrap import InvocationHost

        self.assertFalse((Path.cwd() / 'frontend').exists())
        self.assertIsNone(find_spec('frontend'))
        self.assertIsNone(find_spec('server'))
        root = Path.home() / 'state'
        root.mkdir(mode=0o700)
        (root / 'authority').mkdir(mode=0o700)
        receipt = root / 'authority/native-binding.json'
        socket_path = root / 'core.sock'
        identity = HostIdentity('fixture', 'default', 'fixture-account', 'shared', 1)
        read = CAPABILITIES['get_tasks']
        title = 'cli-readback-' + token_hex(8)

        def cli(code, *args):
            result = subprocess.run([sys.executable, '-S', '-m', 'deploy.mimi_cli', 'backend',
                                     *args, '--state-root', str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
            self.assertTrue(result.stdout.strip(), (args, result.stderr))
            return json.loads(result.stdout)

        def bind_reader():
            host = InvocationHost(core, current=lambda: identity,
                                  permits=lambda actual, d, op: actual == identity and (d, op) == read,
                                  raw_pairs={('assisthub-core', 'get_tasks'): read})
            try:
                # The receipt is synthetic; its socket and ref come from the real
                # owner, exactly as ProductRuntime builds its contexts.owner entry.
                fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, 'w') as out:
                    json.dump({'contexts': {'owner': host.native_attachment()}}, out)
            except BaseException:
                host.close()
                raise
            return closing(host)

        def denied(*args):
            outcome = cli(2, 'call', *args)
            self.assertEqual(outcome['reason'], 'operation_not_reviewed_or_currently_authorized')
            self.assertNotIn('response', outcome)

        self.assertEqual(cli(2, 'list')['reason'], 'private_runtime_path_missing')
        # Separate, short-lived seed writer. The public CLI only sees the reader.
        with CoreServer(root / 'db', root / 'blobs', socket_path, service_scopes={},
                        memory_authority_path=root / 'memory') as core:
            self.assertTrue(socket_path.is_socket())
            seed = bind_local_client(core, current=lambda: identity,
                                     permits=lambda _, d, op: (d, op) == CAPABILITIES['record_task'])
            try:
                result = seed.tool('record_task', {'title': title, 'request_key': 'cli-seed'})
                self.assertTrue(result['data']['applied'])
            finally:
                core.tool_authority.revoke(seed.binding_ref)
            with bind_reader():
                self.assertEqual(cli(0, 'list')['operations'], ['get_tasks'])
                reply = cli(0, 'call', 'get_tasks')
                self.assertEqual(reply['operation'], 'get_tasks')
                self.assertEqual([t['title'] for t in reply['response']['data']['undated']], [title])
                denied('record_task', '--args-json', '{"title":"must not write","request_key":"denied"}')
                identity = replace(identity, generation=2)
                self.assertEqual(cli(0, 'list')['operations'], [])
                denied('get_tasks')  # Still holds the generation-1 receipt.
            with bind_reader() as successor:
                self.assertEqual(cli(0, 'list')['operations'], ['get_tasks'])
                core.tool_authority.revoke(successor.reference)
                denied('get_tasks')  # Independent explicit revocation of a fresh grant.

        self.assertFalse(socket_path.exists())
        self.assertEqual(cli(3, 'list')['state'], 'unavailable')
        with closing(sqlite3.connect((root/'db').as_uri() + '?mode=ro', uri=True)) as db:
            self.assertEqual(db.execute('SELECT title FROM tasks').fetchall(), [(title,)])
