"""Focused synthetic module-CLI uninstall checks; no native/installed-gate rerun."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
ARTIFACTS = Path('/tmp/assisthub-qle-20261007/E/uninstall').resolve()


class UninstallTests(unittest.TestCase):
    def setUp(self):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='u-', dir=ARTIFACTS)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base/'r'
        self.home = self.base/'h'
        self.home.mkdir()
        self.config = self.base/'desired.json'
        self.inventory = self.base/'ownership.json'
        self.logs = ARTIFACTS/'traces'/self.base.name/self._testMethodName
        self.logs.mkdir(parents=True)
        self.env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
                        HOME=str(self.home), HERMES_HOME=str(self.home), TMPDIR=str(self.base),
                        HERMES_ENABLE_PROJECT_PLUGINS='0', PYTHONDONTWRITEBYTECODE='1',
                        PYTHONNOUSERSITE='1', PYTHONPATH=str(REPO))
        self.config.write_text(json.dumps(dict(version=1, profile='synthetic', timezone='UTC',
            model=dict(provider='synthetic', model='synthetic', credential_ref=dict(file=str(self.base/'absent'),key='api_key')),
            lark=dict(enabled=False), google_accounts=[],
            memory=dict(owner_ref='synthetic-owner',owner_user_id='synthetic-user',bindings={
                'opaque':dict(scope='work:synthetic',read=True,write=True)}),search_backend='disabled',packs=[])))
        result=self.cli('install', '--config', str(self.config))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def cli(self, operation, *args, installed=False):
        env=dict(self.env)
        cwd=REPO
        if installed:
            env['PYTHONPATH']=os.pathsep.join((str(self.root/'app'),str(self.root/'app/core')))
            cwd=self.home
        command=[sys.executable,'-m','deploy.mimi_cli',operation,'--root',str(self.root),*args]
        result=subprocess.run(command,cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                              capture_output=True,text=True,timeout=20)
        label=operation+'-'+str(len(list(self.logs.iterdir())))
        (self.logs/(label+'.log')).write_text('command='+json.dumps(command)+'\n'+result.stdout+result.stderr+
                                           '\nactual_exit_code='+str(result.returncode)+'\n')
        return result

    def capture(self):
        from deploy.mimi_cli.uninstall import capture_inventory
        self.inventory.write_text(json.dumps(capture_inventory(self.root,json.loads(self.config.read_text()))))
        self.inventory.chmod(0o600)

    def remove(self,*args,installed=False):
        return self.cli('uninstall','--inventory',str(self.inventory),*args,installed=installed)

    def seed_data(self):
        values={
            'data/core.sqlite3':b'synthetic-business-db', 'data/blobs/blob':b'synthetic-blob',
            'materials/original':b'synthetic-original', 'receipts/receipt.json':b'{"outcome":"unknown"}',
            'spool/item.json':b'{"pending":true}', 'profiles/synthetic/state.json':b'{"first_attempt_at":"original","retry_deadline":"original+1h"}',
            'personal/note':b'unrelated',
        }
        for name,value in values.items():
            path=self.root/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(value)
        return values

    def test_actual_default_uninstall_preserves_data_and_unrelated_fields(self):
        self.capture()
        values=self.seed_data()
        for name in ('config/hermes-projection.json','profiles/synthetic/config.yaml','profiles/synthetic/mimi_memory.json'):
            path=self.root/name
            value=json.loads(path.read_text())
            value['unrelated']={'runtime_counter':9}
            path.write_text(json.dumps(value))
        result=self.remove()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        report=json.loads(result.stdout)
        self.assertEqual(report['state'],'uninstalled')
        self.assertEqual(report['effects'],'planned')
        self.assertEqual(report['runtime_stop'],'not_executed')
        self.assertTrue(report['data_preserved'])
        self.assertFalse((self.root/'app/core/assisthub_core/server.py').exists())
        self.assertFalse((self.root/'units/mimi-core.service').exists())
        for name,value in values.items():
            self.assertEqual((self.root/name).read_bytes(),value,name)
        for name in ('config/hermes-projection.json','profiles/synthetic/config.yaml','profiles/synthetic/mimi_memory.json'):
            self.assertEqual(json.loads((self.root/name).read_text()),{'unrelated':{'runtime_counter':9}})
        self.assertTrue(self.root.exists())
        self.assertEqual(list(self.home.iterdir()),[])

    def test_installed_cli_remains_runnable_until_its_own_removal(self):
        self.capture()
        result=self.remove('--executor','fake',installed=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        report=json.loads(result.stdout)
        self.assertEqual(report['effects'],'simulated')
        self.assertEqual(report['runtime_stop'],'simulated')
        self.assertFalse((self.root/'app/deploy/mimi_cli/__main__.py').exists())
        self.assertFalse((self.root/'app/deploy/mimi_cli/uninstall.py').exists())

    def test_missing_inventory_refuses_no_removal(self):
        result=self.cli('uninstall')
        self.assertNotEqual(result.returncode,0)
        self.assertTrue((self.root/'app/core/assisthub_core/server.py').exists())
        self.assertTrue((self.root/'config/desired.json').exists())

    def test_exact_code_and_unit_edit_refuse_before_any_removal(self):
        self.capture()
        for name in ('app/core/assisthub_core/server.py','units/mimi-core.service'):
            path=self.root/name
            original=path.read_bytes()
            path.write_bytes(original+b'\n# edited\n')
            result=self.remove()
            self.assertNotEqual(result.returncode,0)
            self.assertTrue((self.root/'config/desired.json').exists())
            self.assertEqual(path.read_bytes(),original+b'\n# edited\n')
            path.write_bytes(original)

    def test_modified_owned_projection_refuses_before_removal(self):
        self.capture()
        path=self.root/'profiles/synthetic/config.yaml'
        value=json.loads(path.read_text())
        value['memory']['provider']='builtin'
        path.write_text(json.dumps(value))
        result=self.remove()
        self.assertNotEqual(result.returncode,0)
        self.assertTrue((self.root/'app/core/assisthub_core/server.py').exists())
        self.assertEqual(json.loads(path.read_text())['memory']['provider'],'builtin')

    def test_concurrent_edit_during_executor_refuses(self):
        from deploy.mimi_cli.uninstall import uninstall
        from deploy.mimi_cli.install import FakeExecutor
        self.capture()
        path=self.root/'app/core/assisthub_core/server.py'
        class Edit(FakeExecutor):
            def execute(self,effect):
                super().execute(effect)
                if effect=='daemon-reload':
                    path.write_bytes(path.read_bytes()+b'\n# concurrent\n')
        with self.assertRaises(ValueError):
            uninstall(self.root,self.inventory,executor=Edit())
        self.assertTrue((self.root/'config/desired.json').exists())
        self.assertTrue((self.root/'units/mimi-core.service').exists())

    def test_concurrently_recreated_inventory_path_refuses_before_removal(self):
        from deploy.mimi_cli.uninstall import uninstall
        from deploy.mimi_cli.install import FakeExecutor
        self.capture()
        path=self.root/'app/core/assisthub_core/server.py'
        original=path.read_bytes()
        path.unlink()
        class Recreate(FakeExecutor):
            def execute(self,effect):
                super().execute(effect)
                if effect=='daemon-reload':
                    path.write_bytes(original)
        with self.assertRaises(ValueError):
            uninstall(self.root,self.inventory,executor=Recreate())
        self.assertTrue((self.root/'config/desired.json').exists())

    def test_nested_unowned_projection_fields_survive(self):
        self.capture()
        path=self.root/'config/hermes-projection.json'
        value=json.loads(path.read_text())
        value['model']['runtime_budget']=9
        value['model']['credential_ref']['unrelated_pointer']='synthetic-reference'
        value['memory']['runtime_limit']=7
        path.write_text(json.dumps(value))
        result=self.remove()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(json.loads(path.read_text()),{
            'model':{'runtime_budget':9,'credential_ref':{'unrelated_pointer':'synthetic-reference'}},
            'memory':{'runtime_limit':7}})

    def test_fake_fail_flag_without_fake_executor_refuses(self):
        self.capture()
        self.assertNotEqual(self.remove('--fake-fail','daemon-reload').returncode,0)
        self.assertTrue((self.root/'config/desired.json').exists())

    def test_fake_effect_failure_does_not_remove_files(self):
        self.capture()
        result=self.remove('--executor','fake','--fake-fail','stop:mimi-core.service')
        self.assertNotEqual(result.returncode,0)
        self.assertTrue((self.root/'app/deploy/mimi_cli/__main__.py').exists())
        self.assertTrue((self.root/'units/mimi-core.service').exists())

    def test_executor_calls_exact_managed_effects(self):
        from deploy.mimi_cli.uninstall import uninstall
        from deploy.mimi_cli.install import FakeExecutor
        self.capture()
        executor=FakeExecutor()
        uninstall(self.root,self.inventory,executor=executor)
        self.assertEqual(executor.calls,['stop:mimi-core.service','disable:mimi-core.service',
                                         'remove:mimi-core.service','daemon-reload'])

    def test_unsafe_symlink_root_and_managed_file_refuse(self):
        self.capture()
        link=self.base/'alias'
        link.symlink_to(self.root,target_is_directory=True)
        result=subprocess.run([sys.executable,'-m','deploy.mimi_cli','uninstall','--root',str(link),
                               '--inventory',str(self.inventory)],cwd=REPO,env=self.env,stdin=subprocess.DEVNULL,
                              capture_output=True,text=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        path=self.root/'app/core/assisthub_core/server.py'
        outside=self.base/'outside.py'
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
        self.assertNotEqual(self.remove().returncode,0)
        self.assertTrue(outside.exists())
        self.assertTrue((self.root/'config/desired.json').exists())

    def test_active_core_writer_fence_and_unresolved_socket_refuse(self):
        import fcntl
        import socket
        self.capture()
        lock=self.root/'data/core.sqlite3.lock'
        with lock.open('a+b') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assertNotEqual(self.remove().returncode,0)
        handle=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        handle.bind(str(self.root/'run/host.sock'))
        handle.close()
        self.assertNotEqual(self.remove('--executor','fake').returncode,0)
        self.assertTrue((self.root/'app/core/assisthub_core/server.py').exists())

    def test_wipe_requires_second_flag_and_confirm_without_wipe_refuses(self):
        self.capture()
        values=self.seed_data()
        for flags in (('--wipe-data',),('--confirm-wipe-data',)):
            self.assertNotEqual(self.remove(*flags).returncode,0)
            for name,value in values.items():
                self.assertEqual((self.root/name).read_bytes(),value)

    def test_confirmed_wipe_only_explicit_data_roots(self):
        self.capture()
        values=self.seed_data()
        result=self.remove('--wipe-data','--confirm-wipe-data','--executor','fake')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        for name in values:
            if name.split('/')[0] in ('data','materials','receipts','spool'):
                self.assertFalse((self.root/name).exists(),name)
            else:
                self.assertEqual((self.root/name).read_bytes(),values[name])
        self.assertFalse(json.loads(result.stdout)['data_preserved'])

    def test_wipe_data_symlink_refuses_before_projection_removal(self):
        self.capture()
        outside=self.base/'outside'
        outside.write_text('preserve')
        (self.root/'data/link').symlink_to(outside)
        result=self.remove('--wipe-data','--confirm-wipe-data')
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(outside.read_text(),'preserve')
        self.assertTrue((self.root/'config/desired.json').exists())

    def test_inventory_root_binding_path_injection_and_self_capture_refuse(self):
        from deploy.mimi_cli.uninstall import capture_inventory
        self.capture()
        value=json.loads(self.inventory.read_text())
        value['files']['data/core.sqlite3']={'kind':'bytes','revision':'0'*64}
        self.inventory.write_text(json.dumps(value))
        self.assertNotEqual(self.remove().returncode,0)
        self.assertTrue((self.root/'config/desired.json').exists())
        # A source inside the target cannot establish independent byte ownership.
        with patch('deploy.mimi_cli.uninstall.distribution_root',return_value=self.root/'app'):
            with self.assertRaises(ValueError):
                capture_inventory(self.root,json.loads(self.config.read_text()))

    def test_capture_refuses_adopting_already_modified_code(self):
        from deploy.mimi_cli.uninstall import capture_inventory
        path=self.root/'app/core/assisthub_core/server.py'
        path.write_bytes(path.read_bytes()+b'\n# edited\n')
        with self.assertRaises(ValueError):
            capture_inventory(self.root,json.loads(self.config.read_text()))


if __name__=='__main__':
    unittest.main()
