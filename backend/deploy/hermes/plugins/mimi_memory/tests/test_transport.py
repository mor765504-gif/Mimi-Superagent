"""Pinned native Hermes loader -> concrete port -> real Core socket."""
import importlib
import ast
from types import SimpleNamespace
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer
from fake_core_port import MemoryCase, FakeBoundPort

HERMES_SOURCE = Path(os.environ.get('MIMI_HERMES_SOURCE', '/Users/run176504/.hermes/hermes-agent'))
PLUGIN = Path(__file__).resolve().parents[1]
if str(HERMES_SOURCE) not in sys.path:
    sys.path.insert(0, str(HERMES_SOURCE))
if str(PLUGIN.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN.parent))


class NativeTransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root/'home'
        self.home.mkdir()
        env = patch.dict(os.environ, HOME=str(self.home), HERMES_HOME=str(self.home), HERMES_ENABLE_PROJECT_PLUGINS='0')
        env.start()
        self.addCleanup(env.stop)
        self.scope = 'shared:preferences'
        self.binding = dict(owner_ref='synthetic-owner', owner_user_id='synthetic-user', profile='default',
                            home=str(self.home), read_scopes=[self.scope], write_scopes=[self.scope])
        self.config = dict(socket_path=str(self.root/'host'), selectors={self.scope: dict(selector='opaque', read=True, write=True)})
        self.save()

    def save(self):
        (self.home/'mimi_memory.json').write_text(json.dumps(self.binding))
        (self.home/'mimi_memory_transport.json').write_text(json.dumps(self.config))

    def start(self):
        grants = {'opaque': dict(owner_ref='synthetic-owner', scope=self.scope, read=True, write=True)}
        server = CoreServer(self.root/'db', self.root/'blobs', self.root/'public',
                            host_socket_path=self.root/'host', service_scopes={}, memory_bindings=grants)
        server.start()
        self.addCleanup(server.stop)
        return server

    def load(self):
        from plugins.memory import load_memory_provider
        (self.home/'plugins').mkdir(exist_ok=True)
        link = self.home/'plugins/mimi_memory'
        if not link.exists():
            link.symlink_to(PLUGIN, target_is_directory=True)
        with patch('plugins.memory._MEMORY_PLUGINS_DIR', self.root/'empty-bundled'), \
             patch('plugins.memory._iter_entry_points', return_value=[]), \
             patch('plugins.memory._get_project_plugins_dir', return_value=None):
            provider = load_memory_provider('mimi_memory')
        self.assertIsNotNone(provider)
        return provider

    def initialize(self, provider, context='primary', session='synthetic-session'):
        provider.initialize(session, hermes_home=str(self.home), user_id='synthetic-user',
                            agent_identity='default', agent_context=context)

    def tool(self, provider, action, **args):
        return json.loads(provider.handle_tool_call('mimi_memory_'+action, dict(scope=self.scope, **args)))

    def test_native_registration_real_abc_and_next_turn_remember_correct_forget(self):
        from agent.memory_provider import MemoryProvider
        provider = self.load()
        self.assertIsInstance(provider, MemoryProvider)
        self.assertEqual(type(provider).__abstractmethods__, frozenset())
        self.assertTrue(provider.is_available(), provider.unavailable_reason())
        self.start()
        self.initialize(provider)
        result = self.tool(provider, 'remember', subject_key='style', summary='short replies', owner_ref='foreign', selector='foreign')
        self.assertTrue(result['applied'], result)
        provider.on_turn_start(2, 'next')
        self.assertIn('short replies', provider.system_prompt_block())
        corrected = self.tool(provider, 'remember', subject_key='style', summary='detailed replies', expected_revision=result['revision'])
        self.assertTrue(corrected['applied'], corrected)
        provider.on_turn_start(3, 'next')
        self.assertIn('detailed replies', provider.system_prompt_block())
        self.assertNotIn('short replies', provider.system_prompt_block())
        forgotten = self.tool(provider, 'forget', subject_key='style', expected_revision=corrected['revision'])
        self.assertTrue(forgotten['applied'], forgotten)
        self.assertIsNone(forgotten['context'])
        self.assertEqual(forgotten['validity'], 'withdrawn')
        provider.on_turn_start(4, 'next')
        self.assertNotIn('detailed replies', provider.system_prompt_block())
        recalled = self.tool(provider, 'recall')
        self.assertEqual(recalled['facts'], [])
        self.assertEqual(recalled['validity'], 'withdrawn')

    def request(self, provider, cached, override=None):
        from agent.memory_manager import MemoryManager
        from agent.turn_request_assembly import assemble_api_request
        import agent.turn_context as turn_context
        from deploy.hermes.patch_hermes_memory_prompt import patched_source
        # Compile the production function from patched pinned source. No write to
        # the installed Hermes checkout, no copied harness implementation.
        source = patched_source((HERMES_SOURCE/'agent/turn_context.py').read_text())
        tree = ast.parse(source)
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'build_api_messages')
        namespace = dict(vars(turn_context))
        exec(compile(ast.Module(body=[function], type_ignores=[]), 'patched-turn-context', 'exec'), namespace)
        build_api_messages = namespace['build_api_messages']
        from agent.transports.chat_completions import ChatCompletionsTransport
        from agent.system_prompt import _memory_parts
        manager = MemoryManager()
        manager.add_provider(provider)
        agent = SimpleNamespace(
            _memory_manager=manager, _memory_store=None,
            _cached_system_prompt=cached, _cached_system_prompt_static=cached,
            _mimi_memory_system_message=override,
            enabled_toolsets=['memory'], valid_tool_names={'memory'},
            _current_turn_timestamp=10000.0, ephemeral_system_prompt=None,
            _copy_reasoning_content_for_api=lambda *_: None,
            _should_sanitize_tool_calls=lambda: False,
            prefill_messages=[], api_mode='chat_completions', tools=[],
            _use_prompt_caching=False, provider='synthetic', model='synthetic',
            client=None, context_compressor=None,
            _sanitize_api_messages=lambda messages: messages,
            _drop_thinking_only_and_merge_users=lambda messages, **_: messages,
        )
        agent._build_system_prompt = lambda override=None: (override or 'STATIC_POLICY') + '\n\n' + '\n\n'.join(_memory_parts(agent))
        with patch('agent.turn_request_assembly.build_api_messages', build_api_messages):
            request = assemble_api_request(
                agent, messages=[{'role': 'user', 'content': 'next complete request'}],
                current_turn_user_idx=0, _ext_prefetch_cache='', _plugin_user_context='',
                moa_config=None, active_system_prompt=cached, original_user_message='next complete request',
                pending_moa_prepared_request=None, request_logger=None)
        return dict(model=agent.model, tools=request.tools_for_api,
                    messages=ChatCompletionsTransport().convert_messages(request.api_messages))

    def test_two_primary_sessions_forget_removes_cached_complete_request(self):
        server = self.start()
        a = self.load()
        self.initialize(a, session='A')
        created = self.tool(a, 'remember', subject_key='secret', summary='FORGOTTEN_SENTINEL')
        self.assertTrue(created['applied'], created)
        b = self.load()
        self.initialize(b, session='B')
        self.assertNotEqual(a._session_id, b._session_id)
        cached = 'STATIC_POLICY\n\n' + b.system_prompt_block()
        self.assertIn('FORGOTTEN_SENTINEL', json.dumps(self.request(b, cached)))
        deleted = self.tool(a, 'forget', subject_key='secret', expected_revision=created['revision'])
        self.assertTrue(deleted['applied'], deleted)
        # No recall or turn hook: the actual request assembly must refresh.
        self.assertNotIn('FORGOTTEN_SENTINEL', json.dumps(self.request(b, cached)))
        stale = self.tool(b, 'remember', subject_key='secret', summary='FORGOTTEN_SENTINEL',
                          expected_revision=created['revision'])
        self.assertIn(stale['reason'], ('withdrawn', 'version_conflict'))
        self.assertEqual(self.tool(b, 'recall')['facts'], [])
        self.assertNotIn('FORGOTTEN_SENTINEL', json.dumps(self.request(b, cached)))
        server.stop()
        self.start()
        cold = self.load()
        self.initialize(cold, session='B-cold')
        self.assertEqual(self.tool(cold, 'recall')['facts'], [])
        self.assertNotIn('FORGOTTEN_SENTINEL', json.dumps(self.request(cold, cached)))

    def test_nonprimary_contexts_are_read_only_on_real_transport(self):
        self.start()
        for context in ('subagent', 'cron'):
            with self.subTest(context=context):
                provider = self.load()
                self.initialize(provider, context)
                self.assertEqual(self.tool(provider, 'remember', subject_key='s', summary='blocked')['reason'], 'read_only')
                self.assertEqual(self.tool(provider, 'recall')['facts'], [])

    def test_failed_refresh_preserves_receipt_null_revision_and_clears_prompt(self):
        server = self.start()
        provider = self.load()
        self.initialize(provider)
        first = self.tool(provider, 'remember', subject_key='style', summary='old private')
        original = server.services.memory.call
        snapshots = 0
        def fail_refresh(operation, args, selector):
            nonlocal snapshots
            if operation == 'get_memory_snapshot':
                snapshots += 1
                if snapshots == 2:
                    raise ValueError('synthetic_readback_failure')
            return original(operation, args, selector)
        with patch.object(server.services.memory, 'call', side_effect=fail_refresh), \
             patch.object(server.store, 'command', wraps=server.store.command) as writes:
            result = self.tool(provider, 'remember', subject_key='style', summary='new private', expected_revision=first['revision'])
        self.assertTrue(result['applied'], result)
        self.assertIsNone(result['revision'])
        writes.assert_called_once()
        self.assertEqual(provider._prompt, '')
        provider.on_turn_start(3, 'next')
        self.assertIn('new private', provider.system_prompt_block())
        self.assertNotIn('old private', provider.system_prompt_block())
        self.assertEqual(CoreClient(self.root/'host').memory('get_memory_snapshot', selector='opaque')['facts'][0]['summary'], 'new private')

    def test_missing_mapping_grants_and_host_configuration_never_connect(self):
        module = importlib.import_module('mimi_memory.provider')
        configs = [None, {}, dict(self.config, selectors={}),
                   dict(self.config, selectors={self.scope: dict(selector='opaque', read=False, write=True)}),
                   dict(self.config, selectors={self.scope: dict(selector='opaque', read=True, write=False)}),
                   dict(self.config, selectors={self.scope: dict(selector='opaque', read=1, write=True)}),
                   dict(self.config, socket_path='relative'), dict(self.config, owner_ref='foreign')]
        with patch('assisthub_core.core_protocol.socket.socket', side_effect=AssertionError('must not connect')) as connect:
            for config in configs:
                with self.subTest(config=config):
                    path = self.home/'mimi_memory_transport.json'
                    if config is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_text(json.dumps(config))
                    provider = module.MimiMemoryProvider()
                    self.assertFalse(provider.is_available())
                    self.assertNotEqual(provider.unavailable_reason(), 'core_context_v17_not_wired')
                    self.initialize(provider)
                    self.assertEqual(provider.system_prompt_block(), '')
        connect.assert_not_called()

    def test_native_readonly_host_configuration(self):
        self.start()
        self.binding['write_scopes'] = []
        self.config['selectors'][self.scope]['write'] = False
        self.save()
        provider = self.load()
        self.assertTrue(provider.is_available())
        self.initialize(provider)
        self.assertEqual([s['name'] for s in provider.get_tool_schemas()], ['mimi_memory_recall', 'mimi_memory_remember', 'mimi_memory_forget'])
        self.assertEqual(self.tool(provider, 'remember', subject_key='s', summary='blocked')['reason'], 'scope_denied')

    def test_default_factory_cannot_bypass_binding_scope_grants(self):
        from mimi_memory.core_port import socket_port_factory
        with patch('assisthub_core.core_protocol.socket.socket', side_effect=AssertionError('must not connect')) as connect:
            with self.assertRaises(ValueError):
                socket_port_factory(self.binding, 'shared:foreign')
        connect.assert_not_called()

    def test_concrete_port_context_and_close_carry_cas(self):
        self.start()
        from mimi_memory.core_port import socket_port_factory
        port = socket_port_factory(self.binding, self.scope)
        self.assertEqual(port.get_context(), [])
        self.assertTrue(port.upsert_context('s', 'private', expected_version=0)['applied'])
        self.assertEqual(port.close_context('s', expected_version=2)['reason'], 'version_conflict')
        self.assertTrue(port.close_context('s', expected_version=1)['applied'])
        self.assertEqual(port.get_context(), [])
        self.assertEqual(port.get_context(include_historical=True)[0]['lifecycle'], 'historical')

    def test_write_only_scope_over_real_socket_remembers_cleanly_without_read_grant(self):
        wo_scope = 'work:default'
        self.binding['write_scopes'] = [self.scope, wo_scope]
        self.config['selectors'][wo_scope] = dict(selector='opaque-wo', read=False, write=True)
        self.save()
        grants = {
            'opaque': dict(owner_ref='synthetic-owner', scope=self.scope, read=True, write=True),
            'opaque-wo': dict(owner_ref='synthetic-owner', scope=wo_scope, read=False, write=True),
        }
        server = CoreServer(self.root/'db', self.root/'blobs', self.root/'public',
                            host_socket_path=self.root/'host', service_scopes={}, memory_bindings=grants)
        server.start()
        self.addCleanup(server.stop)

        provider = self.load()
        self.assertTrue(provider.is_available(), provider.unavailable_reason())
        self.initialize(provider)
        shared_res = self.tool(provider, 'remember', subject_key='shared_rule', summary='Keep shared visible')
        self.assertTrue(shared_res['applied'], shared_res)

        wo_res = json.loads(provider.handle_tool_call(
            'mimi_memory_remember',
            {'scope': wo_scope, 'subject_key': 'wo_fact', 'summary': 'Write-only fact'},
        ))
        self.assertTrue(wo_res['applied'], wo_res)
        self.assertEqual(wo_res['validity'], 'active')
        self.assertFalse(provider._write_readback_unknown)
        self.assertIn('Keep shared visible', provider.system_prompt_block())

        # Replay of same write-only remember is idempotent on Core without failing unavailable.
        wo_replay = json.loads(provider.handle_tool_call(
            'mimi_memory_remember',
            {'scope': wo_scope, 'subject_key': 'wo_fact', 'summary': 'Write-only fact'},
        ))
        self.assertEqual(wo_replay['reason'], 'already_recorded')
        self.assertTrue(wo_replay['success'])

        # Recall on write-only scope is denied; forget returns explicit scope_read_required.
        wo_recall = json.loads(provider.handle_tool_call('mimi_memory_recall', {'scope': wo_scope}))
        self.assertEqual(wo_recall['reason'], 'scope_denied')
        wo_forget = json.loads(provider.handle_tool_call(
            'mimi_memory_forget',
            {'scope': wo_scope, 'subject_key': 'wo_fact', 'expected_revision': '1'},
        ))
        self.assertEqual(wo_forget['reason'], 'scope_read_required')


class RequestAssemblyTests(MemoryCase):
    request = NativeTransportTests.request

    def test_two_primary_sessions_refresh_full_request_and_fail_closed(self):
        a = self.provider(session='A', agent_context='primary')
        first = self.remember(a, summary='FORGOTTEN_SENTINEL')
        b = self.provider(session='B', agent_context='primary')
        cached = 'STATIC_POLICY\n\n' + b.system_prompt_block()
        self.assertIn('FORGOTTEN_SENTINEL', json.dumps(self.request(b, cached)))
        self.tool(a, 'forget', scope='shared:preferences', subject_key='style',
                  expected_revision=first['revision'])
        sent = json.dumps(self.request(b, cached))
        self.assertNotIn('FORGOTTEN_SENTINEL', sent)
        self.assertIn('STATIC_POLICY', sent)
        self.assertIn('CUSTOM_POLICY', json.dumps(self.request(b, cached, override='CUSTOM_POLICY')))
        self.assertEqual(self.tool(b, 'recall', scope='shared:preferences')['facts'], [])
        self.assertEqual(self.remember(b, summary='FORGOTTEN_SENTINEL',
                                      expected_revision=first['revision'])['reason'], 'withdrawn')
        cold = self.provider(session='B-cold')
        self.assertNotIn('FORGOTTEN_SENTINEL', json.dumps(self.request(cold, cached)))
        with patch.object(FakeBoundPort, 'get_memory_snapshot', side_effect=OSError('offline')):
            self.assertNotIn('FORGOTTEN_SENTINEL', json.dumps(self.request(b, cached)))

    def test_replay_lookup_uses_bound_read_transport_without_write_grant(self):
        from mimi_memory.core_port import SocketCoreContextPort
        port = SocketCoreContextPort('/synthetic/not-connected', 'bound-selector', read=True, write=False)
        with patch.object(port._client, 'memory', return_value={'state': 'recorded'}) as memory:
            self.assertEqual(port.replay_status('host-key', 'a'*64), {'state': 'recorded'})
            memory.assert_called_once_with('replay_status',
                {'idempotency_key': 'host-key', 'payload_digest': 'a'*64}, selector='bound-selector')
        denied = SocketCoreContextPort('/synthetic/not-connected', 'bound-selector', read=False, write=True)
        with patch.object(denied._client, 'memory') as memory, self.assertRaises(ValueError):
            denied.replay_status('host-key', 'a'*64)
        memory.assert_not_called()

    def test_prompt_patch_is_idempotent_rejects_drift_and_preserves_override(self):
        from deploy.hermes.patch_hermes_memory_prompt import patched_source, TURN_OLD, TURN_NEW, REQUEST_NEW
        source = (HERMES_SOURCE/'agent/turn_context.py').read_text()
        fixed = patched_source(source)
        self.assertEqual(patched_source(fixed), fixed)
        for bad in (source.replace(TURN_OLD, ''), fixed.replace(REQUEST_NEW, ''),
                    fixed.replace(TURN_NEW, TURN_NEW.replace('= system_message', '= None'))):
            with self.assertRaises(ValueError):
                patched_source(bad)
        # Exercise the actual prologue assignment rather than only checking text.
        tree = ast.parse(fixed)
        assignment = next(n for n in ast.walk(tree) if isinstance(n, ast.Assign)
                          and any(isinstance(t, ast.Attribute) and t.attr == '_mimi_memory_system_message'
                                  for t in n.targets))
        agent = SimpleNamespace()
        exec(compile(ast.Module(body=[assignment], type_ignores=[]), 'patched-override', 'exec'),
             dict(agent=agent, system_message='CUSTOM_POLICY'))
        self.assertEqual(agent._mimi_memory_system_message, 'CUSTOM_POLICY')
