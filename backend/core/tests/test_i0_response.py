from core.tests.authority_fixture import client_for
"""Response-only 1.1 at actual Core socket and MCP reader boundaries."""
import copy
import json
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core import contracts as c
from assisthub_core.core_protocol import CoreClient, PROTOCOL_VERSION
from assisthub_core.server import CoreServer
from assisthub_core.tools import mcp_server as mcp
from adapters.capability_contracts import CapabilityResult, to_core_semantics
from adapters.capability_contracts.models import CAPABILITY_STATUSES
from adapters.spool.spool import FileSpool

NOW = '2026-10-07T00:00:00Z'


class ResponseContractTests(unittest.TestCase):
    def legacy(self):
        return c.make_tool_response('get_evidence', 'ok', NOW, data={'value': 7})

    def test_optional_field_selects_version_and_exact_enum(self):
        self.assertEqual(set(c.CAPABILITY_OUTCOMES), CAPABILITY_STATUSES)
        old = self.legacy()
        self.assertEqual(old['contract_version'], '1.0')
        self.assertEqual(set(old), set(c.TOOL_FIELDS))
        for status in CAPABILITY_STATUSES:
            with self.subTest(status=status):
                response = c.make_tool_response('get_evidence', 'ok', NOW,
                                                capability_outcome=status)
                self.assertEqual(response['contract_version'], '1.1')
                self.assertEqual(response['capability_outcome'], status)
                self.assertEqual(c.validate_tool_response(response), response)
        for bad in (None, '', 'success', [], {}, 1):
            with self.subTest(bad=bad), self.assertRaises(c.ContractError):
                c.make_tool_response('get_evidence', 'ok', NOW, capability_outcome=bad)

    def test_unknown_fields_enum_and_version_combinations_rejected(self):
        old = self.legacy()
        new = dict(old, contract_version='1.1', capability_outcome='running')
        invalid = [dict(old, contract_version='1.1'), dict(old, contract_version='9'),
                   dict(old, capability_outcome='ok'), dict(new, contract_version='1.0'),
                   dict(new, capability_outcome=None), dict(new, capability_outcome='success'),
                   dict(new, extra=True), dict(old, extra=True)]
        for response in invalid:
            with self.subTest(response=response), self.assertRaises(c.ContractError):
                c.validate_tool_response(response)

    def test_public_status_and_unavailable_null_rules_remain(self):
        self.assertEqual(c.TOOL_STATUSES, ('ok', 'empty', 'unknown', 'unavailable'))
        for status in ('partial', 'running', 'needs_authorization', 'failed'):
            with self.assertRaises(c.ContractError):
                c.make_tool_response('get_evidence', status, NOW, capability_outcome=status)
        with self.assertRaises(c.ContractError):
            c.make_tool_response('get_evidence', 'unavailable', NOW, data={'value': 7},
                                 error='failure', capability_outcome='failed')


class ResponseTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        self.server = CoreServer(root+'/core.db', root+'/blobs', root+'/core.sock')
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = client_for(self.server)
        self.dispatcher = mcp.CoreDispatcher(root+'/core.sock', binding_ref=self.client.binding_ref)

    def test_all_eight_socket_server_client_and_mcp_outcomes(self):
        for status in CAPABILITY_STATUSES:
            with self.subTest(status=status):
                result = CapabilityResult(status, None if status == 'empty' else {'value': 7},
                                          (), (), ('usage:synthetic',),
                                          'job:synthetic' if status == 'running' else None)
                envelope = c.make_tool_response('get_attendance', as_of=NOW, **to_core_semantics(result))
                with patch('assisthub_core.tools.registry.call_tool', return_value=envelope):
                    read = self.client.tool('get_attendance')
                    reply = mcp.handle_message({'id': 1, 'method': 'tools/call',
                        'params': {'name': 'get_attendance', 'arguments': {}}}, self.dispatcher)
                decoded = json.loads(reply['result']['content'][0]['text'])
                self.assertEqual(read, envelope)
                self.assertEqual(decoded, envelope)
                self.assertEqual(decoded['contract_version'], '1.1')
                self.assertEqual(decoded['capability_outcome'], status)
                raw = (decoded['error'] if decoded['status'] == 'unavailable' else decoded['data'])
                self.assertEqual(raw['capability_result'], result.to_dict())
                if decoded['status'] == 'unavailable':
                    self.assertIsNone(decoded['data'])

    def test_invalid_response_is_rejected_by_server_and_actual_client_reader(self):
        good = c.make_tool_response('get_attendance', 'ok', NOW)
        for bad in (dict(good, contract_version='1.1', capability_outcome='surprise'),
                    dict(good, capability_outcome='running'), dict(good, contract_version='1.1'),
                    dict(good, contract_version='1.1', capability_outcome='ok', extra=True)):
            with self.subTest(bad=bad):
                with patch('assisthub_core.tools.registry.call_tool', return_value=bad):
                    self.assertEqual(self.client.tool('get_attendance')['status'], 'unavailable')
                # Bypass only the server validator to exercise the actual client reader.
                with patch('assisthub_core.server._RequestHandler._call_tool', return_value=bad):
                    with self.assertRaises(c.ContractError):
                        self.client.tool('get_attendance')
                    reply = mcp.handle_message({'id': 1, 'method': 'tools/call',
                        'params': {'name': 'get_attendance', 'arguments': {}}}, self.dispatcher)
                    self.assertTrue(reply['result']['isError'])

    def test_old_queued_ingress_roundtrip_and_response_version_does_not_leak(self):
        self.assertEqual(PROTOCOL_VERSION, '1')
        self.assertEqual(c.CONTRACT_VERSION, '1.0')
        env = c.make_envelope('manual', 'queued-before-B', 'note', {'value': 7}, NOW)
        original = copy.deepcopy(env)
        spool = FileSpool(self.tmp.name+'/spool', 'manual')
        spool.append(env)
        receipts = []
        def submit(value):
            self.assertEqual(value, original)
            receipts.append(self.client.ingest(value))
            return receipts[-1]
        spool.drain(submit)
        self.assertEqual(receipts[0]['status'], 'accepted')
        self.assertEqual(self.client.ingest(env)['status'], 'duplicate')
        self.assertEqual(env, original)
        for bad in (dict(env, contract_version='1.1'), dict(env, capability_outcome='ok')):
            with self.assertRaises(c.ContractError):
                c.validate_envelope(bad)
        self.assertEqual(self.client.ping()['contract_version'], '1.0')
