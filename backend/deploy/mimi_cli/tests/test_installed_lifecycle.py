"""Finite installed lifecycle driver; socket gates run explicitly on the host.

Contract tests below need no sockets. The driver never imports checkout product
code into an installed child and never treats a missing native gate as success.
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]


def desired(base):
    return dict(version=1, profile='synthetic', timezone='UTC',
        model=dict(provider='synthetic', model='synthetic-a',
            credential_ref=dict(file=str(base/'absent-key'), key='api_key')),
        lark=dict(enabled=False), google_accounts=[],
        memory=dict(owner_ref='synthetic-owner', owner_user_id='synthetic-user',
            bindings={'writer':dict(scope='work:synthetic', read=True, write=True)}),
        search_backend='disabled', packs=[])


class FullScopeContractTests(unittest.TestCase):
    def test_standalone_full_cli_without_core_dependency_keeps_blocked_envelope(self):
        with tempfile.TemporaryDirectory(prefix='b15-standalone-', dir='/tmp') as tmp:
            base = Path(tmp).resolve()
            root = base/'root'
            root.mkdir(mode=0o700)
            env = dict(PATH='/usr/bin:/bin', HOME=str(base), PYTHONPATH=str(REPO),
                       PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
            for operation, args in (
                ('backup', ['--root', str(root), '--destination', str(base/'snapshot')]),
                ('restore', ['--offline', '--snapshot', str(base/'absent'), '--target', str(base/'restored')])):
                with self.subTest(operation=operation):
                    result = subprocess.run([sys.executable, '-m', 'deploy.mimi_cli', operation,
                        '--full', *args], cwd=base, env=env, stdin=subprocess.DEVNULL,
                        capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 1, result.stdout+result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report['state'], 'blocked')
                    self.assertEqual(report['scope'], 'full')
                    self.assertEqual(report['reason'], ('offline_restore_unavailable'
                        if operation == 'restore' else 'full_recovery_port_unavailable'))
                    self.assertFalse(report['full_ready'])
                    self.assertFalse(report['runtime_activated'])
            self.assertFalse((base/'snapshot').exists())
            self.assertFalse((base/'restored').exists())

    def test_unloadable_full_module_blocks_all_operations_without_narrow_io(self):
        import builtins
        from deploy.mimi_cli.capabilities import recovery_operation
        original = builtins.__import__
        def unavailable(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 1 and 'recovery' in fromlist:
                raise ModuleNotFoundError('synthetic missing B14 dependency')
            return original(name, globals, locals, fromlist, level)
        with patch('builtins.__import__', side_effect=unavailable):
            for operation in ('backup', 'restore', 'verify'):
                report = recovery_operation(operation)
                self.assertEqual(report['state'], 'blocked')
                self.assertEqual(report['reason'], 'full_recovery_port_unavailable')
                self.assertEqual(report['scope'], 'full')
                self.assertFalse(report['full_ready'])
                self.assertFalse(report['runtime_activated'])

    def test_incompatible_full_ports_block_without_leaking_port_errors(self):
        from deploy.mimi_cli.capabilities import RecoveryOperations, recovery_operation
        from deploy.mimi_cli.tests.test_b15_composition import boundary_ports, evidence
        def missing_dependency(*args, **kwargs):
            raise ImportError('private domain path or value')
        for operations in (object(), RecoveryOperations(lambda: {}, None, None),
                           RecoveryOperations(missing_dependency, lambda: {}, lambda: {})):
            report = recovery_operation('backup', operations=operations, root=Path('/explicit'),
                lifecycle_ports=boundary_ports(), composition_evidence=evidence())
            self.assertEqual(report['state'], 'blocked')
            self.assertEqual(report['scope'], 'full')
            self.assertFalse(report['full_ready'])
            self.assertFalse(report['runtime_activated'])
            self.assertNotIn('private domain path or value', json.dumps(report))

    def test_missing_full_ports_are_explicit_not_core_fallback(self):
        from deploy.mimi_cli.capabilities import recovery_operation
        result = recovery_operation('backup', root=Path('/nonexistent'),
                                    destination=Path('/nonexistent-snapshot'), fence=None)
        self.assertEqual(result['scope'], 'full')
        self.assertEqual(result['state'], 'blocked')
        self.assertFalse(result['full_ready'])
        self.assertFalse(result['runtime_activated'])

    def test_narrow_or_forged_success_cannot_pass_full_exit(self):
        from deploy.mimi_cli.capabilities import full_operation_succeeded
        for report in ({'state':'backed_up_core', 'scope':'core_only'},
                       {'state':'backed_up_full', 'scope':'full', 'full_ready':True},
                       {'state':'backed_up_full', 'scope':'full', 'full_ready':False,
                        'runtime_activated':False, 'activation_status':'blocked'}):
            self.assertFalse(full_operation_succeeded(report, 'backup'))

    def test_injected_full_port_requires_all_seven_verified_domains(self):
        from deploy.mimi_cli.capabilities import (FULL_DOMAINS, LIFECYCLE_DOMAINS, RecoveryOperations,
            recovery_operation, full_operation_succeeded)
        from deploy.mimi_cli.tests.test_b15_composition import boundary_ports, evidence
        report = dict(state='backed_up_full', scope='full', full_ready=False,
            runtime_activated=False, activation_status='blocked', contract_only=True,
            fingerprint={'recovery.json': 'contract_only:adapter-fixture'},
            domains={name:dict(contract='b14-domain/1', domain=name,
                store_id='contract-only:'+name, store_epoch='contract-only', files={},
                uncertain_attempts=['attempt-UNKNOWN']) for name in LIFECYCLE_DOMAINS})
        seen = []
        def backup(root, destination, **kwargs):
            seen.append(kwargs)
            return copy.deepcopy(report)
        operations = RecoveryOperations(backup=backup, restore=lambda *a, **kw: {},
                                        verify=lambda *a, **kw: {})
        ports = boundary_ports()
        inputs = dict(operations=operations, lifecycle_ports=ports, composition_evidence=evidence())
        result = recovery_operation('backup', root=Path('/explicit'),
            destination=Path('/snapshot'), fence='same-fence', **inputs)
        self.assertTrue(full_operation_succeeded(result, 'backup'))
        self.assertEqual(seen[0]['fence'], 'same-fence')
        self.assertIs(seen[0]['ports'], ports)
        self.assertNotIn('domain_bindings', seen[0])
        for domain in LIFECYCLE_DOMAINS:
            with self.subTest(missing_lifecycle_domain=domain):
                row = report['domains'].pop(domain)
                self.assertFalse(full_operation_succeeded(recovery_operation('backup', **inputs), 'backup'))
                report['domains'][domain] = row
        calls = len(seen)
        for capability in FULL_DOMAINS:
            with self.subTest(missing_capability_coverage=capability):
                coverage = evidence(); del coverage['capabilities'][capability]
                refused = recovery_operation('backup', **dict(inputs, composition_evidence=coverage))
                self.assertEqual(refused['reason'], 'full_capability_coverage_required')
                self.assertFalse(full_operation_succeeded(refused, 'backup'))
        self.assertEqual(len(seen), calls)

    def test_full_cli_missing_port_is_nonzero_and_keeps_full_scope(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from deploy.mimi_cli.__main__ import main
        with tempfile.TemporaryDirectory(prefix='b15-cli-', dir='/tmp') as tmp:
            root = Path(tmp).resolve()/'root'
            root.mkdir(mode=0o700)
            output = StringIO()
            with redirect_stdout(output):
                code = main(['backup','--full','--root',str(root),
                             '--destination',str(root.parent/'snapshot')])
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(output.getvalue())['scope'], 'full')
            self.assertFalse((root.parent/'snapshot').exists())

    def test_full_restore_route_never_authorizes_activation(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from deploy.mimi_cli.__main__ import main
        output = StringIO()
        with redirect_stdout(output):
            code = main(['restore','--full','--offline','--snapshot','/absent-snapshot',
                         '--target','/absent-target'])
        self.assertNotEqual(code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report['activation_status'], 'blocked')
        self.assertEqual(report['reason'], 'offline_restore_unavailable')
        self.assertFalse(report['full_ready'])
        self.assertFalse(report['runtime_activated'])


class InstalledOwnershipContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='b15-install-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base/'root'
        self.config = self.base/'desired.json'
        self.config.write_text(json.dumps(desired(self.base)))

    def test_finite_native_bytes_owned_but_never_authority(self):
        from deploy.mimi_cli.install import install
        from deploy.mimi_cli.payload import DISTRIBUTION_FILES
        report = install(self.root, self.config)
        inventory = json.loads(Path(report['ownership_inventory']).read_text())
        for name in ('__init__.py','plugin.yaml'):
            target = self.root/'profiles/synthetic/plugins/school_ingress'/name
            self.assertEqual(target.read_bytes(), (REPO/'deploy/hermes/plugins/school_ingress'/name).read_bytes())
            self.assertEqual(inventory['files'][str(target.relative_to(self.root))]['revision'],
                             hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertIn('adapters/secretary_school/ics_provider.py', DISTRIBUTION_FILES)
        self.assertIn('adapters/secretary_school/manual_provider.py', DISTRIBUTION_FILES)
        self.assertFalse(report['full_ready'])
        rows = {row['capability']:row for row in report['capabilities']}
        self.assertEqual(rows['Student']['consumer_status'], 'unverified')
        self.assertEqual(rows['Student']['activation_status'], 'blocked')
        self.assertTrue(rows['Student']['installed_members_verified'])

    def test_paths_and_historical_enablement_never_grant_domain_coverage(self):
        from deploy.mimi_cli.capabilities import capability_state_list
        config = desired(self.base)
        config['packs'] = ['student']
        rows = capability_state_list(self.root, config,
            declared_paths={'student_release_root':str(self.base/'release')})
        student = next(row for row in rows if row['capability']=='Student')
        self.assertFalse(student['full_ready'])
        self.assertEqual(student['consumer_status'], 'unverified')
        self.assertFalse(student['installed_members_verified'])

    def test_uninstall_owned_native_bytes_keeps_runtime_assets(self):
        from deploy.mimi_cli.install import install
        from deploy.mimi_cli.uninstall import uninstall
        report = install(self.root, self.config)
        retained = self.root/'profiles/synthetic/user-state.json'
        retained.write_text('{"user":"kept"}')
        business = self.root/'data/user-asset'
        business.write_bytes(b'kept')
        result = uninstall(self.root, Path(report['ownership_inventory']))
        self.assertEqual(result['state'], 'uninstalled')
        self.assertEqual(business.read_bytes(), b'kept')
        self.assertEqual(retained.read_text(), '{"user":"kept"}')
        self.assertFalse((self.root/'profiles/synthetic/plugins/school_ingress/__init__.py').exists())

    def test_post_commit_coverage_conflict_invalidates_receipt_without_data_rollback(self):
        from deploy.mimi_cli.install import install
        with patch('deploy.mimi_cli.capabilities.capability_state_list',
                   side_effect=ValueError('owned_install_path_missing')):
            with self.assertRaisesRegex(ValueError, 'owned_install_path_missing'):
                install(self.root, self.config)
        self.assertFalse(self.root.with_name(self.root.name+'.ownership.json').exists())
        journal = json.loads((self.root/'rollback-install.json').read_text())
        self.assertTrue(journal['recovery_required'])
        self.assertEqual(journal['failed_phase'], 'coverage')
        self.assertTrue((self.root/'app/deploy/mimi_cli/__main__.py').is_file())

    def test_reinstall_post_commit_conflict_invalidates_without_rollback_or_data_loss(self):
        from deploy.mimi_cli.install import install
        first = install(self.root, self.config)
        retained = self.root/'data/user-asset'
        retained.write_bytes(b'new user data must survive')
        config = json.loads(self.config.read_text())
        config['model']['model'] = 'synthetic-b'
        self.config.write_text(json.dumps(config))
        with patch('deploy.mimi_cli.capabilities.capability_state_list',
                   side_effect=ValueError('owned_install_path_missing')):
            with self.assertRaisesRegex(ValueError, 'owned_install_path_missing'):
                install(self.root, self.config)
        self.assertFalse(Path(first['ownership_inventory']).exists())
        journal = json.loads((self.root/'rollback-install.json').read_text())
        self.assertTrue(journal['recovery_required'])
        self.assertEqual(journal['ownership_state'], 'invalidated')
        self.assertEqual(journal['failed_phase'], 'coverage')
        self.assertEqual(retained.read_bytes(), b'new user data must survive')
        self.assertEqual(json.loads((self.root/'config/desired.json').read_text())['model']['model'],
                         'synthetic-b')


class LifecycleDriver:
    """Actual subprocesses from artifacts, independent of unittest import paths.

    ``offline`` proves final install/reinstall/remove only. ``core`` additionally
    proves A->B Core switching/rollback/restart. Neither is full product/native
    acceptance. Missing domain/native gates remain a nonzero ``product`` result.
    """
    def __init__(self, artifact_a, artifact_b, work, *, hermes_source=None, hermes_python=None):
        self.a, self.b, self.work = (self.path(p) for p in (artifact_a, artifact_b, work))
        for left, right in ((self.a,self.b),(self.a,self.work),(self.b,self.work)):
            if left.is_relative_to(right) or right.is_relative_to(left):
                raise ValueError('lifecycle_paths_overlap')
        for source in (self.a,self.b):
            if not (source/'deploy/mimi_cli/payload.py').is_file() or (source/'.git').exists():
                raise ValueError('finite_artifact_required')
        if self.work.exists() or not self.work.is_relative_to(self.path('/tmp')):
            raise ValueError('exclusive_temporary_work_root_required')
        self.work.mkdir(mode=0o700)
        self.home, self.logs = self.work/'home', self.work/'logs'
        self.home.mkdir(mode=0o700); self.logs.mkdir(mode=0o700)
        self.root = self.work/'installed'
        self.config = self.work/'desired.json'
        self.config.write_text(json.dumps(desired(self.work)))
        self.config.chmod(0o600)
        self.sequence, self.steps = 0, []
        self.children = []
        self.hermes_source, self.hermes_python = hermes_source, hermes_python

    @staticmethod
    def path(value):
        path = Path(value)
        if os.sys.platform == 'darwin' and path.parts[:2] == ('/', 'tmp'):
            path = Path('/private/tmp').joinpath(*path.parts[2:])
        if (not path.is_absolute() or '..' in path.parts or
                any(p.is_symlink() for p in (path,*path.parents))):
            raise ValueError('lifecycle_path_unsafe')
        return path

    def env(self, source=None):
        source = source or self.root/'app'
        return dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
            HOME=str(self.home), HERMES_HOME=str(self.root/'profiles/synthetic'),
            TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
            HERMES_ENABLE_PROJECT_PLUGINS='0',
            PYTHONPATH=os.pathsep.join((str(source/'core'),str(source))),
            ASSISTHUB_DB_PATH=str(self.root/'data/core.sqlite3'),
            ASSISTHUB_BLOB_DIR=str(self.root/'data/blobs'),
            ASSISTHUB_CORE_SOCKET=str(self.root/'run/core.sock'),
            ASSISTHUB_CORE_HOST_SOCKET=str(self.root/'run/host.sock'),
            ASSISTHUB_CORE_MEMORY_CONFIG=str(self.root/'config/core-memory.json'))

    def run(self, label, arguments, *, source=None, exits=(0,), native=False):
        env = self.env(source)
        python = sys.executable
        if native:
            if not self.hermes_source or not self.hermes_python:
                raise ValueError('explicit_private_native_runtime_required')
            env['PYTHONPATH'] = str(self.hermes_source)+os.pathsep+env['PYTHONPATH']
            python = str(self.hermes_python)
        command = [python,'-B',*map(str,arguments)]
        result = subprocess.run(command, cwd=self.home, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45)
        self.sequence += 1
        record = dict(label=label, command=command, cwd=str(self.home),
            pythonpath=env['PYTHONPATH'], actual_exit_code=result.returncode,
            stdout=result.stdout, stderr=result.stderr)
        (self.logs/(str(self.sequence)+'-'+label+'.json')).write_text(json.dumps(record,indent=2)+'\n')
        self.steps.append(dict(label=label, actual_exit_code=result.returncode))
        if result.returncode not in exits:
            raise ValueError('lifecycle_'+label+'_exit_failed')
        value = json.loads(result.stdout)
        if not isinstance(value,dict):
            raise ValueError('lifecycle_output_invalid')
        return value

    def cli(self, label, command, *args, source=None, exits=(0,)):
        return self.run(label, ['-m','deploy.mimi_cli',command,'--root',self.root,*args],
                        source=source, exits=exits)

    def origins(self, label, source):
        # The driver may live in the checkout; no product import may come from it.
        return self.run(label, ['-c', '''
import importlib,json,sys
from pathlib import Path
root=Path(sys.argv[1])
names=('deploy.mimi_cli.__main__','deploy.mimi_cli.update','deploy.mimi_cli.capabilities',
       'assisthub_core.server','adapters.secretary_school.core_runtime',
       'adapters.secretary_school.ics_provider','adapters.secretary_school.manual_provider')
origins={name:str(Path(importlib.import_module(name).__file__).resolve()) for name in names}
assert all(Path(p).is_relative_to(root) for p in origins.values()),origins
assert not any(Path(p).is_relative_to(Path(sys.argv[2])) for p in origins.values()),origins
print(json.dumps(dict(origins=origins)))
''',source,REPO], source=source)

    def initialize(self):
        return self.run('initialize', ['-c', '''
import json,os
from assisthub_core.store import Store
store=Store(os.environ['ASSISTHUB_DB_PATH'],os.environ['ASSISTHUB_BLOB_DIR'])
try:
    blob=store.put_blob(b'B15 retained user blob','text/plain')['sha256']
    store.conn.execute('CREATE TABLE b15_user_asset(value TEXT)')
    store.conn.execute("INSERT INTO b15_user_asset VALUES ('before')")
finally:store.close()
print(json.dumps(dict(sha256=blob)))
'''])

    def native_memory(self):
        """Actual pinned loader/provider; no provider factories or tool mocks."""
        source = self.path(self.hermes_source)
        if (not source.is_relative_to(self.path('/tmp')) or source.stat().st_mode & 0o077
                or source.stat().st_uid != os.geteuid() or (source/'.env').exists()):
            raise ValueError('private_temporary_credential_free_native_copy_required')
        env = dict(self.env(), GIT_OPTIONAL_LOCKS='0', GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL='/dev/null')
        # Read-only Git identity/readback, no index refresh or checkout mutation.
        checks = []
        for options in (['rev-parse','HEAD'],['rev-parse','--show-toplevel'],['status','--porcelain']):
            command = ['/usr/bin/git','-C',str(source),*options]
            result = subprocess.run(command,env=env,cwd=self.home,stdin=subprocess.DEVNULL,
                                    capture_output=True,text=True,timeout=15)
            if result.returncode:
                raise ValueError('private_native_pin_identity_unavailable')
            checks.append(result.stdout.strip())
        if (checks[0] != 'c07501ec411b5364e5b12b7258c25a6a4c758545'
                or Path(checks[1]) != source or checks[2]):
            raise ValueError('private_native_pin_or_clean_source_mismatch')
        (self.logs/'native-pin.json').write_text(json.dumps(dict(head=checks[0],root=checks[1],status=checks[2])))
        # Only the exact four patch targets change in this user-provided copy.
        # Patch --check first; retain its own manifest/backups and activation HOLD.
        for label,args in (('native-patch-check',['--check']),('native-patch',[])):
            self.run(label,['-c', '''
import json,sys
from pathlib import Path
from deploy.hermes.patch_hermes_student_identity import install
print(json.dumps(dict(result=install(Path(sys.argv[1]),check=sys.argv[2]=='yes'))))
''',source,'yes' if args else 'no'])
        return self.run('native-memory-consumer',['-c', '''
import inspect,json,sys
from pathlib import Path
from hermes_cli.config import load_config_readonly
from plugins.memory import find_provider_dir,load_memory_provider
from assisthub_core.core_protocol import CoreClient
root=Path(sys.argv[1]);native=Path(sys.argv[2]);home=root/'profiles/synthetic'
config=load_config_readonly();assert config['memory']['provider']=='mimi_memory'
assert find_provider_dir('mimi_memory').resolve()==home/'plugins/mimi_memory'
provider=load_memory_provider('mimi_memory');assert provider.is_available()
assert Path(inspect.getfile(type(provider))).is_relative_to(home/'plugins/mimi_memory')
from agent.memory_provider import MemoryProvider
assert Path(inspect.getfile(MemoryProvider)).is_relative_to(native)
assert Path(inspect.getfile(CoreClient)).is_relative_to(root/'app/core')
binding=json.loads((home/'mimi_memory.json').read_text())
provider.initialize('b15-native',hermes_home=str(home),user_id=binding['owner_user_id'],
    agent_identity=binding['profile'],agent_context='primary')
def tool(action,**args):
    return json.loads(provider.handle_tool_call('mimi_memory_'+action,dict(scope='work:synthetic',**args)))
first=tool('remember',subject_key='b15-style',summary='B15 native memory')
assert first['applied'];provider.on_turn_start(2,'next')
assert 'B15 native memory' in provider.system_prompt_block()
second=tool('remember',subject_key='b15-style',summary='B15 corrected',expected_revision=first['revision'])
assert second['applied'];provider.on_turn_start(3,'next')
assert 'B15 corrected' in provider.system_prompt_block()
stale=tool('remember',subject_key='b15-style',summary='stale',expected_revision=first['revision'])
assert not stale['applied'] and stale['reason']=='version_conflict'
assert tool('forget',subject_key='b15-style',expected_revision=second['revision'])['applied']
provider.on_turn_start(4,'next');assert 'B15 corrected' not in provider.system_prompt_block()
print(json.dumps(dict(native_memory='remember/correct/forget/prompt-refresh/CAS',
    provider_origin=inspect.getfile(type(provider)))))
''',self.root,source],native=True)

    def readback(self, label, sha, *, after_failure=False):
        return self.run(label, ['-c', '''
import hashlib,json,sqlite3,sys
from pathlib import Path
root=Path(sys.argv[1]);sha=sys.argv[2]
assert hashlib.sha256((root/'data/blobs'/sha).read_bytes()).hexdigest()==sha
with sqlite3.connect((root/'data/core.sqlite3').as_uri()+'?mode=ro',uri=True) as conn:
    rows=conn.execute('SELECT value FROM b15_user_asset').fetchall()
assert rows==([('before',),('after-switch',)] if sys.argv[3]=='yes' else [('before',)]),rows
print(json.dumps(dict(rows=rows,blob=sha)))
''',self.root,sha,'yes' if after_failure else 'no'])

    def start_core(self, label):
        log = (self.logs/(label+'.log')).open('w')
        process = subprocess.Popen([sys.executable,'-B','-m','assisthub_core.server'],
            cwd=self.home, env=self.env(), stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        owned = dict(process=process, log=log, sockets={})
        self.children.append(owned)
        deadline = time.monotonic()+8
        while time.monotonic()<deadline:
            if process.poll() is not None:
                raise ValueError('installed_core_start_failed')
            paths = (self.root/'run/core.sock',self.root/'run/host.sock')
            if all(p.exists() for p in paths):
                owned['sockets'] = {p:(p.stat().st_dev,p.stat().st_ino) for p in paths}
                self.run(label+'-ping',['-c', '''
import json,sys
from pathlib import Path
from assisthub_core.core_protocol import CoreClient
root=Path(sys.argv[1]);print(json.dumps({n:CoreClient(root/'run'/n).ping() for n in ('core.sock','host.sock')}))
''',self.root])
                return owned
            time.sleep(.025)
        raise ValueError('installed_core_start_timeout')

    def stop_core(self, owned):
        process = owned['process']
        if owned['log'].closed:
            return
        if process.poll() is None:
            process.terminate()
        try:
            code = process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=5)
            raise ValueError('installed_core_stop_timeout')
        finally:
            owned['log'].write('\nactual_exit_code='+str(process.returncode)+'\n')
            owned['log'].close()
        if code != 0:
            raise ValueError('installed_core_stop_failed')
        for path,stamp in owned['sockets'].items():
            if path.exists() and (path.stat().st_dev,path.stat().st_ino)==stamp:
                path.unlink()

    def execute(self, mode):
        if mode not in ('offline','core','native','product'):
            raise ValueError('lifecycle_mode_invalid')
        source = self.b if mode == 'offline' else self.a
        if mode != 'offline' and self.a == self.b:
            raise ValueError('distinct_upgrade_artifacts_required')
        self.cli('install','install','--config',self.config,source=source)
        if mode == 'offline':
            self.origins('final-installed-origins',self.root/'app')
        retained = self.initialize()['sha256']
        receipt = self.work/'installed.ownership.json'
        native_unknown = self.root/'profiles/synthetic/user-state.json'
        native_unknown.write_text('{"pending":"unknown","retry_deadline":"unchanged"}')
        if mode != 'offline':
            core = self.start_core('before-update')
            for command in ('doctor','status'):
                report = self.cli('before-'+command,command,exits=(1,))
                assert report['checks']['socket']['state']=='healthy'
                assert report['checks']['provider']['state']=='missing'
            self.stop_core(core)
            config = json.loads(self.config.read_text()); config['model']['model']='synthetic-b'
            self.config.write_text(json.dumps(config))
            result = self.cli('upgrade-b','update','--config',self.config,
                '--backup-dir',self.work/'backup-success','--synthetic-core',source=self.b)
            assert result['state']=='updated_local_core' and result['full_ready'] is False
            self.origins('upgraded-installed-origins',self.root/'app')
            old_receipt = receipt.read_bytes()
            config['model']['model']='synthetic-failed-c'
            self.config.write_text(json.dumps(config))
            # Actual child exits after a new business write; injection is the
            # failure trigger, never an injected healthy result or fake socket.
            failure = self.run('failed-health-rollback',['-c', '''
import json,sqlite3,sys
from pathlib import Path
from unittest.mock import patch
from deploy.mimi_cli.update import update,observe_update_health
root=Path(sys.argv[1])
def lose_child(root,**kwargs):
    with sqlite3.connect(root/'data/core.sqlite3') as conn:
        conn.execute("INSERT INTO b15_user_asset VALUES ('after-switch')")
    kwargs['process'].terminate();kwargs['process'].wait(timeout=5)
    return observe_update_health(root,**kwargs)
with patch('deploy.mimi_cli.update.observe_update_health',side_effect=lose_child):
    result=update(root,Path(sys.argv[2]),Path(sys.argv[3]),synthetic_core=True)
assert result['state']=='rolled_back',result
print(json.dumps(result))
''',self.root,self.config,self.work/'backup-failure'])
            assert failure['ownership_state']=='prior_preserved' and receipt.read_bytes()==old_receipt
            config['model']['model']='synthetic-b'
            self.config.write_text(json.dumps(config))
            self.readback('after-failed-upgrade',retained,after_failure=True)
            core = self.start_core('cold-restart')
            if mode in ('native','product'):
                self.native_memory()
            self.stop_core(core)
            if mode == 'product':
                # No fixture/provider/UID substitution earns this gate. This
                # explicit failure is replaced only after domain/native wiring.
                return dict(state='blocked', reason='installed_native_domain_consumer_gate_unwired',
                    full_ready=False, runtime_activated=False, activation_status='blocked',
                    scope='synthetic_core_lifecycle', steps=self.steps,
                    pending=['B07/B11/B12 installed native consumer','B14 full recovery closure'])
        same = self.cli('idempotent-reinstall','install','--config',self.config)
        assert same['changed_paths']==[]
        for command in ('doctor','status'):
            report = self.cli('stopped-'+command,command,exits=(1,))
            assert report['checks']['socket']['state']=='missing'
        self.cli('uninstall','uninstall','--inventory',receipt)
        self.readback('after-uninstall',retained,after_failure=mode!='offline')
        assert native_unknown.read_text()=='{"pending":"unknown","retry_deadline":"unchanged"}'
        assert not (self.root/'app/deploy/mimi_cli/__main__.py').exists()
        return dict(state='passed_offline_install' if mode=='offline' else 'passed_core_lifecycle',
            scope='offline_install' if mode=='offline' else
                'native_memory_core_lifecycle' if mode=='native' else 'synthetic_core_lifecycle',
            full_ready=False, runtime_activated=False, activation_status='blocked',steps=self.steps,
            pending=['native Hermes/domain consumers','B14 full recovery closure'])


def driver_main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifact-a',type=Path,required=True)
    parser.add_argument('--artifact-b',type=Path,required=True)
    parser.add_argument('--work-root',type=Path,required=True)
    parser.add_argument('--mode',choices=('offline','core','native','product'),required=True)
    parser.add_argument('--hermes-source',type=Path)
    parser.add_argument('--hermes-python',type=Path)
    args = parser.parse_args(argv)
    if args.mode in ('native','product') and (not args.hermes_source or not args.hermes_python):
        parser.error('native/product require explicit --hermes-source and --hermes-python')
    driver = None
    try:
        driver = LifecycleDriver(args.artifact_a,args.artifact_b,args.work_root,
            hermes_source=args.hermes_source,hermes_python=args.hermes_python)
        result = driver.execute(args.mode)
    except (OSError,ValueError,RuntimeError,AssertionError,subprocess.SubprocessError) as exc:
        result = dict(state='failed',error_type=type(exc).__name__,full_ready=False,
            reason=str(exc) if isinstance(exc,ValueError) and str(exc).replace('_','').isalnum() else 'lifecycle_assertion_failed')
    finally:
        if driver:
            for child in driver.children:
                try:driver.stop_core(child)
                except (OSError,ValueError,subprocess.SubprocessError):
                    result=dict(state='failed',reason='owned_child_cleanup_failed',full_ready=False)
    print(json.dumps(result,sort_keys=True))
    return 0 if result['state'] in ('passed_offline_install','passed_core_lifecycle') else 1


if __name__ == '__main__':
    if '--artifact-a' in sys.argv:
        raise SystemExit(driver_main(sys.argv[1:]))
    unittest.main()
