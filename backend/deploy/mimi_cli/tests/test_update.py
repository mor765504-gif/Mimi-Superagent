"""Actual installed synthetic Core updates and bounded ownership failure probes."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
ARTIFACTS = Path(os.environ.get('MIMI_TEST_ARTIFACTS', '/tmp/assisthub-vnext18/B15/update')).resolve()


class UpdateTests(unittest.TestCase):
    def full_inputs(self):
        from deploy.mimi_cli.tests.test_b15_composition import evidence
        from deploy.mimi_cli.tests.test_recovery import FullRecoveryTests
        self.target = self.base/'restored'
        from assisthub_core.server import _RecoveryTargetStore
        from assisthub_core.memory_service import preflight_host_memory, bind_host_memory
        from deploy.mimi_cli.recovery import _memory_contract
        ports = FullRecoveryTests.ports(self)
        memory = ports['memory']
        domain_fence = memory.snapshot_fence

        @contextmanager
        def current_memory_fence(**kwargs):
            # Domain ports remain contract fakes. Core uses its real current
            # authority, opened lazily after ingress is fenced by backup_full.
            db, blobs = self.root/'data/core.sqlite3', self.root/'data/blobs'
            self.assertFalse(preflight_host_memory(db, blobs))
            with _RecoveryTargetStore(db, blobs) as store:
                bind_host_memory(store, provision=False)
                memory.core_contract = _memory_contract()
                with domain_fence(**kwargs) as ticket:
                    yield ticket

        memory.snapshot_fence = current_memory_fence
        return dict(lifecycle_ports=ports, composition_evidence=evidence())

    def test_failed_real_child_health_rolls_back_owned_leaves_retaining_new_db_write(self):
        from deploy.mimi_cli.update import update, observe_update_health
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        def lose_child(root, **kwargs):
            process = kwargs['process']
            with self.db() as conn:
                conn.execute("INSERT INTO update_probe VALUES ('after-real-switch')")
            path = self.root/'config/hermes-projection.json'
            obj = json.loads(path.read_text())
            obj['model']['runtime_counter'] = 91
            path.write_text(json.dumps(obj))
            process.terminate()
            process.wait(timeout=5)
            return observe_update_health(root, **kwargs)  # Real exited child refusal.
        with patch('deploy.mimi_cli.update.observe_update_health', side_effect=lose_child):
            report = update(self.root, self.config, self.backup, synthetic_core=True)
        self.assertEqual(report['state'], 'rolled_back', report)
        self.assertTrue(report['probe_process_stopped'])
        self.assertEqual(self.receipt.read_bytes(), receipt)
        with self.db() as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(), [('before',), ('after-real-switch',)])
        with sqlite3.connect(self.backup/'core.db') as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(), [('before',)])
        path = self.root/'config/hermes-projection.json'
        obj = json.loads(path.read_text())
        self.assertEqual(obj['model']['runtime_counter'], 91)
        self.assertEqual(obj['model']['model'], 'old-synthetic')
        for name,data in before.items():
            if name != 'config/hermes-projection.json':
                # Projection JSON key formatting can change while owned leaves restore.
                if json.loads(receipt)['files'][name]['kind']=='projection':
                    self.assertEqual(json.loads((self.root/name).read_text()), json.loads(data))
                else:
                    self.assertEqual((self.root/name).read_bytes(), data)

    def test_actual_child_health_same_fence_excludes_install_and_uninstall(self):
        from deploy.mimi_cli.update import update, observe_update_health
        def probe(root, **kwargs):
            command = [sys.executable,'-m','deploy.mimi_cli','install','--root',str(root),
                       '--config',str(root/'config/desired.json')]
            competitor = subprocess.Popen(command,cwd=REPO,env=self.env,stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    competitor.communicate(timeout=0.3)
                removal = self.cli('uninstall','--inventory',str(self.receipt),installed=True)
                self.assertNotEqual(removal.returncode,0)
                self.assertEqual(json.loads(removal.stdout)['reason'],'runtime_or_install_writer_active')
                return observe_update_health(root,**kwargs)
            finally:
                if competitor.poll() is None:
                    competitor.terminate()
                out,err = competitor.communicate(timeout=5)
                (self.logs/'competing-install.log').write_text('command='+json.dumps(command)+'\n'+out+err+
                    '\nexpected_fence_wait=true\nactual_exit_code='+str(competitor.returncode)+'\n')
        with patch('deploy.mimi_cli.update.observe_update_health',side_effect=probe):
            report = update(self.root,self.config,self.backup,synthetic_core=True)
        self.assertEqual(report['state'],'updated_local_core',report)

    def test_independent_actual_cli_addition_commits_same_receipt(self):
        path = self.root/'app/deploy/mimi_cli/update.py'
        value = json.loads(self.receipt.read_text())
        del value['files']['app/deploy/mimi_cli/update.py']
        self.receipt.write_text(json.dumps(value))
        path.unlink()  # Bounded synthetic legacy installation, source unchanged.
        result = self.cli('update','--synthetic-core')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(json.loads(self.receipt.read_text())['files']['app/deploy/mimi_cli/update.py']['revision'],
                         hashlib.sha256(path.read_bytes()).hexdigest())

    def test_actual_self_source_new_unreceipted_bytes_refuse(self):
        value = json.loads(self.receipt.read_text())
        del value['files']['app/deploy/mimi_cli/update.py']
        self.receipt.write_text(json.dumps(value))
        original = self.receipt.read_bytes()
        result = self.cli('update','--synthetic-core',installed=True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.receipt.read_bytes(),original)

    def test_synthetic_stop_failure_invalidates_instead_of_old_receipt(self):
        from deploy.mimi_cli.update import update,_stop_synthetic_core
        def stop(process, **kwargs):
            _stop_synthetic_core(process,**kwargs)
            raise ValueError('synthetic_stop_control_failure')
        with patch('deploy.mimi_cli.update._stop_synthetic_core',side_effect=stop):
            report = update(self.root,self.config,self.backup,synthetic_core=True)
        self.assertEqual(report['state'],'recovery_required',report)
        self.assertEqual(report['ownership_state'],'invalidated')
        self.assertFalse(self.receipt.exists())
        self.assertTrue(report['probe_process_stopped'])

    def test_synthetic_commit_fence_failure_invalidates(self):
        from contextlib import contextmanager
        from deploy.mimi_cli.update import update,_lock
        calls = 0
        @contextmanager
        def fail(path, *args):
            nonlocal calls
            calls += 1
            if calls>=3:  # preflight, switch, then receipt publication
                raise ValueError('synthetic_writer_fence_failure')
            with _lock(path,*args):
                yield
        with patch('deploy.mimi_cli.update._lock',side_effect=fail):
            report = update(self.root,self.config,self.backup,synthetic_core=True)
        self.assertEqual(report['state'],'recovery_required',report)
        self.assertFalse(self.receipt.exists())

    def test_update_publication_after_replace_failure_restores_owned_and_prior_receipt(self):
        from deploy.mimi_cli.update import update
        from deploy.mimi_cli.config import write_bytes
        original, before = self.receipt.read_bytes(), self.owned_bytes()
        fired = False
        def fail(path,data,**kwargs):
            nonlocal fired
            changed = write_bytes(path,data,**kwargs)
            if path==self.receipt and not fired:
                fired = True
                raise OSError('synthetic_post_replace_failure')
            return changed
        with patch('deploy.mimi_cli.install.write_bytes',side_effect=fail):
            report = update(self.root,self.config,self.backup,synthetic_core=True)
        self.assertTrue(fired)
        self.assertEqual(report['state'],'rolled_back',report)
        self.assertEqual(self.receipt.read_bytes(),original)
        for name,data in before.items():
            if json.loads(original)['files'][name]['kind']=='projection':
                self.assertEqual(json.loads((self.root/name).read_text()),json.loads(data))
            else:
                self.assertEqual((self.root/name).read_bytes(),data)

    def test_schema_change_after_snapshot_refuses_switch_without_migration_or_restore(self):
        from deploy.mimi_cli.update import update, _snapshot_core
        from assisthub_core import contracts
        receipt = self.receipt.read_bytes()
        def changed_schema(root, destination):
            snapshot = _snapshot_core(root, destination)
            with self.db() as conn:
                conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'",
                             (str(contracts.SCHEMA_VERSION+1),))
                conn.execute("INSERT INTO update_probe VALUES ('after-snapshot')")
            return snapshot
        with patch('deploy.mimi_cli.update._snapshot_core', side_effect=changed_schema), \
                patch('deploy.mimi_cli.update.apply_install', side_effect=AssertionError('stale switch')):
            report = update(self.root, self.config, self.backup, synthetic_core=True)
        self.assertEqual(report['reason'], 'core_source_schema_changed', report)
        self.assertFalse(report['switched'])
        self.assertFalse(report['migration_attempted'])
        self.assertEqual(self.receipt.read_bytes(), receipt)
        with self.db() as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(),
                             [('before',), ('after-snapshot',)])
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                             str(contracts.SCHEMA_VERSION+1))

    def test_snapshot_child_owns_core_writer_fence_and_core_still_refuses_unbound_backup(self):
        from deploy.mimi_cli.update import _snapshot_core, _run_installed
        direct = self.process([sys.executable, '-c', """
import sys
from assisthub_core.backup import snapshot
snapshot(*sys.argv[1:])
""", str(self.root/'data/core.sqlite3'), str(self.root/'data/blobs'),
            str(self.base/'unbound-backup')], installed=True)
        self.assertNotEqual(direct.returncode, 0)
        self.assertIn('memory_current_authority_unavailable', direct.stderr)
        self.assertFalse((self.base/'unbound-backup').exists())
        def probe(root, script, *args, **kwargs):
            # Insert a competing real writer attempt in the installed snapshot
            # process after binding, before the actual Core snapshot call.
            script = script.replace('    manifest=snapshot(', """
    import subprocess
    competitor=subprocess.run([sys.executable,'-c',
        'import sys; from assisthub_core.store import Store; Store(*sys.argv[1:])',
        str(db),str(blobs)],capture_output=True,text=True,timeout=5)
    assert competitor.returncode != 0, competitor.stdout
    assert 'WriterLockError' in competitor.stderr, competitor.stderr
    assert guard.status()['authority_state']=='current'
    manifest=snapshot(""")
            return _run_installed(root, script, *args, **kwargs)
        with patch('deploy.mimi_cli.update._run_installed', side_effect=probe):
            report = _snapshot_core(self.root,self.backup)
        self.assertTrue(report['counts_match'])
        self.assertTrue(report['blobs_match'])

    def test_actual_installed_update_preserves_authority_and_expired_memory(self):
        from assisthub_core.memory_service import host_memory_paths
        result = self.process([sys.executable, '-c', """
import sys
from assisthub_core.server import _RecoveryTargetStore
from assisthub_core.memory_service import bind_host_memory
with _RecoveryTargetStore(sys.argv[1],sys.argv[2]) as store:
    bind_host_memory(store,provision=False)
    store.command('upsert_context',dict(subject_key='expired',summary='keep expiry',
        valid_until='2020-01-01T00:00:00Z'),owner_ref='synthetic-owner',scope='work:synthetic')
""", str(self.root/'data/core.sqlite3'), str(self.root/'data/blobs')], installed=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        controls = {p:p.read_bytes() for p in host_memory_paths(self.root/'data/core.sqlite3')}
        with self.db() as conn:
            before = conn.execute('SELECT * FROM context_items').fetchall()
        result = self.cli('update', '--synthetic-core', installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertEqual({p:p.read_bytes() for p in controls}, controls)
        with self.db() as conn, sqlite3.connect(self.backup/'core.db') as snapshot:
            self.assertEqual(conn.execute('SELECT * FROM context_items').fetchall(), before)
            self.assertEqual(snapshot.execute('SELECT * FROM context_items').fetchall(), before)
        self.assertEqual({p.name for p in self.backup.iterdir()}, {'core.db','blobs','manifest.json'})

    def test_actual_installed_update_refuses_missing_mismatched_and_quarantined_authority(self):
        from assisthub_core.memory_service import host_memory_paths
        db = self.root/'data/core.sqlite3'
        authority, control = host_memory_paths(db)
        originals = {p:p.read_bytes() for p in (authority,control)}
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        cases = ('missing_authority','missing_control','missing_both','malformed_authority',
                 'foreign_store','mismatched_epoch','quarantined','reconciling','quiescing')
        for case in cases:
            with self.subTest(case=case):
                for p, raw in originals.items():
                    p.write_bytes(raw)
                if case.startswith('missing'):
                    for p in ((authority,control) if case=='missing_both' else
                              (authority,) if case=='missing_authority' else (control,)):
                        p.unlink()
                elif case == 'malformed_authority':
                    authority.write_text('{}')
                else:
                    p = authority if case in ('foreign_store','mismatched_epoch') else control
                    value = json.loads(p.read_text())
                    if case == 'foreign_store':
                        value['store_id'] = str(self.base/'foreign.db')
                    elif case == 'mismatched_epoch':
                        value['authority_epoch'] = 'foreign-epoch'
                    else:
                        value['state'] = case.upper()
                        value['recovery_id'] = 'preserve-recovery'
                    p.write_text(json.dumps(value))
                controls = {p:p.read_bytes() if p.exists() else None for p in originals}
                db_before = db.read_bytes()
                result = self.cli('update','--synthetic-core',installed=True)
                report = json.loads(result.stdout)
                self.assertNotEqual(result.returncode,0,report)
                self.assertEqual(report['phase'],'backup',report)
                self.assertFalse(report['switched'],report)
                self.assertFalse(self.backup.exists(),report)
                self.assertEqual({p:p.read_bytes() if p.exists() else None for p in originals}, controls)
                self.assertEqual(db.read_bytes(),db_before)
                self.assertEqual(self.owned_bytes(),before)
                self.assertEqual(self.receipt.read_bytes(),receipt)
        for p, raw in originals.items():
            p.write_bytes(raw)

    def test_actual_installed_cli_synthetic_core_update(self):
        original = self.receipt.read_bytes()
        result = self.cli('update', '--synthetic-core', installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'updated_local_core')
        self.assertTrue(report['health']['accepted'])
        self.assertFalse(report['full_ready'])
        self.assertFalse(report['runtime_activated'])
        self.assertTrue(report['probe_process_stopped'])
        self.assertNotEqual(self.receipt.read_bytes(), original)
        self.assertEqual(report['health']['doctor']['checks']['provider']['state'], 'missing')
        self.assertEqual(json.loads((self.root/'config/desired.json').read_text())['model']['model'], 'new-synthetic')
        self.assertFalse((self.root/'run/host.sock').exists())

    def setUp(self):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='u-', dir=ARTIFACTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base/'r'
        self.backup = self.base/'backup'
        self.home = self.base/'home'
        self.home.mkdir()
        self.config = self.base/'desired.json'
        self.receipt = self.base/'r.ownership.json'
        self.logs = ARTIFACTS/'traces'/self.base.name
        self.logs.mkdir(parents=True)
        self.env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
                        HOME=str(self.home), HERMES_HOME=str(self.home), TMPDIR=str(self.base),
                        HERMES_ENABLE_PROJECT_PLUGINS='0', PYTHONDONTWRITEBYTECODE='1',
                        PYTHONNOUSERSITE='1', PYTHONPATH=str(REPO))
        self.config.write_text(json.dumps(dict(version=1, profile='synthetic', timezone='UTC',
            model=dict(provider='synthetic', model='old-synthetic', credential_ref=dict(file=str(self.base/'absent'), key='api_key')),
            lark=dict(enabled=False), google_accounts=[],
            memory=dict(owner_ref='synthetic-owner', owner_user_id='synthetic-user', bindings={
                'opaque':dict(scope='work:synthetic', read=True, write=True)}), search_backend='disabled', packs=[])))
        result = self.cli('install')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        # Provision a genuinely new synthetic host through the current lifecycle,
        # before test data. Never adopt an existing Store or hand-write controls.
        result = self.process([sys.executable, '-c',
            '''
import sys
from pathlib import Path
from assisthub_core.store import Store
from assisthub_core.memory_service import preflight_host_memory, bind_host_memory, host_memory_paths
db, blobs = map(Path, sys.argv[1:])
assert not db.exists()
provision = preflight_host_memory(db, blobs)
assert provision is True
with Store(db, blobs) as store:
    guard = bind_host_memory(store, provision=provision)
    assert guard.status()['state'] == 'READY'
controls = {path: path.read_bytes() for path in host_memory_paths(db)}
assert preflight_host_memory(db, blobs) is False
assert {path: path.read_bytes() for path in controls} == controls
''',
            str(self.root/'data/core.sqlite3'), str(self.root/'data/blobs')], installed=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.blob = b'synthetic reference blob'
        self.sha = hashlib.sha256(self.blob).hexdigest()
        (self.root/'data/blobs'/self.sha).write_bytes(self.blob)
        with self.db() as conn:
            conn.execute('INSERT INTO blobs VALUES (?,?,?,?)',
                         (self.sha, 'text/plain', len(self.blob), '2026-10-08T00:00:00Z'))
            conn.execute('CREATE TABLE update_probe (value TEXT)')
            conn.execute("INSERT INTO update_probe VALUES ('before')")
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'new-synthetic'
        self.config.write_text(json.dumps(config))

    def db(self):
        return sqlite3.connect(self.root/'data/core.sqlite3')

    def process(self, command, installed=False):
        env = dict(self.env)
        if installed:
            env['PYTHONPATH'] = os.pathsep.join((str(self.root/'app'), str(self.root/'app/core')))
        result = subprocess.run(command, cwd=self.home if installed else REPO, env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        (self.logs/(str(len(list(self.logs.iterdir())))+'.log')).write_text(
            'command='+json.dumps(command)+'\n'+result.stdout+result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def cli(self, operation='update', *args, installed=False):
        command = [sys.executable, '-m', 'deploy.mimi_cli', operation, '--root', str(self.root)]
        if operation in ('install', 'update'):
            command += ['--config', str(self.config)]
        if operation == 'update':
            command += ['--backup-dir', str(self.backup)]
        return self.process(command+list(args), installed)

    def owned_bytes(self):
        inventory = json.loads(self.receipt.read_text())
        return {name:(self.root/name).read_bytes() for name in inventory['files']}

    def test_actual_cli_full_backup_missing_blocks_before_switch(self):
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'blocked')
        self.assertEqual(report['phase'], 'backup')
        self.assertFalse(report['switched'])
        self.assertEqual(report['backup']['kind'], 'full_snapshot')
        self.assertEqual(report['backup']['reason'], 'full_recovery_port_unavailable')
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_actual_installed_cli_is_packaged_and_truthfully_blocked(self):
        self.assertTrue((self.root/'app/deploy/mimi_cli/update.py').is_file())
        result = self.cli(installed=True)
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['reason'], 'full_ports_required')
        self.assertEqual(report['backup']['state'], 'blocked')

    def test_actual_observation_missing_auth_and_runtime_not_healthy(self):
        from deploy.mimi_cli.update import _observe_installed
        report = _observe_installed(self.root)
        self.assertEqual(report['state'], 'degraded')
        self.assertEqual(report['checks']['provider']['state'], 'missing')
        self.assertEqual(report['checks']['socket']['state'], 'missing')
        self.assertFalse(json.loads(self.cli().stdout)['switched'])

    def test_modified_owned_code_refuses_before_backup(self):
        path = self.root/'app/deploy/mimi_cli/status.py'
        path.write_bytes(path.read_bytes()+b'\n# edited\n')
        result = self.cli(installed=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['phase'], 'prepare')
        self.assertFalse(self.backup.exists())

    def test_missing_receipt_refuses_no_backup_or_target_change(self):
        self.receipt.unlink()
        original = (self.root/'config/desired.json').read_bytes()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.backup.exists())
        self.assertEqual((self.root/'config/desired.json').read_bytes(), original)

    def test_existing_or_internal_backup_destination_refuses(self):
        self.backup.mkdir()
        marker = self.backup/'marker'
        marker.write_bytes(b'keep')
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(marker.read_bytes(), b'keep')
        self.assertNotEqual(self.cli('update', '--backup-dir', str(self.root/'data/new-backup')).returncode, 0)
        self.assertFalse((self.root/'data/new-backup').exists())

    def test_symlink_database_blob_and_root_refuse(self):
        for path in (self.root/'data/core.sqlite3', self.root/'data/blobs'/self.sha):
            original = path.read_bytes()
            outside = self.base/'outside'
            outside.write_bytes(original)
            path.unlink()
            path.symlink_to(outside)
            result = self.cli('update', '--synthetic-core')
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.backup.exists())
            self.assertEqual(outside.read_bytes(), original)
            path.unlink()
            path.write_bytes(original)
        alias = self.base/'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        self.assertNotEqual(self.cli('update', '--root', str(alias)).returncode, 0)

    def test_existing_install_and_core_writer_fences_refuse(self):
        for path in (self.root/'.install.lock', self.root/'data/core.sqlite3.lock'):
            with path.open('a+b') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertNotEqual(self.cli('update', '--synthetic-core').returncode, 0)
                self.assertFalse(self.backup.exists())

    def test_missing_blob_backup_failure_no_success_receipt_or_switch(self):
        receipt, before = self.receipt.read_bytes(), self.owned_bytes()
        (self.root/'data/blobs'/self.sha).unlink()
        result = self.cli('update', '--synthetic-core')
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['phase'], 'backup')
        self.assertEqual(report['state'], 'failed')
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(self.owned_bytes(), before)

    def test_invalid_blob_reference_never_escapes_backup_root(self):
        with self.db() as conn:
            conn.execute('UPDATE blobs SET sha256=?', ('../../outside',))
        result = self.cli('update', '--synthetic-core')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.backup.exists())

    def test_older_schema_explicit_recovery_required_no_forward_migration(self):
        from assisthub_core import contracts
        with self.db() as conn:
            conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(contracts.SCHEMA_VERSION-1),))
        result = self.cli('update', '--synthetic-core')
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['state'], 'recovery_required')
        self.assertEqual(report['phase'], 'compatibility')
        self.assertFalse(report['migration_attempted'])
        with self.db() as conn:
            self.assertEqual(int(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]), contracts.SCHEMA_VERSION-1)

    def test_newer_schema_is_incompatible_not_success(self):
        from assisthub_core import contracts
        with self.db() as conn:
            conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(contracts.SCHEMA_VERSION+1),))
        result = self.cli('update', '--synthetic-core')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['reason'], 'schema_newer_than_distribution')

    def test_runtime_unknown_fields_remain_outside_backup_and_ownership(self):
        path = self.root/'profiles/synthetic/config.yaml'
        value = json.loads(path.read_text())
        value['runtime'] = {'counter':7}
        path.write_text(json.dumps(value))
        state = self.root/'profiles/synthetic/state.json'
        state.write_bytes(b'{"outcome":"unknown","first_attempt_at":"original","retry_deadline":"original+1h"}')
        before = path.read_bytes(), state.read_bytes(), self.receipt.read_bytes()
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['backup']['kind'], 'full_snapshot')
        self.assertEqual((path.read_bytes(), state.read_bytes(), self.receipt.read_bytes()), before)
        self.assertFalse((self.backup/'profiles').exists())

    def test_data_write_during_failed_full_backup_is_never_restored(self):
        from deploy.mimi_cli.update import update
        from deploy.mimi_cli.capabilities import RecoveryOperations
        original = self.receipt.read_bytes()
        def backup(*args, **kwargs):
            with self.db() as conn:
                conn.execute("INSERT INTO update_probe VALUES ('after-backup')")
            return {'state':'blocked','scope':'full'}
        ports = RecoveryOperations(backup=backup, restore=lambda *a,**kw: None, verify=lambda *a,**kw: None)
        report = update(self.root, self.config, self.backup, operations=ports, **self.full_inputs())
        self.assertEqual(report['state'], 'blocked')
        self.assertFalse(report['switched'])
        with self.db() as conn:
            self.assertEqual(conn.execute('SELECT value FROM update_probe').fetchall(), [('before',), ('after-backup',)])
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_injected_healthy_observation_cannot_forge_update_success(self):
        from deploy.mimi_cli.update import update
        with patch('deploy.mimi_cli.update._observe_installed', return_value={'state':'healthy','checks':{}}):
            report = update(self.root, self.config, self.backup)
        self.assertEqual(report['state'], 'blocked')
        self.assertFalse(report['switched'])

    def test_receipt_change_during_full_backup_refuses_stale_plan(self):
        from deploy.mimi_cli.update import update
        from deploy.mimi_cli.capabilities import RecoveryOperations
        receipt = self.receipt.read_bytes()
        def backup(*args, **kwargs):
            self.receipt.write_bytes(receipt+b' ')
            return {'state':'blocked','scope':'full'}
        ports = RecoveryOperations(backup=backup, restore=lambda *a,**kw: None, verify=lambda *a,**kw: None)
        report = update(self.root, self.config, self.backup, operations=ports, **self.full_inputs())
        self.assertEqual(report['state'], 'failed')
        self.assertEqual(report['reason'], 'inventory_revision_conflict')
        self.assertEqual(self.receipt.read_bytes(), receipt+b' ')

    def test_existing_installer_blocks_on_callers_install_fence(self):
        command = [sys.executable, '-m', 'deploy.mimi_cli', 'install',
                   '--root', str(self.root), '--config', str(self.root/'config/desired.json')]
        receipt, before = self.receipt.read_bytes(), self.owned_bytes()
        with (self.root/'.install.lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            process = subprocess.Popen(command, cwd=REPO, env=self.env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    process.communicate(timeout=1)
            finally:
                if process.poll() is None:
                    process.terminate()
                out, err = process.communicate(timeout=5)
                (self.logs/'installer-fence-probe.log').write_text('command='+json.dumps(command)+
                    '\nexpected_wait_on_existing_fence=true\n'+out+err+'\nactual_exit_code='+str(process.returncode)+'\n')
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_identical_config_key_order_does_not_plan_owned_changes(self):
        self.config.write_text((self.root/'config/desired.json').read_text())
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['planned_changed_paths'], [])


class FullUpdateContractTests(unittest.TestCase):
    """No AF_UNIX: explicit full closure is required before a product switch."""
    setUp = UpdateTests.setUp
    cli = UpdateTests.cli
    process = UpdateTests.process
    db = UpdateTests.db
    owned_bytes = UpdateTests.owned_bytes

    full_inputs = UpdateTests.full_inputs

    def test_verified_full_backup_still_requires_product_health(self):
        from deploy.mimi_cli.update import update
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        with patch('deploy.mimi_cli.update.apply_install', side_effect=AssertionError('unsafe switch')):
            report = update(self.root, self.config, self.backup, **self.full_inputs())
        self.assertEqual(report['state'], 'blocked', report)
        self.assertEqual(report['reason'], 'declared_update_health_unavailable')
        self.assertEqual(report['backup']['state'], 'verified')
        self.assertFalse(report['switched'])
        self.assertFalse(report['runtime_activated'])
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_partial_update_switch_failure_rolls_back_code_preserves_usage_and_can_retry(self):
        from deploy.mimi_cli import install as installer
        from deploy.mimi_cli.update import update
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        target = self.root/'app/deploy/mimi_cli/status.py'
        actual_payload = installer.payload
        usage = self.root/'data/update-usage.json'
        usage.write_bytes(b'{"tokens":0}')
        def changed_payload(root, profile):
            value = actual_payload(root, profile)
            value[target] += b'\n# fixture release B\n'
            return value
        actual_write = installer.write_bytes
        def interrupt(path, data, **kwargs):
            changed = actual_write(path, data, **kwargs)
            if path == target and data.endswith(b'# fixture release B\n'):
                with self.db() as db:
                    db.execute("INSERT INTO update_probe VALUES ('during-partial-switch')")
                usage.write_bytes(b'{"tokens":29}')
                raise OSError('fixture post-write interruption')
            return changed
        with patch.object(installer, 'payload', side_effect=changed_payload), \
                patch.object(installer, 'write_bytes', side_effect=interrupt):
            report = update(self.root, self.config, self.backup, synthetic_core=True)
        self.assertEqual(report['state'], 'rolled_back', report)
        self.assertEqual(report['phase'], 'switch')
        self.assertEqual(self.receipt.read_bytes(), receipt)
        for name, data in before.items():
            if json.loads(receipt)['files'][name]['kind'] == 'projection':
                self.assertEqual(json.loads((self.root/name).read_text()), json.loads(data))
            else:
                self.assertEqual((self.root/name).read_bytes(), data)
        self.assertEqual(usage.read_bytes(), b'{"tokens":29}')
        with self.db() as db:
            self.assertEqual(db.execute('SELECT value FROM update_probe').fetchall(),
                             [('before',), ('during-partial-switch',)])
        # A fresh backup destination is required; the verified pre-switch backup remains.
        with sqlite3.connect(self.backup/'core.db') as db:
            self.assertEqual(db.execute('SELECT value FROM update_probe').fetchall(), [('before',)])
        # Deterministic retry reaches the runtime boundary after a new snapshot;
        # real child health/success belongs to UpdateTests' socket acceptance.
        with patch('deploy.mimi_cli.update._start_synthetic_core',
                   side_effect=ValueError('fixture_stop_at_runtime_boundary')):
            retried = update(self.root, self.config, self.base/'retry-backup', synthetic_core=True)
        self.assertEqual(retried['state'], 'rolled_back', retried)
        self.assertEqual(retried['phase'], 'runtime_start')
        self.assertEqual(retried['reason'], 'fixture_stop_at_runtime_boundary')
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual(usage.read_bytes(), b'{"tokens":29}')
        with self.db() as db:
            self.assertEqual(db.execute('SELECT value FROM update_probe').fetchall(),
                             [('before',), ('during-partial-switch',)])

    def test_default_update_never_uses_core_only_snapshot_when_full_ports_missing(self):
        from deploy.mimi_cli.update import update
        before = self.owned_bytes()
        receipt = self.receipt.read_bytes()
        with patch('deploy.mimi_cli.update._snapshot_core', side_effect=AssertionError('narrow fallback')):
            report = update(self.root, self.config, self.backup)
        self.assertEqual(report['state'], 'blocked', report)
        self.assertEqual(report['backup']['kind'], 'full_snapshot')
        self.assertEqual(report['reason'], 'full_ports_required')
        self.assertFalse(report['switched'])
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)

    def test_partial_full_result_never_reaches_switch(self):
        from deploy.mimi_cli.update import update
        from deploy.mimi_cli.capabilities import RecoveryOperations
        ports = RecoveryOperations(backup=lambda *a,**kw:dict(state='backed_up_core', scope='core_only'),
                              restore=lambda *a,**kw: None, verify=lambda *a,**kw: None)
        with patch('deploy.mimi_cli.update.apply_install', side_effect=AssertionError('switch')):
            report = update(self.root, self.config, self.backup, operations=ports, **self.full_inputs())
        self.assertEqual(report['state'], 'blocked', report)
        self.assertEqual(report['reason'], 'full_recovery_closure_unverified')
        self.assertFalse(report['full_ready'])


if __name__ == '__main__':
    unittest.main()
