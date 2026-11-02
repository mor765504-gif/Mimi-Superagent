import importlib
import json
import subprocess
import unittest
from adapters.moodle_gateway import contract
from adapters.moodle_gateway.tests.fakes import cli_argv, result


class NodeClientTests(unittest.TestCase):
    def setUp(self):
        self.Client = importlib.import_module('adapters.moodle_gateway.node_client').NodeGatewayClient

    def client(self, stdout=None, code=0, failure=None, limit=8192):
        self.calls = []
        def runner(argv, **kw):
            self.calls.append((argv, kw))
            if failure:
                raise failure
            reply = result({'catalog': []}, request_id=json.loads(kw['input'])['request_id'])
            output = json.dumps(reply) + '\n' if stdout is None else stdout
            return subprocess.CompletedProcess(argv, code, output, 'cookie=FAKE_SECRET; URL_PRIVATE')
        return self.Client(['node', 'synthetic-cli'], runner=runner, max_output_bytes=limit)

    def assert_failure(self, response, code):
        contract.validate_result(response)
        self.assertEqual(response['outcome'], 'unavailable')
        self.assertIsNone(response['data'])
        self.assertEqual(response['error']['code'], code)
        self.assertNotIn('FAKE_SECRET', json.dumps(response))
        self.assertNotIn('URL_PRIVATE', json.dumps(response))

    def test_argv_and_single_valid_request(self):
        r = self.client().call('catalog', {'query': 'Synthetic; $(ignored)'})
        self.assertEqual(r['outcome'], 'ok')
        argv, kw = self.calls[0]
        self.assertEqual(argv, ['node', 'synthetic-cli'])
        self.assertFalse(kw.get('shell', False))
        self.assertEqual(len(kw['input'].splitlines()), 1)
        contract.validate_request(json.loads(kw['input']))
        self.assertTrue(json.loads(kw['input'])['request_id'])

    def test_request_id_mismatch(self):
        self.assert_failure(self.client(json.dumps(result({}, request_id='other'))).call('catalog', {}), 'gateway_protocol_error')

    def test_non_json_multiline_and_oversize(self):
        for output in ('not json', '{}\n{}\n', 'x'*9000):
            with self.subTest(output=output[:20]):
                self.assert_failure(self.client(output).call('catalog', {}), 'gateway_protocol_error')

    def test_nonzero_exit(self):
        self.assert_failure(self.client(code=5).call('catalog', {}), 'gateway_exit')

    def test_timeout(self):
        self.assert_failure(self.client(failure=subprocess.TimeoutExpired(['fake'], 1)).call('catalog', {}), 'gateway_timeout')

    def test_invalid_contract_ok_gaps_and_login_empty(self):
        r = result({}, request_id='fixed')
        r['coverage_gaps'] = [{'name': 'page', 'status': 'inaccessible'}]
        login = result(None, 'login_required', request_id='fixed')
        login['outcome'] = 'empty'
        for invalid in (r, login):
            with self.subTest(invalid=invalid):
                self.assert_failure(self.client(json.dumps(invalid)).call('catalog', {}, request_id='fixed'), 'gateway_protocol_error')

    def test_invalid_request_never_runs(self):
        client = self.client()
        self.assert_failure(client.call('arbitrary', {}), 'gateway_protocol_error')
        self.assertEqual(self.calls, [])

    def test_real_subprocess_fake_cli(self):
        r = self.Client(cli_argv()).call('read', {})
        contract.validate_result(r)
        self.assertEqual(r['outcome'], 'ok')
