"""Regressions for normal Mimi API selection; no provider or browser execution."""
import ast
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.mimi_cli.mimi_kernel import (
    owned_web_turn_browser_sources, patch_web_turn_browser_sources, patch_window_turn_sources,
    patch_window_conversation_source, preserve_web_browser_definition, web_turn_tool_kwargs,
)
from deploy.mimi_cli.native_browser_bridge import SCHEMA, TOOL_NAME, TOOLSET, mount


class WebTurnBrowserToolsTests(unittest.TestCase):
    def test_selection_preserves_other_tools_and_input(self):
        original = dict(enabled_toolsets=['hermes-api', 'file', 'terminal', 'custom'],
                        disabled_toolsets=['tts'])
        result = web_turn_tool_kwargs(original)
        self.assertEqual(result['enabled_toolsets'], [*original['enabled_toolsets'], TOOLSET])
        self.assertEqual(result['disabled_toolsets'], ['tts', 'browser'])
        self.assertEqual(original['disabled_toolsets'], ['tts'])
        self.assertEqual(web_turn_tool_kwargs(result), result)

    def test_direct_schema_requires_actual_selection_and_does_not_duplicate(self):
        browser = {'type': 'function', 'function': SCHEMA}
        other = {'type': 'function', 'function': {'name': 'terminal'}}
        self.assertEqual(preserve_web_browser_definition([other], []), [other])
        self.assertEqual(preserve_web_browser_definition([other], [browser]), [other, browser])
        self.assertIs(preserve_web_browser_definition([browser], [browser])[0], browser)
        self.assertEqual(SCHEMA['parameters']['properties']['operation']['enum'],
                         ['navigate', 'observe', 'click', 'key'])

    def test_patch_reapply_and_drift_are_guarded(self):
        api = '        from ui26_native_turn import factory_kwargs  # ui26-native-turn-v1\n'
        model = '            filtered_tools = assembly.tool_defs\n'
        planned = patch_web_turn_browser_sources(api, model)
        self.assertEqual(patch_web_turn_browser_sources(*planned), planned)
        for sources in ((api.replace('factory_kwargs', 'changed'), model),
                        (planned[0].replace('if room_dispatch is None:', 'if True:'), planned[1])):
            with self.assertRaises(ValueError):
                patch_web_turn_browser_sources(*sources)

    @unittest.skipUnless(os.environ.get('MIMI_BROWSER_NATIVE_KERNEL'), 'explicit native kernel required')
    def test_native_api_factory_registry_and_assembly(self):
        repo = Path(__file__).resolve().parents[3]
        kernel = Path(os.environ['MIMI_BROWSER_NATIVE_KERNEL']).resolve(strict=True)
        python = str(Path(os.environ['MIMI_BROWSER_NATIVE_PYTHON']).absolute())
        with tempfile.TemporaryDirectory(prefix='mimi-web-tools-') as directory:
            # No inherited credential variables, user config, bytecode writes to
            # the pinned kernel, or provider calls. Only this temporary home writes.
            env = {key: os.environ[key] for key in ('PATH', 'LANG', 'TMPDIR') if key in os.environ}
            env.update(HOME=directory, HERMES_HOME=directory, PYTHONDONTWRITEBYTECODE='1',
                       MIMI_BROWSER_NATIVE_KERNEL=str(kernel),
                       PYTHONPATH=os.pathsep.join(map(str, (repo, repo/'core', repo/'frontend', kernel,
                           repo/'deploy/hermes', repo/'deploy/hermes/plugins'))))
            result = subprocess.run([python, str(Path(__file__).resolve()), '--native-probe'],
                                    cwd=directory, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('NATIVE_FACTORY_REGISTRY_ASSEMBLY_OK', result.stdout)


class OwnedBrowserSourceUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        from deploy.mimi_cli.tests.test_iphone_window_turn_scope import write_owned_kernel
        self.kernel = write_owned_kernel(self.root)
        self.relative = ('gateway/platforms/api_server.py', 'model_tools.py',
                         'agent/tool_executor.py', 'agent/agent_runtime_helpers.py',
                         'ui26_native_turn.py', 'gateway/platforms/api_server_runs.py')
        self.targets = tuple(self.kernel/path for path in self.relative)
        for path in self.targets:
            path.write_text('# unrelated operator patch\n' + path.read_text())
            path.chmod(0o640)
        self.sources = tuple(path.read_text() for path in self.targets)
        self.settings = self.root/'hermes-home/config.yaml'
        self.settings.parent.mkdir()
        self.settings.write_bytes(b'custom_operator_settings: preserve-exactly\n')

    def planned_sources(self):
        sources = dict(zip(self.relative, self.sources))
        sources[self.relative[0]], sources[self.relative[1]] = patch_web_turn_browser_sources(*self.sources[:2])
        sources = patch_window_turn_sources(sources)
        sources['ui26_native_turn.py'] = patch_window_conversation_source(sources['ui26_native_turn.py'])
        return tuple(sources[path] for path in self.relative)

    def read_pair(self):
        return tuple(path.read_text() for path in self.targets)

    def test_upgrade_preserves_unrelated_patches_modes_settings_and_retry_is_noop(self):
        expected = self.planned_sources()
        with owned_web_turn_browser_sources(self.root):
            self.assertEqual(self.read_pair(), expected)
        identities = [path.stat().st_ino for path in self.targets]
        with owned_web_turn_browser_sources(self.root):
            self.assertEqual(self.read_pair(), expected)
        self.assertEqual(identities, [path.stat().st_ino for path in self.targets])
        self.assertEqual([path.stat().st_mode & 0o777 for path in self.targets], [0o640] * len(self.targets))
        self.assertEqual(self.settings.read_bytes(), b'custom_operator_settings: preserve-exactly\n')

    def test_fresh_prepared_pair_needs_no_writes(self):
        for path, source in zip(self.targets, self.planned_sources()):
            path.write_text(source)
        with patch('deploy.mimi_cli.mimi_kernel.os.replace', side_effect=AssertionError('unexpected write')):
            with owned_web_turn_browser_sources(self.root):
                pass

    def test_both_targets_validate_before_any_write(self):
        invalid = {
            0: ['# missing API seam\n'],
            1: ['# missing model seam\n', self.sources[1] + 'invalid syntax !\n'],
            2: ['# missing executor seams\n'],
            3: ['# missing helper seam\n'],
            4: ['# unknown conversation helper\n'],
            5: [self.sources[5].replace('turn_author:', 'unknown_author:')],
        }
        for index, cases in invalid.items():
            for bad in cases:
                with self.subTest(target=self.relative[index], source=bad):
                    self.targets[index].write_text(bad)
                    before = self.read_pair()
                    with self.assertRaises((ValueError, SyntaxError)):
                        with owned_web_turn_browser_sources(self.root):
                            self.fail('invalid source set accepted')
                    self.assertEqual(self.read_pair(), before)
                    self.targets[index].write_text(self.sources[index])
        with owned_web_turn_browser_sources(self.root):
            pass  # failed validation released the lease

    def test_partial_publication_recovers_on_next_entry(self):
        replace = os.replace
        expected = self.planned_sources()
        # Each crash boundary leaves precisely the already-published prefix;
        # no runtime may enter until all six sources have been repaired.
        for failed in range(1, len(self.targets)):
            with self.subTest(target=self.relative[failed]):
                for path, source in zip(self.targets, self.sources):
                    path.write_text(source)
                def interrupt(source, target):
                    if Path(target) == self.targets[failed]:
                        raise OSError('injected replacement failure')
                    replace(source, target)
                with patch('deploy.mimi_cli.mimi_kernel.os.replace', side_effect=interrupt):
                    with self.assertRaisesRegex(OSError, 'injected'):
                        with owned_web_turn_browser_sources(self.root):
                            self.fail('partial publication entered runtime')
                self.assertEqual(self.read_pair(), expected[:failed] + self.sources[failed:])
                self.assertFalse(list(self.kernel.rglob('.mimi-browser-*')))
                with owned_web_turn_browser_sources(self.root):
                    self.assertEqual(self.read_pair(), expected)

    def test_staging_failure_publishes_neither_target(self):
        import tempfile as temp_module
        mkstemp = temp_module.mkstemp
        for failed in range(1, len(self.targets) + 1):
            with self.subTest(staging_position=failed):
                count = 0
                def fail_stage(*args, **kwargs):
                    nonlocal count
                    count += 1
                    if count == failed:
                        raise OSError('injected staging failure')
                    return mkstemp(*args, **kwargs)
                with patch('deploy.mimi_cli.mimi_kernel.tempfile.mkstemp', side_effect=fail_stage):
                    with self.assertRaisesRegex(OSError, 'staging'):
                        with owned_web_turn_browser_sources(self.root):
                            self.fail('staging failure entered runtime')
                self.assertEqual(self.read_pair(), self.sources)
                self.assertFalse(list(self.kernel.rglob('.mimi-browser-*')))

    def test_lifetime_lease_blocks_another_reader_until_close(self):
        with owned_web_turn_browser_sources(self.root):
            with self.assertRaises(BlockingIOError):
                with owned_web_turn_browser_sources(self.root):
                    self.fail('concurrent entry accepted')
        with owned_web_turn_browser_sources(self.root):
            pass

    def test_reject_symlink_target_or_parent_and_non_product_marker(self):
        outside = self.root/'outside.py'
        outside.write_text(self.sources[1])
        self.targets[1].unlink()
        self.targets[1].symlink_to(outside)
        with self.assertRaises(ValueError):
            with owned_web_turn_browser_sources(self.root):
                pass
        self.assertEqual(outside.read_text(), self.sources[1])
        self.targets[1].unlink()
        self.targets[1].write_text(self.sources[1])
        gateway = self.kernel/'gateway'
        gateway.rename(self.root/'outside-gateway')
        gateway.symlink_to(self.root/'outside-gateway', target_is_directory=True)
        with self.assertRaises(ValueError):
            with owned_web_turn_browser_sources(self.root):
                pass
        gateway.unlink()
        (self.root/'outside-gateway').rename(gateway)
        (self.kernel/'.ui26-isolated-native').write_text('')
        with self.assertRaises(ValueError):
            with owned_web_turn_browser_sources(self.root):
                pass
        self.assertEqual(self.read_pair(), self.sources)

    def test_operator_change_during_staging_is_never_overwritten(self):
        import tempfile as temp_module
        mkstemp = temp_module.mkstemp
        for index, target in enumerate(self.targets):
            with self.subTest(target=self.relative[index]):
                changed = self.sources[index] + '# new operator edit\n'
                def stage(*args, **kwargs):
                    result = mkstemp(*args, **kwargs)
                    target.write_text(changed)
                    return result
                with patch('deploy.mimi_cli.mimi_kernel.tempfile.mkstemp', side_effect=stage):
                    with self.assertRaisesRegex(ValueError, 'source_changed_retry'):
                        with owned_web_turn_browser_sources(self.root):
                            self.fail('concurrent edit overwritten')
                expected = list(self.sources)
                expected[index] = changed
                self.assertEqual(self.read_pair(), tuple(expected))
                self.assertFalse(list(self.kernel.rglob('.mimi-browser-*')))
                target.write_text(self.sources[index])

    def test_loaded_native_modules_require_restart_before_upgrade(self):
        import sys
        for name in ('gateway.platforms.api_server', 'model_tools', 'agent.tool_executor',
                     'agent.agent_runtime_helpers', 'ui26_native_turn', 'gateway.platforms.api_server_runs'):
            with self.subTest(module=name), patch.dict(sys.modules, {name: SimpleNamespace()}):
                with self.assertRaisesRegex(ValueError, 'fresh_imports'):
                    with owned_web_turn_browser_sources(self.root):
                        self.fail('loaded native module upgraded')
                self.assertEqual(self.read_pair(), self.sources)

    def test_normal_product_entry_upgrades_before_projection_and_releases_failed_entry(self):
        from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
        from deploy.mimi_cli.native_prepare import COMMIT
        (self.kernel/'run_agent.py').touch()
        (self.root/'native-tools').mkdir()
        (self.root/'native-tools/native-prepared.json').touch()
        reference = self.root/'unused-reference'
        reference.touch()
        config = dict(version=1, kernel_commit=COMMIT, provider='deepseek', model='test-model',
                      provider_key_file=str(reference), workspace=str(self.root))
        # Another composition test patches __new__; restoring object.__new__
        # leaves CPython's constructor slot changed for this shared test process.
        # Allocate explicitly while exercising the real initializer/start path.
        runtime = object.__new__(ProductRuntime)
        ProductRuntime.__init__(runtime, self.root, self.root, self.root/'config.json')
        def private(path):
            if path == runtime.config_path:
                return json.dumps(config)
            if path == reference:
                return 'test-only-noncredential'
            self.assertEqual(self.read_pair(), self.planned_sources())
            with self.assertRaises(BlockingIOError):
                with owned_web_turn_browser_sources(self.root):
                    pass
            raise ValueError('stop before authority or settings projection')
        with patch.object(runtime, '_private', side_effect=private), \
             patch('deploy.mimi_cli.cua_driver_bundle.stop_managed_daemons') as stop_daemons:
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, 'stop before authority'):
                    runtime.start()
            stop_daemons.assert_not_called()
        self.assertIsNone(runtime._browser_sources_lease)
        with owned_web_turn_browser_sources(self.root):
            pass
        self.assertEqual(self.settings.read_bytes(), b'custom_operator_settings: preserve-exactly\n')


def _replace_function(source, name, namespace):
    """Execute the actual prepared function without writing private kernel files."""
    tree = ast.parse(source)
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    module = ast.Module(body=[ast.ImportFrom(module='__future__',
        names=[ast.alias(name='annotations')], level=0), node], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), '<owned-browser-source-plan>', 'exec'), namespace)
    return namespace[name]


def native_probe():
    import shutil
    import socket
    def offline(*args, **kwargs):
        raise AssertionError('network prohibited in native tool selection probe')
    socket.create_connection = socket.socket.connect = offline
    kernel = Path(os.environ['MIMI_BROWSER_NATIVE_KERNEL'])
    api_source, model_source = patch_web_turn_browser_sources(
        (kernel/'gateway/platforms/api_server.py').read_text(), (kernel/'model_tools.py').read_text())
    model_source = patch_window_turn_sources({
        'model_tools.py': model_source,
        **{path: (kernel/path).read_text() for path in
           ('agent/tool_executor.py', 'agent/agent_runtime_helpers.py')},
    })['model_tools.py']
    # Exercise the real preparation composition on disposable source copies;
    # the pinned product source stays read-only throughout.
    from deploy.mimi_cli.ui26_host import prepare_native_sources
    from deploy.hermes.patch_hermes_orchestration_native import CHANGES
    from deploy.hermes.patch_hermes_orchestration_input import EDITS
    from deploy.hermes.patch_hermes_v17r_reliability import PATCHERS
    paths = set(CHANGES) | set(EDITS) | set(PATCHERS) | {
        'gateway/platforms/api_server.py', 'gateway/platforms/api_server_runs.py',
        'agent/turn_finalizer.py', 'agent/turn_context.py', 'agent/memory_manager.py',
        'agent/tool_executor.py', 'agent/agent_runtime_helpers.py', 'tools/approval_gateway_wait.py', 'tools/terminal_tool.py',
        'gateway/run_startup.py', 'gateway/run_shutdown.py', 'cron/executions.py',
        'cron/scheduler.py', 'cron/scheduler_tick.py', 'model_tools.py'}
    with tempfile.TemporaryDirectory(prefix='browser-prepare-') as directory:
        staged = Path(directory)
        for name in paths:
            target = staged/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(kernel/name, target)
        (staged/'.ui26-isolated-native').touch()
        prepared = prepare_native_sources(staged)
        first = {name: (staged/name).read_bytes() for name in prepared}
        prepare_native_sources(staged)
        assert first == {name: (staged/name).read_bytes() for name in prepared}
        assert (staged/'gateway/platforms/api_server.py').read_text() == api_source
        assert (staged/'model_tools.py').read_text() == model_source
    import model_tools
    import gateway.run as gr
    from gateway.platforms import api_server as api
    from tools import tool_search
    from tools.registry import registry
    import run_agent
    _replace_function(model_source, '_compute_tool_definitions', model_tools.__dict__)
    factory = _replace_function(api_source, '_create_agent', dict(api.__dict__))
    # Real bridge registration and original handler, with no browser opened.
    service = SimpleNamespace(authorizer=lambda **_: True)
    app = SimpleNamespace(services={'browser_runtime': SimpleNamespace(service=service)})
    bridge = mount(app, SimpleNamespace())
    try:
        entry = registry.get_entry(TOOL_NAME)
        assert entry.handler == bridge._handle
        from hermes_cli.tools_config import _get_platform_tools
        base = sorted(_get_platform_tools({}, 'api_server'))
        before = model_tools._select_tool_names(base, None, True)
        assert 'browser_navigate' in before and 'terminal' in before
        assert TOOL_NAME not in before
        captured = []
        def construct(**kwargs):
            captured.append(kwargs)
            defs = model_tools.get_tool_definitions(enabled_toolsets=kwargs['enabled_toolsets'],
                disabled_toolsets=kwargs.get('disabled_toolsets'), quiet_mode=True)
            return SimpleNamespace(model='fixture-model', tools=defs)
        adapter = api.APIServerAdapter.__new__(api.APIServerAdapter)
        adapter._select_agent_runtime = lambda kw, model, **_: (model, False, False, False)
        adapter._ensure_session_db = lambda: None
        with patch.object(gr, '_resolve_runtime_agent_kwargs', return_value={}), \
             patch.object(gr, '_resolve_gateway_model', return_value='fixture-model'), \
             patch.object(gr, '_load_gateway_config', return_value={}), \
             patch.object(gr, '_current_max_iterations', return_value=2), \
             patch.object(gr, '_checkpoint_agent_kwargs', return_value={}), \
             patch.object(gr.GatewayRunner, '_load_reasoning_config', return_value=None), \
             patch.object(gr.GatewayRunner, '_load_fallback_model', return_value=None), \
             patch.object(run_agent, 'AIAgent', side_effect=construct), \
             patch.object(model_tools, '_resolve_active_context_length', return_value=8192), \
             patch.object(tool_search, 'load_config', return_value=tool_search.ToolSearchConfig.from_raw({'enabled': 'on'})):
            agent = factory(adapter, session_id='selection-fixture')
            names = [td['function']['name'] for td in agent.tools]
            kwargs = captured[-1]
            selected = model_tools._select_tool_names(kwargs['enabled_toolsets'], kwargs['disabled_toolsets'], True)
            from toolsets import resolve_toolset
            legacy = set(resolve_toolset('browser'))
            assert not (selected & legacy), selected & legacy
            assert before - legacy <= selected
            assert names.count(TOOL_NAME) == 1 and 'terminal' in names, names
            assert next(td['function'] for td in agent.tools if td['function']['name'] == TOOL_NAME) == SCHEMA
            assert registry.get_entry(TOOL_NAME).handler == entry.handler
            # Upstream/non-Mimi selection and hosted-room restrictions stay intact.
            assert model_tools._select_tool_names(base, None, True) == before
            from gateway.hosted_room_execution_policy import execution_policy_mapping
            policy = execution_policy_mapping(target_profile='default',
                config={'platform_toolsets': {'api_server': ['web']}})
            room = factory(adapter, session_id='room-fixture', room_dispatch={}, room_execution_policy=policy)
            assert TOOL_NAME not in [td['function']['name'] for td in room.tools]
            assert 'browser' not in captured[-1].get('disabled_toolsets', [])
        print('NATIVE_FACTORY_REGISTRY_ASSEMBLY_OK')
    finally:
        bridge.close()


if __name__ == '__main__':
    import sys
    if '--native-probe' in sys.argv:
        native_probe()
    else:
        unittest.main()
