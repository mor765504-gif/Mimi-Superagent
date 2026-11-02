"""Real AF_UNIX Core + MCP dispatch; all external execution is fake."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import query, NOW
from adapters.flight_compare.mcp_server import FlightTools, dispatch
from adapters.flight_compare.intelligence import (
    RemotePromotionFinder, Flags, ExecutionResult, PublicSource, ingress_key,
)
from adapters.flight_compare.promotions import Material, ImportContext
from adapters.flight_compare.tests.test_orchestration import Fake, unavailable_promotions


class Transport(Fake):
    async def quote(self, off, ctx):
        return {'status': 'login_required', 'required_user_action': 'normal_login_needed'}


class Research:
    def __init__(self):
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return ExecutionResult('ok', {
            'materials': [Material('public-test', 'text', '满1000减80')],
            'sources': [PublicSource('https://www.trip.com/hot/trip.com-promo-code/', 'web', 'success')],
        }, evidence=('public-test',), usage_refs=('usage-test',))


class CoreBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.server = CoreServer(root/'db', root/'blobs', root/'sock',
            service_scopes={'frugal': {'owner': 'u', 'chat': 'chat', 'profile': 'frugal'}})
        self.server.start()
        self.addCleanup(self.server.stop)
        self.server.travel_service = TravelService(self.server.store, 'u', 'chat', clock=lambda: NOW, allow_synthetic=True)
        self.client = CoreClient(root/'sock')
        self.configure_tools()

    def configure_tools(self):
        self.research = Research()
        self.finder = RemotePromotionFinder(self.client, self.research, flags=Flags(find=True), context=ImportContext(NOW))
        self.tools = FlightTools(self.client, {'synthetic_ota_a': Transport('synthetic_ota_a', 'success')},
            promotion_service=self.finder, promotion_fetcher=unavailable_promotions)
        spec = importlib.util.spec_from_file_location('int3a_ingress', Path(__file__).resolve().parents[3]/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        self.plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.plugin)
        self.plugin.client = lambda: self.client
        self.plugin.session_value = lambda key: 'frugal'
        self.event = 0

    def ingress(self, name, args):
        self.event += 1
        who = dict(sender_id='u', chat_id='chat', message_id='event-'+str(self.event))
        self.plugin.identity = lambda: who
        self.plugin.pre_llm_call(user_message='满1000减80')
        with patch.dict(os.environ, {'FRUGAL_PROMOTION_FIND_ENABLED': 'true'}):
            gate = self.plugin.pre_tool_call(tool_name=name, args=dict(args, request_key='model-forgery'))
        self.assertEqual(gate['action'], 'modify', gate)
        return gate['args']

    def call(self, name, args):
        response = dispatch({'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}, self.tools)
        return json.loads(response['result']['content'][0]['text'])

    def comparison(self):
        q = query(); q['provider_scope'] = ['synthetic_ota_a']
        result = self.call('compare_flights', self.ingress('compare_flights', {'query': q}))
        self.assertNotEqual(result['status'], 'unavailable', result)
        return self.client.travel('read_comparison', {'comparison_id': result['data']['comparison_id']})

    def test_compare_flights(self):
        snapshot = self.comparison()
        self.assertEqual(len(snapshot['offers']), 1)
        self.assertEqual(snapshot['coverage']['sources'][0]['status'], 'success')
        denied = self.call('compare_flights', {'query': query(), 'request_key': 'model-forgery'})
        self.assertEqual(denied['status'], 'unavailable')

    def test_get_flight_comparison(self):
        snapshot = self.comparison()
        result = self.call('get_flight_comparison', {'comparison_id': snapshot['comparison_id'], 'view': 'offers'})
        self.assertNotEqual(result['status'], 'unavailable', result)
        self.assertEqual(len(result['data']['offers']), 1)

    def test_verify_flight_offer(self):
        snapshot = self.comparison(); saved = snapshot['offers'][0]
        args = self.ingress('verify_flight_offer', dict(comparison_id=snapshot['comparison_id'],
            offer_id=saved['offer_id'], expected_offer_version=saved['version']))
        result = self.call('verify_flight_offer', args)
        self.assertEqual(result['data']['status'], 'login_required', result)
        self.assertEqual(self.call('verify_flight_offer', args)['data'], result['data'])

    def test_import_travel_offer(self):
        args = self.ingress('import_travel_offer', {'material_ref': 'model-forgery', 'material_type': 'text'})
        result = self.call('import_travel_offer', args)
        self.assertTrue(result['data']['stored'], result)
        self.assertFalse(result['data']['applied'])
        self.assertEqual(self.call('import_travel_offer', args)['data'], result['data'])

    def test_manage_flight_watch(self):
        snapshot = self.comparison()
        args = self.ingress('manage_flight_watch', dict(operation='create', comparison_id=snapshot['comparison_id'],
            condition={'currency': 'CNY', 'below_minor': 50000}, schedule={'interval_hours': 24},
            expires_at='2026-10-01T00:00:00+00:00'))
        result = self.call('manage_flight_watch', args)
        self.assertTrue(result['data']['applied'], result)
        self.assertEqual(self.call('manage_flight_watch', args)['data'], result['data'])

    def test_find_travel_promotions(self):
        snapshot = self.comparison()
        args = self.ingress('find_travel_promotions', {'comparison_id': snapshot['comparison_id']})
        result = self.call('find_travel_promotions', args)
        self.assertEqual(result['data']['candidate_count'], 1, result)
        self.assertFalse(result['data']['applied'])
        self.assertEqual(self.call('find_travel_promotions', args)['data'], result['data'])
        self.assertEqual(len(self.research.calls), 1)
        self.assertNotIn('request_key', self.research.calls[0].input)
        forged = dict(args, request_key=ingress_key('forged', snapshot['revision']))
        self.assertEqual(self.call('find_travel_promotions', forged)['status'], 'unavailable')
        self.assertEqual(len(self.research.calls), 1)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM p7_candidates').fetchone()[0], 1)

    def test_pending_and_missing_executor_do_not_repeat(self):
        snapshot = self.comparison()
        args = self.ingress('find_travel_promotions', {'comparison_id': snapshot['comparison_id']})
        key = json.loads(args['request_key'])
        common = dict(comparison_id=args['comparison_id'], request_key=key['key'], expected_revision=key['revision'])
        self.client.promotions('prepare', common)
        result = self.call('find_travel_promotions', args)
        self.assertEqual(result['data']['gaps'], ['request_in_progress'])
        self.assertEqual(self.research.calls, [])
        args = self.ingress('find_travel_promotions', {'comparison_id': snapshot['comparison_id']})
        self.finder.executor = None
        result = self.call('find_travel_promotions', args)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['data']['candidate_count'], 0)
        self.assertEqual(self.call('find_travel_promotions', args)['data'], result['data'])


class LocalBusinessBoundary(CoreBoundary):
    """Supplemental direct service check; explicitly NOT socket acceptance."""
    def setUp(self):
        from types import SimpleNamespace
        from assisthub_core.store import Store
        from assisthub_core.service_host import CoreServiceHost, ServiceRejected
        from assisthub_core.travel.contracts import TravelError
        from assisthub_core.core_protocol import CoreError
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        store = Store(root/'db', root/'blobs')
        self.addCleanup(store.close)
        travel = TravelService(store, 'u', 'chat', clock=lambda: NOW, allow_synthetic=True)
        services = CoreServiceHost(store, {'frugal': {'owner': 'u', 'chat': 'chat', 'profile': 'frugal'}})
        class DirectClient:
            def travel(self, operation, args):
                try:
                    return travel.call(operation, args)
                except TravelError as exc:
                    raise CoreError('BAD_REQUEST', str(exc)) from exc
            def promotions(self, operation, args):
                try:
                    return services.call('promotions', {'scope': 'frugal', 'operation': operation, 'args': args})
                except ServiceRejected as exc:
                    raise CoreError('SERVICE_REJECTED', str(exc)) from exc
        self.server = SimpleNamespace(store=store)
        self.client = DirectClient()
        self.configure_tools()

    def test_revision_query_and_identity_cannot_be_forged(self):
        snapshot = self.comparison()
        args = self.ingress('find_travel_promotions', {'comparison_id': snapshot['comparison_id']})
        key = json.loads(args['request_key'])
        for forged in (dict(args, query='changed'), dict(args, owner='other'),
                       dict(args, expected_revision=snapshot['revision']),
                       dict(args, request_key=ingress_key(key['key'], key['revision'] + 1))):
            self.assertEqual(self.call('find_travel_promotions', forged)['status'], 'unavailable')
        self.assertEqual(self.research.calls, [])

    def test_lost_finish_response_recovers_without_external_retry(self):
        from assisthub_core.core_protocol import CoreUnavailable
        snapshot = self.comparison()
        args = self.ingress('find_travel_promotions', {'comparison_id': snapshot['comparison_id']})
        original = self.client.promotions
        def lost_response(operation, arguments):
            result = original(operation, arguments)
            if operation == 'finish':
                raise CoreUnavailable('fixture-lost-response')
            return result
        self.client.promotions = lost_response
        self.assertEqual(self.call('find_travel_promotions', args)['status'], 'unavailable')
        result = self.call('find_travel_promotions', args)
        self.assertEqual(result['data']['candidate_count'], 1)
        self.assertEqual(len(self.research.calls), 1)


class Stdio(unittest.TestCase):
    def test_enabled_entrypoint_lists_and_fails_closed_without_core(self):
        import subprocess
        import sys
        requests = [{'id': 1, 'method': 'tools/list'}, {'id': 2, 'method': 'tools/call',
            'params': {'name': 'find_travel_promotions', 'arguments': {'comparison_id': 'missing',
                'request_key': ingress_key('forged', 1)}}}]
        env = {'PATH': os.environ['PATH'], 'PYTHONPATH': 'core:.', 'PYTHONDONTWRITEBYTECODE': '1',
               'ASSISTHUB_CORE_SOCKET': '/nonexistent-int3a-test', 'FRUGAL_PROMOTION_FIND_ENABLED': 'true'}
        proc = subprocess.run([sys.executable, '-m', 'adapters.flight_compare.mcp_server'],
            input=''.join(json.dumps(r)+'\n' for r in requests), env=env,
            capture_output=True, text=True, check=True, timeout=15)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies[0]['result']['tools']), 6)
        self.assertTrue(replies[1]['result']['isError'])
        self.assertNotIn('skills_release', proc.stdout)
        self.assertNotIn('learning_host', proc.stdout)
