import importlib.util
from pathlib import Path
import tempfile
import sys
import types
import time
import subprocess
import unittest
from unittest.mock import patch

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('mts_plugin', HERE / 'plugin/__init__.py')
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

class PluginTests(unittest.TestCase):
    def cancellation_environment(self):
        # Minimal Hermes ABI fixture; local kill acts on a real Popen handle.
        class Base:
            def __init__(self, **kwargs): pass
            def init_session(self): self._snapshot_ready = True
            def _kill_process(self, proc): proc.kill()
        modules = {}
        for name in ('agent', 'agent.terminal_env_provider', 'tools',
                     'tools.environments', 'tools.environments.base',
                     'tools.environments.base_output'):
            modules[name] = types.ModuleType(name)
        modules['agent.terminal_env_provider'].TerminalEnvironmentProvider = object
        modules['tools.environments.base'].BaseEnvironment = Base
        modules['tools.environments.base'].FileFetchError = RuntimeError
        modules['tools.environments.base_output']._popen_bash = subprocess.Popen
        with patch.dict(sys.modules, modules), patch.object(plugin, 'default_profile', return_value=True):
            return plugin.provider().create_environment(cwd='/workspace', timeout=120)

    def test_remote_cancel_nonzero_is_reported_and_local_ssh_is_reaped(self):
        self.check_remote_cancel_failure('exit 23')

    def test_remote_cancel_timeout_is_reported_and_local_ssh_is_reaped(self):
        self.check_remote_cancel_failure('exec sleep 60', timeout=.05)

    def test_remote_cancel_success_also_reaps_local_ssh(self):
        self.check_remote_cancel_failure('exit 0', expect_error=False)

    def test_remote_cancel_spawn_failure_reports_unconfirmed_and_reaps_local_ssh(self):
        self.check_remote_cancel_failure('exit 0', spawn_error=True)

    def check_remote_cancel_failure(self, control_script, timeout=None, expect_error=True, spawn_error=False):
        env = self.cancellation_environment()
        real_run = subprocess.run
        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / 'late'
            ready = Path(d) / 'ready'
            script = ('import time; from pathlib import Path; '
                      f'Path({str(ready)!r}).touch(); time.sleep(.5); '
                      f'Path({str(output)!r}).write_text("late")')
            proc = subprocess.Popen([sys.executable, '-c', script])
            proc._mts_token = 'a' * 32
            def cleanup():
                if proc.poll() is None: proc.kill()
                proc.wait(timeout=3)
            self.addCleanup(cleanup)
            deadline = time.monotonic() + 3
            while not ready.exists():
                self.assertLess(time.monotonic(), deadline, 'local SSH fixture failed to start')
                time.sleep(.01)
            def control(*args, **kwargs):
                if spawn_error: raise OSError('injected control spawn failure')
                if timeout is not None: kwargs['timeout'] = timeout
                return real_run(*args, **kwargs)
            with patch.object(plugin, 'ssh_args', return_value=['/bin/sh', '-c', control_script]), \
                 patch.object(plugin.subprocess, 'run', side_effect=control):
                if expect_error:
                    with self.assertRaisesRegex(RuntimeError, 'remote cancellation.*unconfirmed') as error:
                        env._kill_process(proc)
                    if timeout is not None:
                        self.assertIsInstance(error.exception.__cause__, subprocess.TimeoutExpired)
                    elif spawn_error:
                        self.assertIsInstance(error.exception.__cause__, OSError)
                    else:
                        self.assertIn('control exit 23', str(error.exception))
                else:
                    env._kill_process(proc)
            self.assertIsNotNone(proc.returncode, 'local SSH handle was not reaped')
            time.sleep(.6)
            self.assertFalse(output.exists(), 'local SSH fixture survived cancellation')

    def test_ssh_ignores_canary_config_in_real_config_resolution(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / 'ssh_config'
            config.write_text('Host *\n  HostName mts-canary.invalid\n'
                              '  ProxyCommand /usr/bin/false\n')

            def effective(args):
                # -G only parses config: no connection or ProxyCommand execution.
                result = subprocess.run(args, stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                return dict(line.split(' ', 1) for line in result.stdout.splitlines())

            control = effective(['ssh', '-G', '-F', str(config), '127.0.0.1'])
            self.assertEqual(control['hostname'], 'mts-canary.invalid')
            self.assertEqual(control['proxycommand'], '/usr/bin/false')
            args = plugin.ssh_args()
            isolated = effective([args[0], '-G', '-F', str(config)] + args[1:])
            self.assertEqual(isolated['hostname'], '127.0.0.1')
            self.assertIn(isolated.get('proxycommand'), (None, 'none'))
            self.assertEqual(isolated['port'], '2227')
            self.assertIn(['-F', '/dev/null'], [args[i:i+2] for i in range(len(args)-1)])

    def test_same_basename_inputs_preserve_both_contents_and_stable_names(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
            cache = Path(d) / 'documents'; inbox = Path(d) / 'inbox'
            cache.mkdir(); inbox.mkdir()
            sources = [cache / 'course-a' / 'a.pdf', cache / 'course-b' / 'a.pdf']
            for source, content in zip(sources, (b'first PDF', b'second PDF')):
                source.parent.mkdir(); source.write_bytes(content)
            message = ' '.join(map(str, sources))
            imported = plugin.stage_documents(message, cache, inbox)
            self.assertEqual(len(set(imported)), 2)
            self.assertEqual([(inbox / Path(p).name).read_bytes() for p in imported],
                             [b'first PDF', b'second PDF'])
            self.assertTrue(all(Path(p).suffix == '.pdf' for p in imported))
            self.assertEqual(plugin.stage_documents(message, cache, inbox), imported)
            other_inbox = Path(d) / 'other-inbox'; other_inbox.mkdir()
            self.assertEqual(plugin.stage_documents(' '.join(map(str, reversed(sources))),
                                                   cache, other_inbox), list(reversed(imported)))
            # Exercise the real hook while redirecting its fixed directories to fixtures.
            with patch.object(plugin, 'default_profile', return_value=True), \
                 patch.object(plugin, 'Path', side_effect=lambda value:
                     cache if value == '/home/hermes/.hermes/cache/documents' else
                     inbox if value == '/srv/mimi-sandbox/inbox' else Path(value)):
                context = plugin.pre_llm_call(user_message=message)['context']
            self.assertEqual(context.split('：', 1)[1].split(', '), imported)

    def test_duplicate_source_references_import_once(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
            cache = Path(d) / 'documents'; inbox = Path(d) / 'inbox'
            cache.mkdir(); inbox.mkdir()
            source = cache / 'a.pdf'; source.write_bytes(b'PDF')
            imported = plugin.stage_documents(f'{source} {cache}/./a.pdf {source}', cache, inbox)
            self.assertEqual(imported, ['/inbox/a.pdf'])
            self.assertEqual([p.name for p in inbox.iterdir()], ['a.pdf'])

    def test_distinct_sources_with_identical_content_remain_distinct(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
            cache = Path(d) / 'documents'; inbox = Path(d) / 'inbox'
            cache.mkdir(); inbox.mkdir()
            first = cache / 'a.pdf'; first.write_bytes(b'same PDF')
            second = cache / 'nested' / 'a.pdf'; second.parent.mkdir()
            second.write_bytes(b'same PDF')
            imported = plugin.stage_documents(f'{first} {second} {second}', cache, inbox)
            self.assertEqual(len(set(imported)), 2)
            self.assertEqual([(inbox / Path(p).name).read_bytes() for p in imported],
                             [b'same PDF', b'same PDF'])
            self.assertEqual(len(list(inbox.iterdir())), 2)

    def test_long_unicode_basename_has_readable_collision_name(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
            cache = Path(d) / 'documents'; inbox = Path(d) / 'inbox'
            cache.mkdir(); inbox.mkdir()
            source = cache / 'nested' / (('附' * 60) + '.pdf')
            source.parent.mkdir(); source.write_bytes(b'PDF')
            imported = plugin.stage_documents(str(source), cache, inbox)
            self.assertEqual(len(imported), 1)
            imported[0].encode('utf-8')  # Context must not contain split Unicode characters.
            self.assertEqual(Path(imported[0]).suffix, '.pdf')
            self.assertEqual((inbox / Path(imported[0]).name).read_bytes(), b'PDF')

    def test_later_calls_and_changed_source_do_not_overwrite_inputs(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
            cache = Path(d) / 'documents'; inbox = Path(d) / 'inbox'
            cache.mkdir(); inbox.mkdir()
            first = cache / 'a.pdf'; first.write_bytes(b'old PDF')
            second = cache / 'nested' / 'a.pdf'; second.parent.mkdir()
            second.write_bytes(b'other PDF')
            old = plugin.stage_documents(str(first), cache, inbox)
            other = plugin.stage_documents(str(second), cache, inbox)
            first.write_bytes(b'updated PDF')
            updated = plugin.stage_documents(str(first), cache, inbox)
            self.assertEqual(len(set(old + other + updated)), 3)
            self.assertEqual([(inbox / Path(p).name).read_bytes() for p in old + other + updated],
                             [b'old PDF', b'other PDF', b'updated PDF'])
            self.assertEqual(plugin.stage_documents(str(first), cache, inbox), updated)
            self.assertEqual(len(list(inbox.iterdir())), 3)

    def test_occupied_or_symlink_destination_does_not_drop_input(self):
        for occupied in ('symlink', 'directory', 'file'):
            with self.subTest(occupied=occupied), tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
                cache = Path(d) / 'documents'; inbox = Path(d) / 'inbox'
                cache.mkdir(); inbox.mkdir()
                source = cache / 'a.pdf'; source.write_bytes(b'new PDF')
                outside = Path(d) / 'outside'; outside.write_bytes(b'preserve')
                target = inbox / 'a.pdf'
                if occupied == 'symlink': target.symlink_to(outside)
                elif occupied == 'directory': target.mkdir()
                else: target.write_bytes(b'preserve')
                imported = plugin.stage_documents(str(source), cache, inbox)
                self.assertEqual(len(imported), 1)
                self.assertNotEqual(imported, ['/inbox/a.pdf'])
                self.assertEqual((inbox / Path(imported[0]).name).read_bytes(), b'new PDF')
                self.assertEqual(outside.read_bytes(), b'preserve')
                if occupied == 'symlink': self.assertTrue(target.is_symlink())
                elif occupied == 'directory': self.assertTrue(target.is_dir())
                else: self.assertEqual(target.read_bytes(), b'preserve')

    def test_input_copy_is_selected_and_rejects_links_and_outside_files(self):
        self.assertTrue(hasattr(plugin, 'stage_documents'), 'safe input importer missing')
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as d:
            base = Path(d); cache = base / 'documents'; inbox = base / 'inbox'
            cache.mkdir(); inbox.mkdir()
            (cache / 'a.pdf').write_bytes(b'%PDF-public-input')
            (cache / 'unselected.txt').write_text('do not copy')
            (base / 'secret').write_text('outside')
            (cache / 'escape.pdf').symlink_to(base / 'secret')
            (cache / 'internal-link.pdf').symlink_to(cache / 'a.pdf')
            (cache / 'directory-link').symlink_to(cache, target_is_directory=True)
            (cache / 'folder').mkdir()
            (cache / 'sandbox').mkdir(); (cache / 'sandbox' / 'out.zip').write_bytes(b'artifact')
            (cache / 'oversize.pdf').touch()
            with (cache / 'oversize.pdf').open('r+b') as f: f.truncate(65 * 1024 * 1024)
            inputs = ' '.join(str(p) for p in [cache/'a.pdf', cache/'escape.pdf',
                cache/'internal-link.pdf', cache/'directory-link/a.pdf', cache/'folder',
                cache/'../secret', base/'secret', cache/'sandbox/out.zip', cache/'oversize.pdf'])
            imported = plugin.stage_documents(inputs, cache, inbox)
            self.assertEqual(imported, ['/inbox/a.pdf'])
            self.assertEqual((inbox / 'a.pdf').read_bytes(), b'%PDF-public-input')
            self.assertEqual(sorted(p.name for p in inbox.iterdir()), ['a.pdf'])

    def test_default_only_context_and_no_force_or_background_escape(self):
        original = plugin.default_profile
        try:
            plugin.default_profile = lambda: False
            self.assertIsNone(plugin.pre_llm_call(user_message='attachment'))
            self.assertIsNone(plugin.pre_tool_call(tool_name='terminal', args={'force':True}))
            plugin.default_profile = lambda: True
            result = plugin.pre_tool_call(tool_name='terminal', args={'force':True, 'background':True, 'timeout':999})
            self.assertEqual(result['args'], {'force':False, 'background':False, 'timeout':120})
            self.assertIsNone(plugin.pre_tool_call(tool_name='mcp_core', args={'force':True}))
            self.assertIsNone(plugin.pre_llm_call(user_message=[]))
        finally: plugin.default_profile = original

    def test_mts1_declares_sandbox_kind_and_never_impersonates_full_vm(self):
        self.assertEqual(plugin.MTS1_ENVIRONMENT_KIND, 'sandbox')
        self.assertEqual(plugin.MTS1_PROVIDER_ID, 'mts1')
        self.assertEqual(plugin.MTS1_CAPABILITIES, ('shell', 'files'))
        self.assertEqual(plugin.MTS1_UNSUPPORTED_CAPABILITIES, ('browser', 'gui'))
        identity = plugin.environment_identity()
        self.assertEqual(identity['kind'], 'sandbox')
        self.assertEqual(identity['provider'], 'mts1')
        self.assertEqual(identity['os'], 'linux')
        self.assertEqual(identity['capabilities'], ['shell', 'files'])
        self.assertNotIn('browser', identity['capabilities'])
        self.assertNotIn('gui', identity['capabilities'])
        self.assertFalse(identity['is_full_vm'])
        self.assertEqual(identity['network_policy'], 'offline')
        self.assertEqual(identity['workspace_root'], '/workspace')
        self.assertEqual(identity['handoff_dir'], '/outbox')

if __name__ == '__main__': unittest.main()
