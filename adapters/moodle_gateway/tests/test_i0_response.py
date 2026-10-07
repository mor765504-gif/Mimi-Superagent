"""Actionable outcome survives Moodle's payload replacement and bypass paths."""
import json
import tempfile
import unittest
from unittest.mock import patch
from assisthub_core import contracts
# Import before deployment tests patch CoreClient while lazily importing MCP;
# otherwise their temporary mock can be captured by the module-level reader.
from assisthub_core.tools import mcp_server
from adapters.capability_contracts import CapabilityResult
from adapters.capability_contracts.models import CAPABILITY_STATUSES
from adapters.moodle_gateway.service import MoodleGatewayService
from adapters.moodle_gateway.tests.fakes import (
    NOW, REF, result, bundle, FakeCore, FakeNode, FakePublisher, FakePackager, host_context, clock)


class MoodleResponseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.core = FakeCore(self.tmp.name)
        self.addCleanup(self.core.store.close)
        self.host = host_context(self.tmp.name)
        self.node, self.pub, self.pkg = FakeNode(), FakePublisher(), FakePackager()
        self.service = MoodleGatewayService(self.node, self.core, host_ctx=self.host,
                                           publisher=self.pub, packager=self.pkg, clock=clock)

    def check(self, response, outcome):
        contracts.validate_tool_response(response)
        self.assertEqual(response['contract_version'], '1.1')
        self.assertEqual(response['capability_outcome'], outcome)
        self.assertIn(response['status'], contracts.TOOL_STATUSES)
        if response['status'] == 'unavailable':
            self.assertIsNone(response['data'])
            self.assertNotIn('capability_result', response['error'])
        self.assertNotIn('SECRET_SENTINEL', json.dumps(response))
        return response

    def test_all_eight_at_payload_replacement_boundary_without_raw_error_leak(self):
        # Gateway/v1 only produces a subset. Inject remaining F0 statuses at its
        # conversion seam, retaining the real _response and production builder.
        for status in CAPABILITY_STATUSES:
            with self.subTest(status=status):
                gateway = result(None if status == 'empty' else
                    {'object_ref': REF, 'token': 'SECRET_SENTINEL', 'text': 'Synthetic'})
                gateway['error'] = {'code': 'synthetic_failure', 'message': 'SECRET_SENTINEL'}
                capability = CapabilityResult(status, None if status == 'empty' else gateway,
                                              (), (), (), 'job:synthetic' if status == 'running' else None)
                with patch('adapters.moodle_gateway.service.contract.to_capability_result',
                           return_value=capability):
                    response = self.service._response('read_moodle', gateway)
                self.check(response, status)
                if response['status'] != 'unavailable' and status != 'empty':
                    self.assertEqual(response['data']['text'], 'Synthetic')
                    self.assertNotIn('capability_result', response['data'])
                if status == 'empty':
                    self.assertIsNone(response['data'])

    def test_native_gateway_outcomes_through_live_and_cached_public_reads(self):
        outcomes = {'ok': 'ok', 'partial': 'partial', 'empty': 'empty',
                    'login_required': 'needs_authorization', 'denied': 'unavailable',
                    'unavailable': 'unavailable'}
        for gateway_status, outcome in outcomes.items():
            with self.subTest(gateway_status=gateway_status):
                value = result(None if gateway_status in ('empty', 'login_required', 'denied', 'unavailable')
                               else {'catalog': []}, outcome=gateway_status)
                self.node.response = value
                self.check(self.service.search_moodle(query='Synthetic', freshness='current'), outcome)
                self.core.cached = {'result': value, 'as_of': NOW}
                self.check(self.service.search_moodle(query='Synthetic', freshness='cached'), outcome)

    def test_unpatched_native_partial_through_persisted_live_cache_socket_and_mcp(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.moodle_gateway.runtime import runtime_factory
        node = FakeNode(result({'catalog': [{'object_ref': REF, 'title': 'Synthetic'}]}, outcome='partial'))
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            config = host_context(root)
            config.update(core_socket=root+'/core.sock', core_host_socket=root+'/host.sock')
            from pathlib import Path
            Path(config['staging_dir']).mkdir(mode=0o700)
            env = {'ASSISTHUB_MATERIAL_STAGING_DIR': config['staging_dir'],
                   'MOODLE_GATEWAY_AUTH_STATE_REF': root+'/unused-synthetic-auth.json',
                   'MOODLE_GATEWAY_BASE_URL': 'https://example.invalid'}
            factory = runtime_factory(config, environ=env, node=node)
            server = CoreServer(root+'/core.db', root+'/blobs', root+'/core.sock',
                moodle_gateway_factory=factory, moodle_gateway_owner_ref=config['owner_ref'])
            server.start()
            try:
                client = CoreClient(root+'/core.sock')
                dispatcher = mcp_server.CoreDispatcher(root+'/core.sock')
                for freshness in ('current', 'cached'):
                    response = self.check(client.tool('search_moodle',
                        {'query': 'Synthetic', 'freshness': freshness}), 'partial')
                    self.assertEqual(response['status'], 'unknown')
                    self.assertEqual(response['data']['catalog'][0]['object_ref'], REF)
                    self.assertIn('page2:inaccessible', response['coverage_gaps'])
                    reply = mcp_server.handle_message({'id': 1, 'method': 'tools/call',
                        'params': {'name': 'search_moodle', 'arguments':
                                   {'query': 'Synthetic', 'freshness': freshness}}}, dispatcher)
                    self.assertIn('result', reply, reply)
                    self.check(json.loads(reply['result']['content'][0]['text']), 'partial')
                self.assertEqual(len(node.calls), 2)  # Only the two live reads fetch.
            finally:
                server.stop()

    def test_local_incomplete_not_found_and_running_pending_are_truthful(self):
        response = self.check(self.service._response('get_moodle_assignment_bundle',
                              result({'bundle': bundle(complete=False)}, outcome='partial')), 'partial')
        self.assertEqual(response['status'], 'unknown')
        self.assertFalse(response['data']['complete'])
        response = self.check(self.service._response('read_moodle', result(None, outcome='empty'),
                              explicit_ref=REF), 'unknown')
        self.assertEqual(response['status'], 'unknown')
        self.assertIsNone(response['data'])
        raw = CapabilityResult('running', {'value': 7}, (), (), (), 'job:synthetic')
        with patch('adapters.moodle_gateway.service.contract.to_capability_result', return_value=raw):
            response = self.check(self.service._response('read_moodle', result({'value': 7})), 'running')
        self.assertEqual(response['pending_count'], 1)

    def test_all_eight_through_real_gateway_core_socket_and_mcp_readers(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.moodle_gateway import mcp_server as gateway_mcp
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            server = CoreServer(root+'/core.db', root+'/blobs', root+'/core.sock',
                moodle_gateway_factory=lambda store, **kwargs: self.service,
                moodle_gateway_owner_ref=self.host['owner_ref'])
            server.start()
            try:
                client = CoreClient(root+'/core.sock')
                dispatcher = mcp_server.CoreDispatcher(root+'/core.sock')
                for status in CAPABILITY_STATUSES:
                    with self.subTest(status=status):
                        gateway_status = ('empty' if status == 'empty' else 'unavailable'
                                          if status in ('failed', 'unavailable', 'needs_authorization') else 'ok')
                        self.node.response = result(None if gateway_status != 'ok' else
                            {'object_ref': REF, 'text': 'Synthetic', 'token': 'SECRET_SENTINEL'},
                            outcome=gateway_status)
                        raw = CapabilityResult(status, None if status == 'empty' else self.node.response,
                                               (), (), (), 'job:synthetic' if status == 'running' else None)
                        request = {'id': 1, 'method': 'tools/call', 'params': {'name': 'search_moodle',
                            'arguments': {'query': 'Synthetic', 'freshness': 'current'}}}
                        with patch('adapters.moodle_gateway.service.contract.to_capability_result', return_value=raw):
                            self.check(client.tool('search_moodle', request['params']['arguments']), status)
                            reply = mcp_server.handle_message(request, dispatcher)
                            self.assertIn('result', reply, reply)
                            self.check(json.loads(reply['result']['content'][0]['text']), status)
                            reply = gateway_mcp.handle(request, self.service)
                            self.check(json.loads(reply['result']['content'][0]['text']), status)
                        self.assertEqual(self.node.calls[-1][1]['query'], 'Synthetic')
            finally:
                server.stop()

    def test_queue_cache_miss_and_error_bypasses(self):
        self.check(self.service.search_moodle(query='Synthetic'), 'unknown')
        self.check(self.service.search_moodle(query='Synthetic', owner_ref='attacker'), 'unavailable')
        self.host['limits']['bundle_estimate_s'] = 999
        self.service.host['limits']['bundle_estimate_s'] = 999
        response = self.check(self.service.get_moodle_assignment_bundle(object_ref=REF,
                              freshness='current'), 'running')
        self.assertEqual(response['pending_count'], 1)
        self.assertEqual(self.node.calls, [])
        job = [v for kind, v in self.core.calls if kind == 'enqueue_job'][0]
        self.assertEqual(job['payload']['owner_ref'], self.host['owner_ref'])
        self.assertEqual(job['payload']['account_ref'], REF['account_ref'])

    def test_export_delivery_accepted_unknown_and_exception_paths(self):
        for status, outcome in (('delivered', 'ok'), ('accepted', 'running'), ('unknown', 'unknown')):
            with self.subTest(status=status):
                self.pub.status = status
                self.check(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), outcome)
        self.pub.status = 'delivered'
        package = self.pkg.build({}, self.host['staging_dir'])
        package['external_handoff'] = [{'sha256': 'b'*64}]
        with patch.object(self.pkg, 'build', return_value=package):
            self.check(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), 'partial')
        with patch.object(self.pkg, 'build', side_effect=RuntimeError('SECRET_SENTINEL')):
            response = self.check(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), 'unknown')
            self.assertEqual(response['coverage_gaps'], ['delivery_unknown'])
        self.check(self.service.export_moodle_materials(bundle_ref='bundle:missing'), 'unavailable')

    def test_offline_persistence_spool_stays_ingress_one_zero(self):
        self.core.offline = True
        response = self.check(self.service.read_moodle(object_ref=REF, freshness='current'), 'ok')
        self.assertEqual(response['status'], 'unknown')
        from pathlib import Path
        queued = list(Path(self.host['spool_dir']).rglob('*.json'))
        envelopes = [json.loads(p.read_text()) for p in queued if 'payload' in json.loads(p.read_text())]
        self.assertTrue(envelopes)
        for envelope in envelopes:
            contracts.validate_envelope(envelope)
            self.assertEqual(envelope['contract_version'], '1.0')
            self.assertNotIn('capability_outcome', envelope)
