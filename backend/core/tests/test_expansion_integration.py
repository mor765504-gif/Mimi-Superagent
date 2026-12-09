from core.tests.authority_fixture import trusted_tools
"""Temporary Core + host-scoped Moodle service + fake provider/publisher."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from assisthub_core import contracts as c
from assisthub_core.store import Store, open_reader
from assisthub_core.tools import EXPOSED_TOOLS, mcp_server
from assisthub_core.tools import moodle_gateway as gateway
from assisthub_core.tools.registry import ToolContext, call_tool
from adapters.moodle_gateway.service import MoodleGatewayService
from adapters.moodle_gateway.tests.fakes import (
    REF, NOW, result, bundle, FakeNode, FakePublisher, FakePackager, host_context, clock)


class ScopedCachePort:
    """Synthetic host port: an owner/task grants exactly one object, no shared cache."""
    def __init__(self, store, owner, scope, ref):
        self.store, self.owner, self.scope, self.ref = store, owner, scope, ref
        self.key = gateway.gateway_envelopes(result({'object_ref':ref}), observed_at=NOW, attempt_id='1')[0]['idempotency_key']

    def read_cached(self, tool, params, *, owner_ref, account_ref, site_ref):
        if (owner_ref, account_ref, site_ref) != (self.owner, self.ref['account_ref'], self.ref['site_ref']):
            return None
        if params.get('object_ref') != self.ref:
            return None
        row = gateway.latest_object(self.store.conn, self.key)
        return {'result':result(row['payload']['content']), 'as_of':row['last_confirmed_at']} if row else None

    def resolve_bundle(self, bundle_ref, owner_ref):
        if owner_ref == self.owner and bundle_ref == 'bundle:'+self.scope:
            return dict(owner_ref=self.owner, account_ref=self.ref['account_ref'],
                        site_ref=self.ref['site_ref'], bundle=bundle())
        return None


class ExpansionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(lambda:self.store.close())
        from assisthub_core.memory_service import bind_host_memory, MemoryService
        self.memory = MemoryService(self.store, {}, clock,
                                    recovery_guard=bind_host_memory(self.store, provision=True))

    def ctx(self, owner='alice', scope='working:one', service=None):
        return ToolContext(lambda:open_reader(self.store.db_path), {}, clock, self.store.command,
                           owner_ref=owner, scope=scope, moodle_gateway=service,
                           memory=self.memory.bound_port(owner_ref=owner, scope=scope), **trusted_tools(principal=owner, scope=scope))

    def service(self, owner, scope, account, object_id=3001, publisher=None):
        ref = dict(REF, account_ref=account, object_id=object_id)
        port = ScopedCachePort(self.store, owner, scope, ref)
        host = host_context(self.root)
        host.update(owner_ref=owner, account_ref=account, scope=scope)
        service = MoodleGatewayService(FakeNode(), port, host_ctx=host,
                                       publisher=publisher or FakePublisher(), packager=FakePackager(), clock=clock)
        return self.ctx(owner, scope, service), ref

    def test_two_owners_and_two_tasks_isolate_context_and_moodle_cache(self):
        contexts = [self.service('alice','working:one','account-a'),
                    self.service('alice','working:two','account-a',3002),
                    self.service('bob','working:one','account-b')]
        for i, (ctx, ref) in enumerate(contexts):
            response = call_tool('upsert_context', {'subject_key':'same','summary':'task-'+str(i)}, ctx)
            self.assertTrue(response['data']['applied'])
            env = gateway.gateway_envelopes(result({'object_ref':ref,'text':'task-'+str(i)}), observed_at=NOW, attempt_id=str(i))[0]
            self.store.ingest(env)
        for i, (ctx, ref) in enumerate(contexts):
            self.assertEqual(call_tool('get_context', {}, ctx)['data']['items'][0]['summary'], 'task-'+str(i))
            self.assertEqual(call_tool('read_moodle', {'object_ref':ref}, ctx)['data']['text'], 'task-'+str(i))
            for j, (_, other) in enumerate(contexts):
                if i != j:
                    r = call_tool('read_moodle', {'object_ref':other}, ctx)
                    self.assertIn(r['status'], ('unknown','unavailable'))
                    self.assertNotIn('task-'+str(j), str(r))

    def test_stale_fence_through_registry_cache_and_core_latest(self):
        ctx, ref = self.service('alice','working:one','account-a')
        for text, at, attempt in [('new', '2026-10-03T00:01:00Z', '2'), ('old', NOW, '1')]:
            e = gateway.gateway_envelopes(result({'object_ref':ref,'text':text}), observed_at=at, attempt_id=attempt)[0]
            receipt = self.store.ingest(e)
        self.assertEqual(receipt['detail'], 'stale_attempt')
        self.assertIn(receipt['status'], c.SPOOL_RELEASABLE)
        self.assertEqual(call_tool('read_moodle', {'object_ref':ref}, ctx)['data']['text'], 'new')
        self.assertEqual(self.store.conn.execute('SELECT version FROM source_event_latest').fetchone()[0], 1)

    def test_provider_usage_same_attempt_records_once(self):
        u = dict.fromkeys(c.USAGE_FIELDS)
        u.update(attempt_id='synthetic-attempt',subsystem='moodle',provider='synthetic',
                 billing_mode='api',started_at=NOW,input_tokens=5,cached_input_tokens=0,
                 output_tokens=2,cost_usd=None,cost_status='unknown',raw_usage={'synthetic':True})
        self.assertTrue(self.store.record_usage(u))
        self.assertFalse(self.store.record_usage(dict(u, input_tokens=99)))
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*),input_tokens FROM usage_ledger').fetchone()[:], (1,5))

    def test_export_acceptance_is_not_delivery_and_does_not_approve_actions(self):
        publisher = FakePublisher('accepted')
        ctx, _ = self.service('alice','working:one','account-a',publisher=publisher)
        args = {'bundle_ref':'bundle:working:one'}
        r = call_tool('export_moodle_materials', args, ctx)
        self.assertEqual((r['status'], r['pending_count']), ('unknown',1))
        self.assertEqual(r['data']['delivery']['status'], 'accepted')
        self.assertIn('delivery_accepted', r['coverage_gaps'])
        publisher.status = 'delivered'
        r = call_tool('export_moodle_materials', args, ctx)
        self.assertEqual((r['status'],r['pending_count']), ('ok',0))
        action = self.store.command('stage_action', {'action_type':'followup_draft','target':'synthetic-self',
                                                   'payload':{'text':'synthetic'}}, clock())['action']
        receipt = self.store.command('execute_approved_action', {'id':action['id']}, clock())
        self.assertEqual(receipt['reason'], 'not_approved')
        self.assertEqual(receipt['action']['state'], 'staged')

    def test_five_registered_tools_dispatch_only_host_injected_service(self):
        ctx, _ = self.service('alice','working:one','account-a')
        for name in gateway.TOOL_NAMES:
            self.assertEqual(c.NAMED_TOOLS.get(name), gateway.PERMISSION_LEVELS[name])
            with patch.object(gateway, 'dispatch_tool', return_value=c.make_tool_response(name,'unknown',NOW)) as dispatch:
                self.assertEqual(call_tool(name, {}, ctx)['status'], 'unknown')
                dispatch.assert_called_once_with(name, {}, ctx)
            self.assertEqual(call_tool(name, {}, self.ctx())['error'], 'moodle_gateway_not_configured')
        self.assertTrue(set(gateway.TOOL_NAMES) <= set(EXPOSED_TOOLS))
        self.assertTrue(set(gateway.TOOL_NAMES) <= {s['name'] for s in mcp_server.TOOL_SPECS})
        # The reviewed optional specs are advertised only after host discovery.
        listed=mcp_server.handle_message({'id':1,'method':'tools/list'},None)['result']['tools']
        self.assertFalse(set(gateway.TOOL_NAMES) & {s['name'] for s in listed})

    def test_service_binding_mismatch_rejected_before_read_or_export(self):
        ctx, ref = self.service('alice','working:one','account-a')
        wrong = self.ctx('bob','working:one',ctx.moodle_gateway)
        self.assertEqual(call_tool('read_moodle', {'object_ref':ref}, wrong)['error'], 'host_bound_moodle')
        wrong = self.ctx('alice','working:two',ctx.moodle_gateway)
        self.assertEqual(call_tool('export_moodle_materials', {'bundle_ref':'bundle:working:one'}, wrong)['error'], 'host_bound_moodle')

    def test_old_moodle_tool_assignment_ids_and_projection_survive(self):
        ctx = self.ctx()
        ctx.env = {'ASSISTHUB_LEGACY_API_BASE':'https://example.invalid'}
        body = {'assignments':[{'assignment_id':'5713895','title':'Synthetic A2',
                                'description':'Synthetic original','submission_status':'No submissions'}]}
        with patch('assisthub_core.tools.registry._urllib_http_get', return_value=(200,json.dumps(body).encode())):
            r = call_tool('get_moodle_assignments', {'assignment_ids':['5713895']}, ctx)
        self.assertEqual(r['data']['assignments'][0]['assignment_id'], '5713895')
        old = c.make_envelope('moodle','5713895','assignment',body['assignments'][0],NOW)
        self.store.ingest(old)
        self.store.command('sync_source_tasks',{},clock())
        self.assertEqual(self.store.conn.execute('SELECT request_key FROM tasks').fetchone()[0], 'moodle-assignment:moodle:5713895')
        self.assertIn('get_moodle_assignments',EXPOSED_TOOLS)

    def test_server_passes_host_context_to_named_tool_dispatch(self):
        from assisthub_core.server import _RequestHandler, CoreServer
        import inspect
        self.assertIn('tool_owner_ref', inspect.signature(CoreServer).parameters)
        self.assertIn('tool_scope', inspect.signature(CoreServer).parameters)
        self.assertIn('moodle_gateway_factory', inspect.signature(CoreServer).parameters)
        ctx, ref = self.service('alice', 'working:one', 'account-a')
        e = gateway.gateway_envelopes(result({'object_ref':ref,'text':'bound-cache'}), observed_at=NOW, attempt_id='1')[0]
        self.store.ingest(e)
        handler = object.__new__(_RequestHandler)
        auth = trusted_tools(principal='alice', scope='working:one', account='account-a')
        handler.server = SimpleNamespace(owner_server=SimpleNamespace(
            tool_authority=auth['authority'], tool_owner_ref='alice', tool_scope='working:one', moodle_gateway=ctx.moodle_gateway, services=SimpleNamespace(memory=self.memory)))
        with patch.dict('os.environ', {}, clear=True):
            r = handler._call_tool(self.store, {'binding_ref':auth['binding_ref'], 'name':'read_moodle','args':{'object_ref':ref}})
            self.assertEqual(r['data']['text'], 'bound-cache')
            r = handler._call_tool(self.store, {'binding_ref':auth['binding_ref'], 'name':'upsert_context','args':{'subject_key':'bound','summary':'synthetic'}})
            self.assertTrue(r['data']['applied'])
            context = r['data']['context']
            self.assertEqual((context['owner_ref'], context['scope']), ('alice', 'working:one'))
            r = handler._call_tool(self.store, {'binding_ref':auth['binding_ref'], 'name':'withdraw_context','args':{'subject_key':'bound'}})
            self.assertEqual(r['status'], 'unavailable')
            self.assertEqual(r['error'], 'bad_request: expected_version_required')
            self.assertIsNone(r['data'])
            r = handler._call_tool(self.store, {'binding_ref':auth['binding_ref'], 'name':'get_context','args':{}})
            self.assertEqual(r['data']['items'], [context])
            r = handler._call_tool(self.store, {'binding_ref':auth['binding_ref'], 'name':'withdraw_context','args':{
                'subject_key':'bound','expected_version':context['version']}})
            self.assertTrue(r['data']['applied'])
            self.assertIsNone(r['data']['context'])
            self.assertEqual(self.memory.call_bound('get_memory_snapshot', {}, owner_ref='alice',
                scope='working:one')['tombstones'][0]['version'], context['version'] + 1)
