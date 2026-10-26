"""U05 real Core/guard/provider checks; no production data or model calls."""
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
from assisthub_core.store import Store
from assisthub_core.memory_service import MemoryService, bind_host_memory


def _load_test_provider():
    """Load production code with the pinned native ABC, scoped to this import.

    The fixture is the unmodified public interface, not a replacement provider.
    Private module names and temporary native aliases avoid contaminating other
    tests or depending on an installed Hermes checkout. See fixture provenance.
    """
    fixture = BACKEND/'tests/ui26/mimi_memory/native_interface/memory_provider.py'
    plugin = BACKEND/'deploy/hermes/plugins/mimi_memory'
    native_name = '_ui26_u05_native_memory_interface'
    package_name = '_ui26_u05_production_mimi_memory'
    native_spec = importlib.util.spec_from_file_location(native_name, fixture)
    native = importlib.util.module_from_spec(native_spec)
    agent = ModuleType('agent')
    agent.__path__ = []
    agent.memory_provider = native
    package = ModuleType(package_name)
    package.__path__ = [str(plugin)]
    provider_spec = importlib.util.spec_from_file_location(package_name+'.provider', plugin/'provider.py')
    provider = importlib.util.module_from_spec(provider_spec)
    with patch.dict(sys.modules, {native_name: native, 'agent': agent,
            'agent.memory_provider': native, package_name: package,
            provider_spec.name: provider}):
        native_spec.loader.exec_module(native)
        provider_spec.loader.exec_module(provider)
    return provider.MimiMemoryProvider


MimiMemoryProvider = _load_test_provider()


class ServiceClient:
    """In-process transport boundary; the actual MemoryService owns all rules."""
    def __init__(self, service):
        self.service = service

    def memory(self, operation, args, *, selector):
        return self.service.call(operation, args, selector)


class BoundPort:
    def __init__(self, service):
        self.service = service

    def get_memory_snapshot(self):
        return self.service.call('get_memory_snapshot', {}, 'trusted')

    def replay_status(self, idempotency_key, payload_digest):
        return self.service.call('replay_status', dict(idempotency_key=idempotency_key,
            payload_digest=payload_digest), 'trusted')

    def upsert_context(self, **args):
        return self.service.call('upsert_context', args, 'trusted')

    def withdraw_context(self, **args):
        return self.service.call('withdraw_context', args, 'trusted')


class CoreProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp', prefix='u05-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(self.store.close)
        self.guard = bind_host_memory(self.store, provision=True)
        self.grant = dict(owner_ref='owner', scope='shared:preferences', read=True, write=True)
        self.service = MemoryService(self.store, {'trusted': self.grant},
            lambda: datetime.now(timezone.utc), recovery_guard=self.guard)
        self.home = self.root/'home'
        self.home.mkdir()
        (self.home/'mimi_memory.json').write_text(json.dumps(dict(owner_ref='owner',
            owner_user_id='user', profile='default', home=str(self.home),
            read_scopes=[self.grant['scope']], write_scopes=[self.grant['scope']])))

    def provider(self, session):
        with patch.dict(os.environ, HERMES_HOME=str(self.home)):
            provider = MimiMemoryProvider(lambda binding, scope: BoundPort(self.service))
            provider.initialize(session, hermes_home=str(self.home), user_id='user')
        self.assertEqual(provider.unavailable_reason(), '')
        return provider

    def put(self, summary='U05 unique sentinel'):
        return self.service.call('upsert_context', dict(subject_key='style', summary=summary,
            request_key='create', expected_version=0, expected_scope_revision='0'), 'trusted')

    def test_other_open_session_next_prompt_drops_withdrawn_fact(self):
        fact = self.put()['context']
        session_b = self.provider('B')
        self.assertIn('U05 unique sentinel', session_b.system_prompt_block())
        receipt = self.service.call('withdraw_context', dict(subject_key='style',
            expected_version=fact['version'], request_key='delete', expected_scope_revision='1'), 'trusted')
        self.assertTrue(receipt['applied'])
        session_b.on_turn_start(2, 'next', author_id='user')
        self.assertNotIn('U05 unique sentinel', session_b.system_prompt_block())
        snapshot = self.service.call('get_memory_snapshot', {}, 'trusted')
        self.assertEqual(snapshot['facts'], [])
        self.assertEqual(snapshot['scope_revision'], '2')
        self.assertEqual(set(snapshot['tombstones'][0]), {'subject_key','version','updated_at'})
        stale = self.service.call('upsert_context', dict(subject_key='style', summary='stale',
            expected_version=1), 'trusted')
        self.assertEqual(stale['reason'], 'withdrawn')

    def test_prompt_accessor_revalidates_even_without_turn_hook_and_recovers(self):
        self.put()
        provider = self.provider('B')
        with patch.object(self.service, 'call', side_effect=RuntimeError('offline')):
            self.assertEqual(provider.system_prompt_block(), '')
            self.assertEqual(provider._known, {})
        self.assertIn('U05 unique sentinel', provider.system_prompt_block())

    def test_version_conflict_does_not_overwrite_new_fact(self):
        self.put()
        update = self.service.call('upsert_context', dict(subject_key='style', summary='new',
            expected_version=1, expected_scope_revision='1'), 'trusted')
        self.assertTrue(update['applied'])
        stale = self.service.call('withdraw_context', dict(subject_key='style',
            expected_version=1, expected_scope_revision='1'), 'trusted')
        self.assertEqual(stale['reason'], 'version_conflict')
        self.assertEqual(self.service.call('get_memory_snapshot', {}, 'trusted')['facts'][0]['summary'], 'new')

    def test_unknown_postwrite_revision_quarantines_until_explicit_recall(self):
        provider = self.provider('A')
        original = self.service.call
        reads = 0
        def readback_failure(operation, args, selector):
            nonlocal reads
            if operation == 'get_memory_snapshot':
                reads += 1
                if reads == 2: raise RuntimeError('readback failed')
            return original(operation, args, selector)
        with patch.object(self.service, 'call', side_effect=readback_failure):
            receipt = json.loads(provider.handle_tool_call('mimi_memory_remember',
                dict(scope=self.grant['scope'], subject_key='style', summary='committed sentinel')))
        self.assertTrue(receipt['applied'])
        self.assertIsNone(receipt['revision'])
        self.assertEqual(provider.system_prompt_block(), '')
        recall = json.loads(provider.handle_tool_call('mimi_memory_recall', dict(scope=self.grant['scope'])))
        self.assertEqual(recall['facts'][0]['summary'], 'committed sentinel')
        self.assertIn('committed sentinel', provider.system_prompt_block())


if __name__ == '__main__':
    unittest.main()
