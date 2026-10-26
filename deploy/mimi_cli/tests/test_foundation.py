"""Bounded E local construction checks; not deployment/acceptance probes."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ARTIFACTS = Path('/tmp/assisthub-qle-20261007/E')
REPO = Path(__file__).resolve().parents[3]


def desired():
    return {
        'version': 1, 'profile': 'synthetic', 'timezone': 'Asia/Kuala_Lumpur',
        'model': {'provider': 'synthetic', 'model': 'test',
                  'credential_ref': {'file': '/nonexistent/synthetic-key', 'key': 'API_KEY'}},
        'lark': {'enabled': False}, 'google_accounts': [],
        'memory': {'owner_ref': 'synthetic-owner', 'owner_user_id': 'synthetic-user',
                   'bindings': {'opaque': {'scope': 'work:synthetic', 'read': True, 'write': True}}},
        'search_backend': 'disabled', 'packs': [],
    }


class Sandbox(unittest.TestCase):
    def setUp(self):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=ARTIFACTS)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base/'home'
        self.home.mkdir()
        self.root = self.base/'install'
        self.source = self.base/'desired.json'
        self.save(desired())
        self.env = dict(os.environ, HOME=str(self.home), HERMES_HOME=str(self.home),
                        PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(REPO/'core')+os.pathsep+str(REPO))
        # Never inherit credential values or real profile startup paths.
        self.env = {k: v for k, v in self.env.items() if not k.startswith(('ASSISTHUB_', 'GOOGLE_', 'LARK_', 'OPENAI_', 'ANTHROPIC_', 'HERMES_'))}
        self.env.update(HERMES_HOME=str(self.home), HERMES_ENABLE_PROJECT_PLUGINS='0')

    def save(self, value):
        self.source.write_text(json.dumps(value))

    def cli(self, command, *extra):
        return subprocess.run([sys.executable, '-m', 'deploy.mimi_cli', command,
                               '--root', str(self.root), *extra], cwd=REPO,
                              env=self.env, capture_output=True, text=True, timeout=15)

    def install_cli(self, *extra):
        return self.cli('install', '--config', str(self.source), *extra)


class ConfigTests(Sandbox):
    def test_canonical_selector_order_independent_of_insertion_and_scope_order(self):
        from deploy.mimi_cli.config import projections
        cfg = desired()
        grants = {
            'é': dict(scope='shared:accent', read=True, write=True),
            'a': dict(scope='shared:preferences', read=True, write=False),
            '[': dict(scope='shared:bracket', read=False, write=True),
            'Z': dict(scope='work:synthetic', read=True, write=True),
        }
        cfg['memory']['bindings'] = grants
        before = copy.deepcopy(cfg)
        first = projections(self.root, cfg)
        cfg['memory']['bindings'] = dict(reversed(list(grants.items())))
        second = projections(self.root, cfg)
        self.assertEqual(first, second)
        binding = first[(self.root/'profiles/synthetic/mimi_memory.json').resolve()][0]
        self.assertEqual(binding['read_scopes'], ['work:synthetic', 'shared:preferences', 'shared:accent'])
        self.assertEqual(binding['write_scopes'], ['work:synthetic', 'shared:bracket', 'shared:accent'])
        self.assertEqual(before['memory']['bindings'], grants)
        self.assertEqual(list(grants), ['é', 'a', '[', 'Z'])

    def test_native_provider_budget_uses_canonical_selector_priority(self):
        from deploy.mimi_cli.config import projections, write_projection
        cfg = desired()
        cfg['memory']['bindings'] = {
            'a-later': dict(scope='shared:preferences', read=True, write=False),
            'Z-priority': dict(scope='work:synthetic', read=True, write=True),
        }
        path = (self.root/'profiles/synthetic/mimi_memory.json').resolve()
        value, replacements = projections(self.root, cfg)[path]
        write_projection(path, value, expected_revision=None, replace_objects=replacements)
        env = dict(self.env, HERMES_HOME=str(path.parent), PYTHONPATH=os.pathsep.join((
            str(REPO/'deploy/hermes/plugins'), str(REPO), str(REPO/'core'),
            '/Users/run176504/.hermes/hermes-agent')))
        script = '''
import json, os
from mimi_memory.provider import MimiMemoryProvider
class SnapshotPort:
    def __init__(self, binding, scope):
        self.binding, self.scope = binding, scope
    def get_memory_snapshot(self):
        return dict(owner_ref=self.binding['owner_ref'], scope=self.scope, scope_revision='1',
            tombstones=[], facts=[dict(owner_ref=self.binding['owner_ref'], scope=self.scope,
            subject_key=str(i), version=1, lifecycle='stable', summary='x'*500) for i in range(6)])
p = MimiMemoryProvider(port_factory=SnapshotPort)
p.initialize('synthetic-budget', hermes_home=os.environ['HERMES_HOME'],
             user_id='synthetic-user', agent_identity='synthetic')
prompt = p.system_prompt_block()
records = [json.loads(line) for line in prompt.splitlines()[2:]]
assert p._ready, p.unavailable_reason()
assert records and len(prompt) <= 2000
assert all(row['scope'] == 'work:synthetic' for row in records), records
print(json.dumps(dict(scope='native_provider_synthetic_budget', ready=p._ready,
    scopes=[row['scope'] for row in records], prompt_characters=len(prompt),
    full_ready=False, runtime_activated=False)))
'''
        result = subprocess.run(['/Users/run176504/.hermes/hermes-agent/venv/bin/python', '-c', script],
            cwd=self.home, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        (ARTIFACTS/'native-budget.log').write_text(result.stdout+result.stderr+
                                                 '\nactual_exit_code='+str(result.returncode)+'\n')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(set(report['scopes']), {'work:synthetic'})
        self.assertFalse(report['full_ready'])

    def test_validate_example_and_reject_secret_literals(self):
        from deploy.mimi_cli.config import load_config, validate_config
        validate_config(load_config(REPO/'deploy/mimi.example.json'))
        for field, value in [('api_key', 'literal'), ('password', 'literal')]:
            cfg = desired()
            cfg['model'][field] = value
            with self.assertRaises(ValueError):
                validate_config(cfg)

    def test_invalid_bindings_types_scope_and_duplicates(self):
        from deploy.mimi_cli.config import validate_config
        variants = []
        for change in [{'read': 1}, {'scope': 'work:foreign'}, {'read': False, 'write': False}, {'owner_ref': 'model'}]:
            cfg = desired()
            cfg['memory']['bindings']['opaque'].update(change)
            variants.append(cfg)
        cfg = desired()
        cfg['memory']['bindings']['other'] = copy.deepcopy(cfg['memory']['bindings']['opaque'])
        variants.append(cfg)
        for cfg in variants:
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                validate_config(cfg)

    def test_duplicate_json_keys_refuse(self):
        from deploy.mimi_cli.config import load_config
        self.source.write_text('{"version":1,"version":2}')
        with self.assertRaises(ValueError):
            load_config(self.source)

    def test_projection_preserves_unrelated_nested_fields(self):
        from deploy.mimi_cli.config import write_projection, revision
        path = self.base/'projection.json'
        path.write_text(json.dumps({'model': {'runtime_budget': 9, 'provider': 'old'}, 'unrelated': {'x': 1}}))
        write_projection(path, {'model': {'provider': 'new'}}, expected_revision=revision(path))
        self.assertEqual(json.loads(path.read_text()), {'model': {'runtime_budget': 9, 'provider': 'new'}, 'unrelated': {'x': 1}})

    def test_revision_mismatch_refuses_no_overwrite(self):
        from deploy.mimi_cli.config import write_projection, revision
        path = self.base/'projection.json'
        path.write_text('{}')
        old = revision(path)
        path.write_text('{"runtime":1}')
        with self.assertRaises(ValueError):
            write_projection(path, {'owned': 1}, expected_revision=old)
        self.assertEqual(path.read_text(), '{"runtime":1}')

    def test_atomic_replace_failure_retains_original(self):
        from deploy.mimi_cli.config import write_projection, revision
        path = self.base/'projection.json'
        path.write_text('{}')
        with patch('deploy.mimi_cli.config.os.replace', side_effect=OSError('synthetic disk fault')):
            with self.assertRaises(OSError):
                write_projection(path, {'owned': 1}, expected_revision=revision(path))
        self.assertEqual(path.read_text(), '{}')
        self.assertFalse(list(self.base.glob('.projection.json.tmp-*')))

    def test_symlink_projection_refuses(self):
        from deploy.mimi_cli.config import write_projection, revision
        target = self.base/'target'
        target.write_text('{}')
        link = self.base/'projection.json'
        link.symlink_to(target)
        with self.assertRaises(ValueError):
            write_projection(link, {'owned': 1}, expected_revision=None)
        self.assertEqual(target.read_text(), '{}')

    def test_two_subprocess_writers_same_revision_only_one_commits(self):
        from deploy.mimi_cli.config import revision
        path = self.base/'projection.json'
        path.write_text('{}')
        rev = revision(path)
        code = ('import sys; from deploy.mimi_cli.config import write_projection; '
                'write_projection(sys.argv[1], {sys.argv[3]: 1}, expected_revision=sys.argv[2])')
        processes = [subprocess.Popen([sys.executable, '-c', code, str(path), rev, name],
                      cwd=REPO, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for name in ('first', 'second')]
        outcomes = [p.communicate(timeout=10) for p in processes]
        self.assertEqual(sorted(p.returncode == 0 for p in processes), [False, True], outcomes)
        self.assertEqual(len(json.loads(path.read_text())), 1)


class InstallTests(Sandbox):
    def test_native_json_projection_preserves_unrelated_fields(self):
        self.assertEqual(self.install_cli().returncode, 0)
        path = self.root/'profiles/synthetic/config.yaml'
        value = json.loads(path.read_text())
        value['memory']['max_entry_chars'] = 777
        value['terminal'] = {'timeout': 21}
        path.write_text(json.dumps(value))
        cfg = desired()
        cfg['model']['model'] = 'changed'
        self.save(cfg)
        self.assertEqual(self.install_cli().returncode, 0)
        updated = json.loads(path.read_text())
        self.assertEqual(updated['memory']['max_entry_chars'], 777)
        self.assertEqual(updated['terminal']['timeout'], 21)
        self.assertEqual(updated['model']['default'], 'changed')

    def test_existing_non_json_native_yaml_refuses_without_overwrite(self):
        self.assertEqual(self.install_cli().returncode, 0)
        path = self.root/'profiles/synthetic/config.yaml'
        raw = 'memory:\n  provider: builtin\nterminal:\n  timeout: 21\n'
        path.write_text(raw)
        self.assertNotEqual(self.install_cli().returncode, 0)
        self.assertEqual(path.read_text(), raw)

    def test_actual_module_install_idempotent_empty_home(self):
        first = self.install_cli()
        self.assertEqual(first.returncode, 0, first.stderr+first.stdout)
        before = {p.relative_to(self.root): (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob('*') if p.is_file()}
        second = self.install_cli()
        self.assertEqual(second.returncode, 0, second.stdout+second.stderr)
        after = {p.relative_to(self.root): (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(list(self.home.iterdir()), [])
        result = json.loads(first.stdout)
        self.assertEqual(result['effects'], 'planned')
        self.assertFalse((self.root/'data/core.sqlite3').exists())
        self.assertIn('ASSISTHUB_CORE_MEMORY_CONFIG', (self.root/'units/mimi-core.service').read_text())

    def test_native_binding_files_match_server_grants(self):
        self.assertEqual(self.install_cli().returncode, 0)
        sys.path.insert(0, str(REPO/'deploy/hermes/plugins'))
        from mimi_memory.core_port import read_binding, validate_socket_binding
        from assisthub_core.memory_service import validate_memory_bindings
        home = self.root/'profiles/synthetic'
        binding = read_binding(home)
        transport = validate_socket_binding(binding)
        server = json.loads((self.root/'config/core-memory.json').read_text())['memory_bindings']
        self.assertEqual(validate_memory_bindings(server), server)
        for scope, grant in transport['selectors'].items():
            self.assertEqual(server[grant['selector']], dict(owner_ref=binding['owner_ref'], scope=scope, read=grant['read'], write=grant['write']))
        self.assertEqual((home/'mimi_memory.json').stat().st_mode & 0o777, 0o600)

    def test_preserves_unknown_fields_and_owned_change(self):
        self.assertEqual(self.install_cli().returncode, 0)
        target = self.root/'config/hermes-projection.json'
        value = json.loads(target.read_text())
        value.update(runtime={'counter': 42})
        value['model']['runtime_field'] = 'keep'
        target.write_text(json.dumps(value))
        cfg = desired()
        cfg['model']['model'] = 'changed'
        self.save(cfg)
        self.assertEqual(self.install_cli().returncode, 0)
        value = json.loads(target.read_text())
        self.assertEqual(value['runtime'], {'counter': 42})
        self.assertEqual(value['model']['runtime_field'], 'keep')
        self.assertEqual(value['model']['model'], 'changed')

    def test_explicit_fake_effects_and_partial_failure_receipt(self):
        result = self.install_cli('--executor', 'fake', '--fake-fail', 'daemon-reload')
        self.assertNotEqual(result.returncode, 0)
        report = json.loads((self.root/'rollback-install.json').read_text())
        self.assertEqual(report['state'], 'partial')
        self.assertEqual(report['failed_effect'], 'daemon-reload')
        self.assertFalse((self.root/'data/core.sqlite3').exists())
        rerun = self.install_cli('--executor', 'fake')
        self.assertEqual(rerun.returncode, 0, rerun.stdout+rerun.stderr)
        self.assertEqual(json.loads(rerun.stdout)['effects'], 'simulated')
        self.assertFalse((self.root/'rollback-install.json').exists())

    def test_reject_invalid_config_before_root_creation(self):
        cfg = desired()
        cfg['memory']['bindings'] = {}
        self.save(cfg)
        self.assertNotEqual(self.install_cli().returncode, 0)
        self.assertFalse(self.root.exists())

    def test_root_symlink_refuses(self):
        target = self.base/'outside'
        target.mkdir()
        self.root.symlink_to(target, target_is_directory=True)
        self.assertNotEqual(self.install_cli().returncode, 0)
        self.assertEqual(list(target.iterdir()), [])

    def test_existing_invalid_exact_projection_refuses(self):
        self.assertEqual(self.install_cli().returncode, 0)
        path = self.root/'profiles/synthetic/mimi_memory_transport.json'
        value = json.loads(path.read_text())
        value['runtime_unowned'] = 1
        path.write_text(json.dumps(value))
        result = self.install_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(path.read_text())['runtime_unowned'], 1)

    def test_removed_selector_and_account_never_survive_recompile(self):
        cfg = desired()
        cfg['memory']['bindings']['shared-old'] = dict(scope='shared:old', read=True, write=False)
        self.save(cfg)
        self.assertEqual(self.install_cli().returncode, 0)
        self.save(desired())
        self.assertEqual(self.install_cli().returncode, 0)
        server = json.loads((self.root/'config/core-memory.json').read_text())
        transport = json.loads((self.root/'profiles/synthetic/mimi_memory_transport.json').read_text())
        self.assertEqual(set(server['memory_bindings']), {'opaque'})
        self.assertEqual(set(transport['selectors']), {'work:synthetic'})

    def test_existing_unsafe_root_refuses_before_config_writes(self):
        self.root.mkdir(mode=0o755)
        result = self.install_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root/'config').exists())


class ObservationTests(Sandbox):
    def test_native_projection_drift_reported(self):
        self.assertEqual(self.install_cli().returncode, 0)
        path = self.root/'profiles/synthetic/config.yaml'
        value = json.loads(path.read_text())
        value['memory']['provider'] = 'builtin'
        path.write_text(json.dumps(value))
        report = json.loads(self.cli('doctor').stdout)
        self.assertEqual(report['checks']['native_profile']['state'], 'invalid')

    def test_checkout_cli_without_core_pythonpath_observes_install(self):
        self.env['PYTHONPATH'] = str(REPO)
        self.assertEqual(self.install_cli().returncode, 0)
        report = json.loads(self.cli('doctor').stdout)
        self.assertEqual(report['checks']['database']['state'], 'missing')

    def test_missing_install_truthful_status(self):
        result = self.cli('status')
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'unknown')
        self.assertFalse(self.root.exists())

    def test_doctor_fails_missing_db_socket_auth_and_linux(self):
        self.assertEqual(self.install_cli().returncode, 0)
        result = self.cli('doctor')
        self.assertNotEqual(result.returncode, 0)
        checks = json.loads(result.stdout)['checks']
        self.assertEqual(checks['database']['state'], 'missing')
        self.assertEqual(checks['socket']['state'], 'missing')
        self.assertEqual(checks['provider']['state'], 'missing')
        self.assertNotEqual(checks['linux_service']['state'], 'healthy')

    def test_metadata_valid_not_oauth_success_and_stale_refuses(self):
        cfg = desired()
        metadata = self.base/'oauth-metadata.json'
        cred = self.base/'credential'
        cred.write_text('synthetic placeholder')
        cfg['google_accounts'] = [{'id': 'synthetic', 'metadata_ref': str(metadata),
                                  'credential_ref': {'file': str(cred), 'key': 'refresh_token'},
                                  'required_scopes': ['calendar.readonly']}]
        metadata.write_text(json.dumps({'scopes': ['calendar.readonly'], 'expires_at': '2099-01-01T00:00:00Z', 'revoked': False}))
        self.save(cfg)
        self.assertEqual(self.install_cli().returncode, 0)
        report = json.loads(self.cli('doctor').stdout)
        self.assertEqual(report['checks']['google:synthetic']['state'], 'unverified')
        metadata.write_text(json.dumps({'scopes': ['calendar.readonly'], 'expires_at': '2000-01-01T00:00:00Z', 'revoked': False}))
        self.assertEqual(json.loads(self.cli('status').stdout)['checks']['google:synthetic']['state'], 'stale')

    def test_actual_schema_and_socket_read_only_memory(self):
        from assisthub_core.server import CoreServer
        self.assertEqual(self.install_cli().returncode, 0)
        bindings = json.loads((self.root/'config/core-memory.json').read_text())['memory_bindings']
        server = CoreServer(self.root/'data/core.sqlite3', self.root/'data/blobs', self.root/'run/core.sock',
                            host_socket_path=self.root/'run/host.sock', memory_bindings=bindings)
        server.start()
        self.addCleanup(server.stop)
        result = self.cli('doctor')
        checks = json.loads(result.stdout)['checks']
        self.assertEqual(checks['database']['state'], 'healthy')
        self.assertEqual(checks['socket']['state'], 'healthy')
        self.assertEqual(checks['public_socket']['state'], 'healthy')
        self.assertEqual(checks['memory:opaque']['state'], 'healthy')
        self.assertNotEqual(result.returncode, 0)  # Missing provider; constructor is not installed main.

    def test_unconfigured_constructor_socket_is_not_memory_success(self):
        from assisthub_core.server import CoreServer
        self.assertEqual(self.install_cli().returncode, 0)
        server = CoreServer(self.root/'data/core.sqlite3', self.root/'data/blobs', self.root/'run/core.sock',
                            host_socket_path=self.root/'run/host.sock')
        server.start()
        self.addCleanup(server.stop)
        check = json.loads(self.cli('doctor').stdout)['checks']['memory:opaque']
        self.assertEqual(check['state'], 'unavailable')

    def test_schema_mismatch_and_binding_drift(self):
        import sqlite3
        self.assertEqual(self.install_cli().returncode, 0)
        db = self.root/'data/core.sqlite3'
        with sqlite3.connect(db) as conn:
            conn.execute('create table schema_meta(key text, value text)')
            conn.execute("insert into schema_meta values ('schema_version','999')")
        path = self.root/'profiles/synthetic/mimi_memory.json'
        value = json.loads(path.read_text())
        value['owner_ref'] = 'foreign'
        path.write_text(json.dumps(value))
        checks = json.loads(self.cli('doctor').stdout)['checks']
        self.assertEqual(checks['database']['state'], 'incompatible')
        self.assertEqual(checks['bindings']['state'], 'invalid')

    def test_doctor_does_not_leak_credential_values(self):
        cfg = desired()
        credential = self.base/'provider-secret'
        credential.write_text('DO-NOT-PRINT-THIS-SECRET')
        cfg['model']['credential_ref']['file'] = str(credential)
        self.save(cfg)
        self.assertEqual(self.install_cli().returncode, 0)
        result = self.cli('doctor')
        self.assertNotIn('DO-NOT-PRINT', result.stdout+result.stderr)
        self.assertEqual(json.loads(result.stdout)['checks']['provider']['state'], 'unverified')

    def test_stale_socket_is_unavailable_not_healthy(self):
        import socket
        self.assertEqual(self.install_cli().returncode, 0)
        handle = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        handle.bind(str(self.root/'run/host.sock'))
        handle.close()
        self.assertEqual(json.loads(self.cli('status').stdout)['checks']['socket']['state'], 'unavailable')

    def test_oauth_missing_scopes_revocation_and_absent_metadata(self):
        from deploy.mimi_cli.doctor import _oauth
        from datetime import datetime, timezone
        cred = self.base/'credential'
        cred.write_text('synthetic')
        metadata = self.base/'metadata.json'
        account = dict(credential_ref={'file': str(cred), 'key': 'token'},
                       metadata_ref=str(metadata), required_scopes=['required'])
        now = datetime.now(timezone.utc)
        self.assertEqual(_oauth(account, now)['state'], 'missing')
        metadata.write_text(json.dumps(dict(scopes=[], revoked=False, expires_at='2099-01-01T00:00:00Z')))
        self.assertEqual(_oauth(account, now)['reason'], 'oauth_required_scopes_missing')
        metadata.write_text(json.dumps(dict(scopes=['required'], revoked=True, expires_at='2099-01-01T00:00:00Z')))
        self.assertEqual(_oauth(account, now)['state'], 'revoked')

    def test_status_never_reuses_previous_socket_health(self):
        from assisthub_core.server import CoreServer
        self.assertEqual(self.install_cli().returncode, 0)
        server = CoreServer(self.root/'data/core.sqlite3', self.root/'data/blobs', self.root/'run/core.sock',
                            host_socket_path=self.root/'run/host.sock')
        server.start()
        try:
            self.assertEqual(json.loads(self.cli('status').stdout)['checks']['socket']['state'], 'healthy')
        finally:
            server.stop()
        self.assertEqual(json.loads(self.cli('status').stdout)['checks']['socket']['state'], 'missing')


if __name__ == '__main__':
    unittest.main()
