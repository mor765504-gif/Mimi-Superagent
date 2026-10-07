"""Pinned native Hermes loader -> concrete port -> real Core socket."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer

HERMES_SOURCE = Path('/Users/run176504/.hermes/hermes-agent')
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

    def initialize(self, provider, context='primary'):
        provider.initialize('synthetic-session', hermes_home=str(self.home), user_id='synthetic-user',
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
        provider.on_turn_start(4, 'next')
        self.assertNotIn('detailed replies', provider.system_prompt_block())
        recalled = self.tool(provider, 'recall')
        self.assertEqual(recalled['facts'], [])
        self.assertEqual(recalled['validity'], 'withdrawn')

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
        provider.on_turn_start(3, 'next')
        self.assertEqual(provider.system_prompt_block(), '')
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
