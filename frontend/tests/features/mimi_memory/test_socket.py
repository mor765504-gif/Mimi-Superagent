"""Cross-boundary adapter/socket/provider test with a real temporary Core host."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from test_adapter import AdapterTests, AUTH, GRANT, ROOT, feature
HERMES = Path(os.environ.get('MIMI_TEST_HERMES_ROOT', Path.home() / '.hermes/hermes-agent'))
sys.path[:0] = [str(ROOT.parent / 'deploy/hermes/plugins'), str(HERMES)]
from assisthub_core.server import CoreServer
from mimi_memory.provider import MimiMemoryProvider
from agent.memory_manager import MemoryManager
from agent.system_prompt import _memory_parts


class SocketTests(AdapterTests):
    # Reuse the isolated setup, not the six adapter test methods.
    def test_real_socket_adapter_and_other_provider_next_prompt(self):
        root = Path(self.temp.name)/'socket'
        root.mkdir()
        server = CoreServer(root/'db',root/'blobs',root/'public',host_socket_path=root/'host',
            service_scopes={},memory_bindings={'trusted':{k:GRANT[k] for k in ('owner_ref','scope','read','write')}})
        server.start()
        self.addCleanup(server.stop)
        backend = feature.MemoryBackend.socket(str(root/'host'),[GRANT])
        self.host.services['mimi_memory'] = backend
        created = self.remember()
        self.assertTrue(created['receipt']['applied'])
        home = root/'hermes'
        home.mkdir()
        (home/'mimi_memory.json').write_text(json.dumps(dict(owner_ref='owner',owner_user_id='user',
            profile='default',home=str(home),read_scopes=[GRANT['scope']],write_scopes=[GRANT['scope']])))
        (home/'mimi_memory_transport.json').write_text(json.dumps(dict(socket_path=str(root/'host'),
            selectors={GRANT['scope']:dict(selector='trusted',read=True,write=True)})))
        with patch.dict(os.environ,HERMES_HOME=str(home)):
            provider = MimiMemoryProvider()
            provider.initialize('already-open-B',hermes_home=str(home),user_id='user',agent_identity='default')
        manager = MemoryManager()
        manager.add_provider(provider)
        agent = SimpleNamespace(_memory_store=None, _memory_manager=manager, enabled_toolsets=['memory'])
        self.assertIn('Unique memory sentinel','\n'.join(_memory_parts(agent)))
        removed = self.call('forget',dict(scope=GRANT['scope'],subject_key='style',expected_version=1,
            expected_scope_revision='1',request_key='socket-delete'))
        self.assertTrue(removed['receipt']['applied'])
        manager.on_turn_start(2,'next',author_id='user')
        self.assertNotIn('Unique memory sentinel','\n'.join(_memory_parts(agent)))
        self.assertEqual(backend.snapshot(AUTH,GRANT['scope'])['facts'],[])


# unittest would otherwise run inherited adapter cases again. Keep only the
# cross-boundary case while using the same genuine Core setup/route helpers.
def load_tests(loader, tests, pattern):
    import unittest
    return unittest.TestSuite([SocketTests('test_real_socket_adapter_and_other_provider_next_prompt')])
