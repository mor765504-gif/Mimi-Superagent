"""Gateway site_ref trailing-slash regression: synthetic node, no live session."""
import copy
import os
from pathlib import Path
import tempfile
import unittest

from adapters.moodle_gateway.node_client import NodeGatewayClient
from adapters.moodle_gateway.runtime import runtime_factory
from adapters.moodle_gateway.tests.fakes import host_context
from assisthub_core.store import Store

REF = dict(site_ref='https://school.invalid', account_ref='synthetic-account',
           course_id=44669, kind='course_module', object_id=5734372)
ROOT = Path(__file__).resolve().parents[3]


class MutatingNode:
    """Wraps the real synthetic node and rewrites identity fields in its replies."""

    def __init__(self, inner, mutate):
        self.inner = inner
        self.mutate = mutate

    def call(self, operation, params, *, request_id=None):
        result = copy.deepcopy(self.inner.call(operation, params, request_id=request_id))
        self._walk(result)
        return result

    def _walk(self, value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ('site_ref', 'account_ref') and isinstance(child, str):
                    value[key] = self.mutate(key, child)
                else:
                    self._walk(child)
        elif isinstance(value, list):
            for child in value:
                self._walk(child)


class BundleSiteRefTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.config = host_context(self.root)
        self.config.update(site_ref=REF['site_ref'], account_ref=REF['account_ref'],
                           core_socket=str(self.root/'worker'), core_host_socket=str(self.root/'host'))
        Path(self.config['staging_dir']).mkdir(mode=0o700)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(self.store.close)

    def service(self, mutate):
        inner = NodeGatewayClient(['node', str(ROOT/'attendance/moodle/gateway/tests/fake_cmid_wire_cli.mjs')],
            env=dict(PATH=os.environ['PATH'], SYNTHETIC_EXPORT_DIR=self.config['staging_dir']))
        env = dict(PATH=os.environ['PATH'], ASSISTHUB_MATERIAL_STAGING_DIR=self.config['staging_dir'],
                   MOODLE_GATEWAY_AUTH_STATE_REF=str(self.root/'unused-synthetic-auth.json'),
                   MOODLE_GATEWAY_BASE_URL=REF['site_ref'])
        node = MutatingNode(inner, mutate) if mutate else inner
        return runtime_factory(self.config, environ=env, node=node)(self.store, owner_ref='synthetic-owner', scope='shared')

    def test_trailing_slash_site_ref_is_canonicalized_to_host_value(self):
        def mutate(key, value):
            return value + '/' if key == 'site_ref' else value
        response = self.service(mutate).get_moodle_assignment_bundle(object_ref=REF, freshness='current')
        self.assertEqual(response['status'], 'ok', response)
        self.assertEqual(response['data']['bundle']['assignment_ref']['site_ref'], REF['site_ref'])

    def test_plain_site_ref_still_succeeds(self):
        response = self.service(None).get_moodle_assignment_bundle(object_ref=REF, freshness='current')
        self.assertEqual(response['status'], 'ok', response)

    def test_different_account_is_still_rejected(self):
        def mutate(key, value):
            return 'other-account' if key == 'account_ref' else value
        with self.assertLogs('adapters.moodle_gateway.service', level='WARNING') as logs:
            response = self.service(mutate).get_moodle_assignment_bundle(object_ref=REF, freshness='current')
        self.assertEqual(response['error']['code'], 'gateway_unavailable')
        self.assertEqual(logs.output, ['WARNING:adapters.moodle_gateway.service:'
                                       'get_moodle_assignment_bundle failed: ValueError'])

    def test_different_site_with_trailing_slash_is_still_rejected(self):
        def mutate(key, value):
            return 'https://other.invalid/' if key == 'site_ref' else value
        response = self.service(mutate).get_moodle_assignment_bundle(object_ref=REF, freshness='current')
        self.assertEqual(response['error']['code'], 'gateway_unavailable')


if __name__ == '__main__':
    unittest.main()
