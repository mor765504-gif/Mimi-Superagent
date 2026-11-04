from core.tests.authority_fixture import trusted_tools, bind_server
import json
import tempfile
import unittest
from pathlib import Path
from datetime import timedelta, datetime, timezone
from unittest.mock import patch

from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.tools import mcp_server
from assisthub_core.tools.registry import call_tool, ToolContext
from assisthub_core.tasks import TaskInputError
from .test_subscriptions import NOW


WRITES = {'record_subscription', 'record_subscription_observation', 'manage_subscription_reminder'}


class Interfaces(unittest.TestCase):
    def test_mcp_socket_roundtrip_permissions_and_worker(self):
        from adapters.subscriptions import mcp_server as subscription_mcp
        from adapters.subscriptions.reminder import run_once
        with tempfile.TemporaryDirectory(prefix='p8-', dir='/tmp') as td:
            p = Path(td)
            with CoreServer(p/'db', p/'blobs', p/'sock') as server:
                client = bind_server(server)
                dispatcher = mcp_server.CoreDispatcher(p/'sock', binding_ref=client.binding_ref)
                listed = subscription_mcp.handle_message({'id': 1, 'method': 'tools/list'}, dispatcher)['result']['tools']
                names = {item['name'] for item in listed}
                self.assertEqual(names, {'get_subscriptions'})  # write tools suspended from MCP (2026-10-01)
                for name in WRITES:
                    self.assertEqual(subscription_mcp.handle_message({'id': 9, 'method': 'tools/call', 'params': {'name': name, 'arguments': {}}}, dispatcher)['error']['code'], -32602)
                self.assertEqual((p/'sock').stat().st_mode & 0o777, 0o660)
                self.assertEqual(subscription_mcp.handle_message({'id': 2, 'method': 'tools/call', 'params': {'name': 'record_task'}}, dispatcher)['error']['code'], -32602)
                def tool(name, args):
                    if name in WRITES:  # suspended from MCP; the Core implementation is still exercised
                        result = client.tool(name, args)
                        self.assertNotEqual(result['status'], 'unavailable')
                        return result
                    wire = subscription_mcp.handle_message({'id': 3, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}, dispatcher)
                    self.assertFalse(wire['result']['isError'])
                    return json.loads(wire['result']['content'][0]['text'])
                a = tool('record_subscription', dict(service_name='Example', source_ref='manual:yes', request_key='a',
                         status='active', renewal_at='2026-10-03T08:00:00Z'))['data']['asset']
                self.assertEqual(tool('record_subscription_observation', dict(asset_id=a['asset_id'], kind='balance',
                                 observed_at=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(), original_value=None, source_ref='api:balance', raw_locator='response:1',
                                 verification='unavailable', source_type='manual', request_key='obs'))['data']['observation']['original_value'], None)
                rem = tool('manage_subscription_reminder', dict(action='create', asset_id=a['asset_id'], reminder_type='renewal', lead_days=3, request_key='r'))
                self.assertTrue(rem['data']['applied'])
                self.assertEqual(len(tool('get_subscriptions', {'service': 'Example'})['data']['assets']), 1)
                server.subscription_service.clock = lambda: NOW
                with patch('assisthub_core.jobs._now', return_value=NOW):
                    result = run_once(client.subscriptions, lambda p: {'status': 'sent', 'message_id': 'local-fake'})
                self.assertEqual(result['status'], 'sent')
                denied = client.tool('record_subscription', {'service_name': 'x', 'source_ref': 'x', 'request_key': 'x', 'owner': 'forged'})
                self.assertEqual(denied['status'], 'unavailable')
                with self.assertRaises(CoreError):
                    client.subscriptions('purchase', {})
                # The helper is unavailable in a reader-only context.
                readonly = ToolContext(lambda: None, {}, now=lambda: NOW, **trusted_tools())
                result = call_tool('record_subscription', {}, readonly)
                self.assertEqual(result['status'], 'unavailable')

    def test_in_process_mcp_core_dispatch_persists_and_fences(self):
        from types import SimpleNamespace
        from assisthub_core.server import _RequestHandler
        from assisthub_core.store import Store
        from assisthub_core.subscriptions.worker import ReminderService
        from adapters.subscriptions import mcp_server as sub_mcp
        from adapters.subscriptions.reminder import run_once
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td)/'db', Path(td)/'blobs') as st:
                from assisthub_core.memory_service import _writer_fence
                _writer_fence(st)
                handler = object.__new__(_RequestHandler)
                service = ReminderService(st, clock=lambda: NOW)
                auth = trusted_tools()
                handler.server = SimpleNamespace(store=st, owner_server=SimpleNamespace(subscription_service=service, tool_authority=auth['authority']))
                class Dispatcher:
                    def call(self, name, args):
                        return handler._call_op('tool', {'name': name, 'args': args, 'binding_ref':auth['binding_ref']})
                def tool(name, args):
                    if name in WRITES:  # suspended from MCP; call the Core tool op directly
                        return Dispatcher().call(name, args)
                    wire = sub_mcp.handle_message({'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}, Dispatcher())
                    return json.loads(wire['result']['content'][0]['text'])
                asset = tool('record_subscription', {'service_name': 'Local', 'status': 'active', 'renewal_at': '2026-10-03T08:00:00Z',
                             'source_ref': 'manual:confirmed', 'request_key': 'a'})['data']['asset']
                aid = asset['asset_id']
                obs = tool('record_subscription_observation', {'asset_id': aid, 'kind': 'balance', 'source_type': 'manual',
                           'original_value': None, 'verification': 'unavailable', 'source_ref': 'api:response', 'raw_locator': 'request:1',
                           'observed_at': '2026-09-01T00:00:00Z', 'request_key': 'obs'})
                self.assertTrue(obs['data']['applied'])
                reminder = tool('manage_subscription_reminder', {'action': 'create', 'asset_id': aid, 'lead_days': 3, 'request_key': 'r'})
                self.assertTrue(reminder['data']['applied'])
                self.assertEqual(tool('get_subscriptions', {})['data']['assets'][0]['asset_id'], aid)
                def call(operation, args):
                    return handler._call_op('subscriptions', {'operation': operation, 'args': args})
                with patch('assisthub_core.jobs._now', return_value=NOW):
                    self.assertEqual(run_once(call, lambda p: {'status': 'sent', 'message_id': 'fake-local'})['status'], 'sent')
                bad = sub_mcp.handle_message({'id': 1, 'method': 'tools/call', 'params': {'name': 'record_subscription',
                          'arguments': {'service_name': 'forged', 'owner': 'other', 'source_ref': 'x', 'request_key': 'x'}}}, Dispatcher())
                self.assertEqual(bad['error']['code'], -32602)
                forged = Dispatcher().call('record_subscription', {'service_name': 'forged', 'owner': 'other', 'source_ref': 'x', 'request_key': 'x'})
                self.assertEqual(forged['status'], 'unavailable')

    def test_four_tool_schemas_match_implemented_inputs(self):
        from assisthub_core.subscriptions.tools import TOOL_SPECS as SUBSCRIPTION_SPECS
        specs = {s['name']: s for s in SUBSCRIPTION_SPECS}
        self.assertIn('record_subscription', specs)
        self.assertEqual({s['name'] for s in mcp_server.TOOL_SPECS} & WRITES, set())
        for name in ('get_subscriptions', 'record_subscription', 'record_subscription_observation', 'manage_subscription_reminder'):
            self.assertFalse(specs[name]['inputSchema']['additionalProperties'])
            self.assertNotIn('owner', specs[name]['inputSchema']['properties'])


class Extraction(unittest.TestCase):
    def material(self, **overrides):
        data = dict(asset_id='asset', kind='usage', source_ref='file:invoice', raw_locator='pdf:sha/page:1',
                    source_type='document', observed_at=NOW.isoformat(), text='Usage USD 12.40. Plan Basic.',
                    locators={'page:1/line:1': 'Usage USD 12.40.', 'page:1/line:2': 'Plan Basic.'})
        data.update(overrides)
        return data

    def test_supported_fields_need_matching_locator_unsupported_unknown(self):
        from adapters.subscriptions.ingest import extract
        result = extract(self.material(), lambda material: {'fields': {
            'original_value': {'value': '12.40', 'supported': True, 'source_locator': 'page:1/line:1'},
            'original_currency': {'value': 'USD', 'supported': True, 'source_locator': 'page:1/line:1'},
            'renewal_at': {'value': '2026-10-30T00:00:00Z', 'supported': False},
            'product_plan': {'value': 'Basic', 'supported': True},
            'auto_renew': {'value': True, 'supported': True, 'source_locator': 'page:1/line:2'},
        }}, NOW)
        self.assertEqual(result['observation']['original_value'], '12.40')
        self.assertIsNone(result['fields']['renewal_at'])
        self.assertIsNone(result['fields']['product_plan'])
        self.assertIsNone(result['fields']['auto_renew'])
        self.assertEqual(result['observation']['verification'], 'unverified')
        self.assertIn('product_plan', result['unknown_fields'])

    def test_usage_cannot_become_balance_or_future_observation(self):
        from adapters.subscriptions.ingest import extract
        with self.assertRaises(TaskInputError):
            extract(self.material(), lambda _: {'kind': 'balance', 'fields': {}}, NOW)
        with self.assertRaises(TaskInputError):
            extract(self.material(observed_at=(NOW+timedelta(days=1)).isoformat()), lambda _: {'fields': {}}, NOW)
        with self.assertRaises(TaskInputError):
            extract(self.material(raw_locator=''), lambda _: {'fields': {}}, NOW)

    def test_unknown_locator_and_unavailable_parser_stay_unknown_and_stale_visible(self):
        from adapters.subscriptions.ingest import extract
        result = extract(self.material(observed_at=(NOW-timedelta(days=30)).isoformat()), lambda _: {'fields': {
            'original_value': {'value': '0', 'supported': True, 'source_locator': 'invented'},
            'original_currency': {'value': 'USD', 'supported': True, 'source_locator': 'invented'}}}, NOW)
        self.assertIsNone(result['observation']['original_value'])
        self.assertTrue(result['stale'])
        self.assertEqual(result['observation']['verification'], 'unknown')
        empty = extract(self.material(), None, NOW)
        self.assertEqual(empty['status'], 'unavailable')
        self.assertIsNone(empty['observation'])

    def test_provider_unavailable_never_fabricates_zero(self):
        from adapters.subscriptions.ingest import provider_balance
        result = provider_balance('asset', 'api:provider', 'request:1', NOW, {'status': 'unavailable'})
        self.assertIsNone(result['original_value'])
        self.assertEqual(result['verification'], 'unavailable')
        with self.assertRaises(TaskInputError):
            provider_balance('asset', 'api:provider', 'request:1', NOW, {'status': 'ok', 'kind': 'usage', 'value': '2', 'currency': 'USD'})

    def test_deterministic_parser_precedes_extractor_and_cannot_mutate_source_kind(self):
        from adapters.subscriptions.ingest import extract
        def should_not_run(material):
            self.fail('parser already produced a result')
        result = extract(self.material(), should_not_run, NOW, parser=lambda m: {'fields': {}})
        self.assertEqual(result['observation']['kind'], 'usage')
        def mutating_extractor(material):
            material['kind'] = 'balance'
            return {'kind': 'balance', 'fields': {}}
        with self.assertRaises(TaskInputError):
            extract(self.material(), mutating_extractor, NOW)
