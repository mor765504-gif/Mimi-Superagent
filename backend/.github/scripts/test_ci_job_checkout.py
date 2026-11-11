"""Synthetic directories and owned subprocesses only. No Git or runner changes."""
import importlib.util
import io
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('owner', HERE/'ci_job_checkout.py')
owner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(owner)


class CheckoutOwnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ci-checkout-test-', dir='/private/tmp' if sys.platform == 'darwin' else None)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.workspace = self.base/'workspace'; self.workspace.mkdir()
        self.state = self.base/'state'; self.state.mkdir()
        self.name = 'public-extract-123-1-ubuntu-latest'
        self.source = self.workspace/self.name

    def prepare(self):
        owner.prepare(self.workspace, self.name, self.state)

    def cleanup(self):
        owner.cleanup(self.workspace, self.name, self.state)

    def process(self, command, **kwargs):
        p = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, **kwargs)
        def stop():
            if p.poll() is None:
                p.terminate(); p.wait(timeout=10)
            p.stdout.close()
        self.addCleanup(stop)
        return p

    def test_complete_and_partial_checkout_cleanup_preserves_other_data(self):
        for git_head in ('complete', 'invalid partial HEAD'):
            with self.subTest(git_head=git_head):
                self.prepare()
                (self.source/'.git').mkdir()
                (self.source/'.git/HEAD').write_text(git_head)
                unrelated = self.workspace/'main'; unrelated.mkdir(exist_ok=True)
                (unrelated/'keep').write_text('keep')
                (self.state/'diagnostics').write_text('keep')
                self.cleanup(); self.cleanup()
                self.assertFalse(self.source.exists())
                self.assertEqual((unrelated/'keep').read_text(), 'keep')
                self.assertTrue((self.state/'diagnostics').exists())
                (self.state/'checkout.json').unlink()

    def test_preflight_refuses_without_creating_clone(self):
        with patch.object(owner.shutil.rmtree, 'avoids_symlink_attacks', False):
            with self.assertRaisesRegex(RuntimeError, 'prerequisites_missing'):
                self.prepare()
        self.assertFalse(self.source.exists())

    def test_identity_change_during_probe_refuses_deletion(self):
        self.prepare()
        moved = self.workspace/'retained'
        def probe(source):
            self.source.rename(moved)
            self.source.mkdir(mode=0o700)
        with patch.object(owner, 'assert_idle', side_effect=probe):
            with self.assertRaisesRegex(RuntimeError, 'identity_changed'):
                self.cleanup()
        self.assertTrue(self.source.exists())
        self.assertTrue(moved.exists())

    def test_refuses_existing_unowned_checkout_and_unsafe_names(self):
        self.source.mkdir(mode=0o700)
        with self.assertRaises(FileExistsError): self.prepare()
        for name in ('main', '../main', '.', '/tmp', 'public-extract-123-2-linux'):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                owner.prepare(self.workspace, name, self.state)
        self.assertTrue(self.source.exists())

    def test_refuses_symlink_workspace_source_and_replaced_inode(self):
        alias=self.base/'alias'; alias.symlink_to(self.workspace, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError,'noncanonical'): owner.prepare(alias,self.name,self.state)
        self.source.symlink_to(self.state, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError,'symlink'): self.prepare()
        self.source.unlink(); self.prepare()
        moved=self.workspace/'retained'; self.source.rename(moved); self.source.mkdir(mode=0o700)
        with self.assertRaisesRegex(RuntimeError,'identity_changed'): self.cleanup()
        self.source.rmdir(); self.source.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError,'symlink'): self.cleanup()
        self.assertTrue(moved.exists())

    def test_refuses_active_cwd_and_open_descriptor_then_cleans(self):
        self.prepare(); (self.source/'data').write_text('synthetic')
        for script, cwd in [("print('ready',flush=True); import time; time.sleep(60)", self.source),
                            ("import sys,time; f=open(sys.argv[1]); print('ready',flush=True); time.sleep(60)", self.base)]:
            p=self.process([sys.executable,'-c',script,str(self.source/'data')],cwd=cwd)
            self.assertEqual(p.stdout.readline().strip(),'ready')
            with self.assertRaisesRegex(RuntimeError,'active_checkout_resources'): self.cleanup()
            self.assertTrue(self.source.exists());p.terminate();p.wait(timeout=10)
        self.cleanup();self.assertFalse(self.source.exists())

    def test_refuses_active_executable(self):
        self.prepare()
        executable = self.source/'sleep'
        if sys.platform == 'linux':
            shutil.copyfile('/bin/sleep', executable)
            executable.chmod(0o700)
        else:
            executable.symlink_to('/bin/sleep')
        p = self.process([str(executable), '60'], cwd=self.base)
        try:
            time.sleep(0.05)
            self.assertIsNone(p.poll())
            with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
                self.cleanup()
        finally:
            p.terminate()
            p.wait(timeout=10)
        self.cleanup()

    def test_refuses_actual_mapping_after_descriptor_close(self):
        self.prepare()
        data = self.source/'mapped-data'
        data.write_bytes(b'x'*4096)
        script = "import sys,mmap,time; f=open(sys.stdin.readline().strip(),'rb'); m=mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ); f.close(); print('ready',flush=True); time.sleep(60)"
        p = self.process([sys.executable, '-c', script], cwd=self.base, stdin=subprocess.PIPE)
        p.stdin.write(str(data)+'\n')
        p.stdin.flush()
        p.stdin.close()
        self.assertEqual(p.stdout.readline().strip(), 'ready')
        with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
            self.cleanup()
        self.assertTrue(self.source.exists())
        p.terminate()
        p.wait(timeout=10)
        self.cleanup()

    def test_refuses_actual_bound_unix_socket(self):
        self.prepare()
        script = "import sys,socket,time; s=socket.socket(socket.AF_UNIX); s.bind(sys.stdin.readline().strip()); print('ready',flush=True); time.sleep(60)"
        p = self.process([sys.executable, '-c', script], cwd=self.base, stdin=subprocess.PIPE)
        p.stdin.write(str(self.source/'owned.sock')+'\n')
        p.stdin.flush()
        p.stdin.close()
        self.assertEqual(p.stdout.readline().strip(), 'ready')
        with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
            self.cleanup()
        self.assertTrue(self.source.exists())
        p.terminate()
        p.wait(timeout=10)
        self.cleanup()

    def test_actual_workflow_bootstrap_and_always_cleanup_for_partial_fetch(self):
        import yaml
        for environment in ('self-hosted', 'github-hosted'):
            for workflow, name in [('public-extract', 'public-extract-123-1-ubuntu-latest'),
                                   ('installed-student', 'installed-student-123-1-linux')]:
                with self.subTest(environment=environment, workflow=workflow):
                    doc = yaml.safe_load((HERE.parent/'workflows'/f'{workflow}.yml').read_text())
                    steps = next(iter(doc['jobs'].values()))['steps']
                    envfile = self.base/'github-env'
                    envfile.write_text('')
                    env = dict(os.environ, RUNNER_TEMP=str(self.base), GITHUB_ENV=str(envfile),
                               GITHUB_WORKSPACE=str(self.workspace), RUNNER_ENVIRONMENT='github-hosted')
                    def render(text):
                        return (text.replace('${{ github.run_id }}', '123')
                                .replace('${{ github.run_attempt }}', '1')
                                .replace('${{ matrix.os }}', 'ubuntu-latest')
                                .replace('${{ runner.environment }}', environment))
                    subprocess.run(['bash', '-eo', 'pipefail', '-c', render(steps[0]['run'])],
                                   env=env, cwd=self.workspace, check=True)
                    env['CI_CHECKOUT_OWNER'] = envfile.read_text().strip().split('=', 1)[1]
                    record = json.loads((Path(env['CI_CHECKOUT_OWNER'])/'checkout.json').read_text())
                    self.assertEqual(record['runner_environment'], environment)
                    source = self.workspace/name
                    (source/'.git').mkdir()
                    (source/'.git/HEAD').write_text('invalid-partial-fetch')
                    result = subprocess.run(['bash', '-eo', 'pipefail', '-c', render(steps[-1]['run'])],
                                            env=env, cwd=self.base, check=True, capture_output=True, text=True)
                    if environment == 'github-hosted':
                        self.assertTrue(source.exists())
                        self.assertIn('deferred_provider_teardown_owned_source', result.stdout)
                        self.assertNotIn('removed_owned_source', result.stdout)
                        shutil.rmtree(source)  # Fixture teardown, outside the helper.
                    else:
                        self.assertFalse(source.exists())
                        self.assertIn('removed_owned_source', result.stdout)

    def test_hosted_defers_with_invisible_or_active_resources_without_recursive_delete(self):
        output = io.StringIO()
        with patch.object(owner, 'assert_idle', side_effect=RuntimeError('proc_visibility_incomplete')) as probe, \
                patch.object(owner.shutil, 'rmtree', side_effect=AssertionError('unexpected deletion')) as delete, \
                redirect_stdout(output):
            owner.prepare(self.workspace, self.name, self.state, 'github-hosted')
            (self.source/'keep').write_text('synthetic')
            process = self.process([sys.executable, '-c',
                                    "import time; print('ready',flush=True); time.sleep(60)"], cwd=self.source)
            self.assertEqual(process.stdout.readline().strip(), 'ready')
            for _ in range(2):
                owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
            probe.assert_not_called()
            delete.assert_not_called()
        self.assertEqual((self.source/'keep').read_text(), 'synthetic')
        self.assertIn('fresh_owned_source provider_teardown', output.getvalue())
        self.assertEqual(output.getvalue().count('deferred_provider_teardown_owned_source'), 2)
        self.assertNotIn('removed_owned_source', output.getvalue())

    def test_unknown_environment_refuses_before_creation(self):
        for environment in ('', 'ubuntu-latest', 'hosted', None):
            with self.subTest(environment=environment), self.assertRaisesRegex(RuntimeError, 'unknown_runner'):
                owner.prepare(self.workspace, self.name, self.state, environment)
        self.assertFalse(self.source.exists())

    def test_environment_cannot_change_after_prepare(self):
        for environment, other in [('self-hosted', 'github-hosted'), ('github-hosted', 'self-hosted')]:
            owner.prepare(self.workspace, self.name, self.state, environment)
            with self.assertRaisesRegex(RuntimeError, 'environment_changed'):
                owner.cleanup(self.workspace, self.name, self.state, other)
            self.assertTrue(self.source.exists())
            shutil.rmtree(self.source)
            (self.state/'checkout.json').unlink()

    def test_legacy_receipt_keeps_persistent_policy(self):
        self.prepare()
        receipt = self.state/'checkout.json'
        record = json.loads(receipt.read_text())
        del record['runner_environment']
        receipt.write_text(json.dumps(record))
        with self.assertRaisesRegex(RuntimeError, 'checkout_environment_changed'):
            owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
        self.assertTrue(self.source.exists())
        self.cleanup()
        self.assertFalse(self.source.exists())

    def test_hosted_requires_fresh_canonical_private_owned_directory(self):
        self.source.mkdir(mode=0o700)
        with self.assertRaises(FileExistsError):
            owner.prepare(self.workspace, self.name, self.state, 'github-hosted')
        self.source.rmdir()
        alias = self.base/'alias'
        alias.symlink_to(self.workspace, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'noncanonical_workspace'):
            owner.prepare(alias, self.name, self.state, 'github-hosted')
        self.source.symlink_to(self.state, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'symlink_checkout'):
            owner.prepare(self.workspace, self.name, self.state, 'github-hosted')
        self.source.unlink()
        owner.prepare(self.workspace, self.name, self.state, 'github-hosted')
        with patch.object(owner.os, 'getuid', return_value=os.getuid()+1):
            with self.assertRaisesRegex(RuntimeError, 'unsafe_checkout_identity'):
                owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
        receipt = self.state/'checkout.json'
        record = json.loads(receipt.read_text())
        receipt.write_text(json.dumps(dict(record, source=str(self.workspace/'other'))))
        with self.assertRaisesRegex(RuntimeError, 'checkout_binding_mismatch'):
            owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
        receipt.write_text(json.dumps(record))
        self.source.chmod(0o755)
        with self.assertRaisesRegex(RuntimeError, 'unsafe_checkout_identity'):
            owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
        self.source.chmod(0o700)
        moved = self.workspace/'retained'
        self.source.rename(moved)
        self.source.mkdir(mode=0o700)
        with self.assertRaisesRegex(RuntimeError, 'checkout_identity_changed'):
            owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
        self.source.rmdir()
        self.source.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'symlink_checkout'):
            owner.cleanup(self.workspace, self.name, self.state, 'github-hosted')
        self.assertTrue(moved.exists())

    def test_cli_requires_explicit_context_even_with_hosted_environment_variable(self):
        env = dict(os.environ, RUNNER_ENVIRONMENT='github-hosted')
        result = subprocess.run([sys.executable, str(HERE/'ci_job_checkout.py'), 'prepare',
                                 str(self.workspace), self.name, str(self.state)], env=env,
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('explicit_runner_environment_required', result.stderr)
        self.assertFalse(self.source.exists())

    def test_refuses_incomplete_resource_probe(self):
        self.prepare()
        with patch.object(owner, 'assert_idle', side_effect=RuntimeError('resource_probe_incomplete')):
            with self.assertRaisesRegex(RuntimeError,'probe_incomplete'): self.cleanup()
        self.assertTrue(self.source.exists())

    def test_symlink_inside_checkout_does_not_delete_target(self):
        self.prepare(); (self.state/'keep').write_text('keep')
        (self.source/'outside').symlink_to(self.state, target_is_directory=True)
        self.cleanup(); self.assertTrue((self.state/'keep').exists())

    def test_supervisor_stops_leftover_test_children_and_preserves_exit(self):
        self.prepare()
        child_script="import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); raise SystemExit(7)"
        p=subprocess.run([sys.executable,str(HERE/'ci_job_checkout.py'),'run',sys.executable,'-c',child_script],cwd=self.source,timeout=15)
        self.assertEqual(p.returncode,7)
        self.cleanup();self.assertFalse(self.source.exists())

    def test_cancellation_stops_owned_group_before_cleanup(self):
        self.prepare()
        p=self.process([sys.executable,str(HERE/'ci_job_checkout.py'),'run',sys.executable,'-c',
                        "import time; print('ready',flush=True); time.sleep(60)"],cwd=self.source)
        self.assertEqual(p.stdout.readline().strip(),'ready')
        p.send_signal(signal.SIGTERM);self.assertNotEqual(p.wait(timeout=15),0)
        self.cleanup();self.assertFalse(self.source.exists())

    def fake_proc(self, uid=None):
        proc = self.base/'proc'
        task = proc/'123/task/123'
        (task/'fd').mkdir(parents=True)
        uid = os.getuid() if uid is None else uid
        status = f'Uid: {uid} {uid} {uid} {uid}\nState: S (sleeping)\n'
        for path in (proc/'123', task):
            (path/'status').write_text(status)
        for path in (proc/'123', task):
            (path/'stat').write_text('123 (synthetic name) ' + ' '.join(['S'] + ['0']*18 + ['100']))
        (task/'cwd').symlink_to(self.base)
        (task/'exe').symlink_to(sys.executable)
        (task/'maps').write_text('')
        (task/'cmdline').write_bytes(b'synthetic\0')
        return proc, task

    def test_linux_fixture_private_mode_and_incomplete_visibility_preserve_source(self):
        self.prepare()
        proc, task = self.fake_proc()
        owner.linux_assert_idle(self.source, proc)
        self.source.chmod(0o755)
        with self.assertRaisesRegex(RuntimeError, 'unsafe_checkout_identity'):
            owner.linux_assert_idle(self.source, proc)
        self.source.chmod(0o700)
        (task/'maps').unlink()
        with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
            owner.linux_assert_idle(self.source, proc)
        self.assertTrue(self.source.exists())

    def test_linux_fixture_checks_cwd_exe_fd_maps_cmdline_and_inode_alias(self):
        self.prepare()
        proc, task = self.fake_proc()
        data = self.source/'data'
        data.write_text('synthetic')
        for name in ('cwd', 'exe', 'fd/5'):
            link = task/name
            prior = os.readlink(link) if link.is_symlink() else None
            if link.is_symlink(): link.unlink()
            link.symlink_to(data if name != 'cwd' else self.source)
            with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
                owner.linux_assert_idle(self.source, proc)
            link.unlink()
            if prior: link.symlink_to(prior)
        alias = self.base/'alias-data'
        os.link(data, alias)
        (task/'fd/5').symlink_to(alias)
        with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
            owner.linux_assert_idle(self.source, proc)
        (task/'fd/5').unlink()
        st = data.stat()
        (task/'maps').write_text(f'100-200 r--p 0 {os.major(st.st_dev):x}:{os.minor(st.st_dev):x} {st.st_ino} /alias\n')
        with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
            owner.linux_assert_idle(self.source, proc)
        (task/'maps').write_text('')
        (task/'cmdline').write_bytes(str(data).encode()+b'\0')
        with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
            owner.linux_assert_idle(self.source, proc)
        (task/'cmdline').write_bytes((str(self.source)+'-sibling/file').encode()+b'\0')
        owner.linux_assert_idle(self.source, proc)

    def test_linux_fixture_refuses_permission_error_and_uid_change(self):
        self.prepare()
        proc, task = self.fake_proc()
        real_open = Path.open
        def restricted(path, *args, **kwargs):
            if path == task/'maps': raise PermissionError('synthetic')
            return real_open(path, *args, **kwargs)
        with patch.object(Path, 'open', restricted):
            with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
                owner.linux_assert_idle(self.source, proc)
        (task/'status').write_text('Uid: 99999 99999 99999 99999\nState: S\n')
        with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
            owner.linux_assert_idle(self.source, proc)
        self.assertTrue(self.source.exists())

    def test_linux_fixture_does_not_read_other_uid_resources(self):
        self.prepare()
        proc, task = self.fake_proc(uid=os.getuid()+1)
        real_open = Path.open
        def restricted(path, *args, **kwargs):
            if path != proc/'123/status': raise AssertionError('unrelated resource read')
            return real_open(path, *args, **kwargs)
        with patch.object(Path, 'open', restricted):
            owner.linux_assert_idle(self.source, proc)

    def test_linux_fixture_malformed_status_and_bounds_fail_closed(self):
        self.prepare()
        proc, task = self.fake_proc()
        with patch.object(owner.time, 'monotonic', side_effect=[0, 46]):
            with self.assertRaisesRegex(RuntimeError, 'bound_exceeded'):
                owner.linux_assert_idle(self.source, proc)
        (task/'cmdline').write_bytes(b'x'*(1024*1024+1))
        with self.assertRaisesRegex(RuntimeError, 'bound_exceeded'):
            owner.linux_assert_idle(self.source, proc)
        (proc/'123/status').write_text('malformed synthetic status')
        with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
            owner.linux_assert_idle(self.source, proc)
        self.assertTrue(self.source.exists())

    def kernel_proc(self):
        self.source.mkdir(mode=0o700)
        proc, task = self.fake_proc()
        for path in (proc/'123', task):
            fields = ['S'] + ['0']*18 + ['100']
            fields[6] = str(0x00200000)
            (path/'stat').write_text('123 (synthetic) ' + ' '.join(fields))
            with (path/'status').open('a') as stream:
                stream.write('Kthread: 1\n')
        (task/'exe').unlink()
        (task/'cmdline').write_bytes(b'')
        return proc, task

    def test_kernel_absent_exe_requires_matching_classification(self):
        proc, task = self.kernel_proc()
        owner.linux_assert_idle(self.source, proc)
        for path in (proc/'123', task):
            for field, replacement in (('stat', '123 (synthetic) ' + ' '.join(['S'] + ['0']*18 + ['100'])),
                                       ('status', f'Uid: {os.getuid()} {os.getuid()} {os.getuid()} {os.getuid()}\nState: S\nKthread: 0\n'),
                                       ('status', f'Uid: {os.getuid()} {os.getuid()} {os.getuid()} {os.getuid()}\nState: S\n')):
                with self.subTest(path=path, field=field, replacement=replacement):
                    original = (path/field).read_text()
                    (path/field).write_text(replacement)
                    with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
                        owner.linux_assert_idle(self.source, proc)
                    (path/field).write_text(original)
        (task/'exe').symlink_to(self.base/'absent-executable')
        with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
            owner.linux_assert_idle(self.source, proc)
        self.assertTrue(self.source.exists())

    def test_userspace_missing_exe_still_fails(self):
        self.source.mkdir(mode=0o700)
        proc, task = self.fake_proc()
        (task/'exe').unlink()
        with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
            owner.linux_assert_idle(self.source, proc)

    def test_kernel_resource_references_still_fail(self):
        proc, task = self.kernel_proc()
        data = self.source/'data'; data.write_text('synthetic')
        for name in ('cwd', 'fd/5'):
            path = task/name
            original = os.readlink(path) if path.is_symlink() else None
            if path.is_symlink(): path.unlink()
            path.symlink_to(self.source if name == 'cwd' else data)
            with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
                owner.linux_assert_idle(self.source, proc)
            path.unlink()
            if original: path.symlink_to(original)
        st = data.stat()
        for name, content in (('maps', f'100-200 r--p 0 {os.major(st.st_dev):x}:{os.minor(st.st_dev):x} {st.st_ino} /alias\n'),
                              ('cmdline', str(data)+'\0')):
            (task/name).write_text(content)
            with self.assertRaisesRegex(RuntimeError, 'active_checkout_resources'):
                owner.linux_assert_idle(self.source, proc)
            (task/name).write_text('')
        self.assertTrue(self.source.exists())

    def test_kernel_generation_permissions_and_unknown_resources_fail(self):
        proc, task = self.kernel_proc()
        real_open = Path.open
        for path in (task/'exe', task/'maps', task/'stat', proc/'123/stat'):
            with self.subTest(denied=path):
                if path.name == 'exe':
                    real_link = owner.os.readlink
                    def denied_link(candidate, *args, **kwargs):
                        if candidate == path: raise PermissionError(13, 'synthetic')
                        return real_link(candidate, *args, **kwargs)
                    context = patch.object(owner.os, 'readlink', denied_link)
                else:
                    def denied(candidate, *args, **kwargs):
                        if candidate == path: raise PermissionError(13, 'synthetic')
                        return real_open(candidate, *args, **kwargs)
                    context = patch.object(Path, 'open', denied)
                with context, self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
                    owner.linux_assert_idle(self.source, proc)
        for changed in (proc/'123/stat', task/'stat'):
            reads = 0
            def replaced(candidate, *args, **kwargs):
                nonlocal reads
                if candidate == changed:
                    reads += 1
                    if reads >= 2:
                        with real_open(candidate, 'rb') as stream:
                            return io.BytesIO(stream.read().rsplit(b' ', 1)[0] + b' 101')
                return real_open(candidate, *args, **kwargs)
            with patch.object(Path, 'open', replaced), self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
                owner.linux_assert_idle(self.source, proc)
        for changed in (proc/'123/status', task/'status'):
            original = changed.read_text()
            def reclassified(candidate, *args, **kwargs):
                if candidate == task/'maps':
                    changed.write_text(original.replace('Kthread: 1', 'Kthread: 0'))
                return real_open(candidate, *args, **kwargs)
            with patch.object(Path, 'open', reclassified), self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
                owner.linux_assert_idle(self.source, proc)
            changed.write_text(original)
        (task/'maps').unlink()
        with self.assertRaisesRegex(RuntimeError, 'visibility_incomplete'):
            owner.linux_assert_idle(self.source, proc)
        self.assertTrue(self.source.exists())

    def test_workflow_embedded_helper_order_and_fixed_gates(self):
        import yaml
        for name in ('public-extract','installed-student'):
            doc=yaml.safe_load((HERE.parent/'workflows'/f'{name}.yml').read_text())
            steps=next(iter(doc['jobs'].values()))['steps']
            bootstrap=steps[0]['run']
            embedded=bootstrap.split("<<'CHECKOUT_OWNER'\n",1)[1].split('\nCHECKOUT_OWNER\n',1)[0]+'\n'
            self.assertEqual(embedded,(HERE/'ci_job_checkout.py').read_text())
            for step in (steps[0], steps[-1]):
                self.assertIn('\"${{ runner.environment }}\"', step['run'])
            self.assertIn('actions/checkout@11d5960a326750d5838078e36cf38b85af677262',steps[1]['uses'])
            self.assertFalse(steps[1]['with']['persist-credentials'])
            self.assertIn('always()',steps[-1]['if']);self.assertEqual(steps[-1]['working-directory'],'${{ runner.temp }}')
            self.assertIn('upload-artifact',steps[-2]['uses'])
            run=next(s['run'] for s in steps if s.get('name','').startswith('Run exactly'))
            self.assertIn('$CI_CHECKOUT_OWNER/owner.py" run',run)
            if name=='public-extract':
                self.assertIn('len(collected) != 12',run)
                self.assertIn('set(collected) != expected',run)
                self.assertIn('result.testsRun == 12 and not result.skipped',run)
            else:
                self.assertIn('collected==expected and len(collected)==5', run)
                self.assertIn('result.testsRun==5 and not result.skipped', run)


if __name__ == '__main__': unittest.main()
