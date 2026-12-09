"""R5 synthetic JSONL -> service -> isolated Core regression, no live session."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from adapters.moodle_gateway import contract
from adapters.moodle_gateway.node_client import NodeGatewayClient
from adapters.moodle_gateway.runtime import runtime_factory
from adapters.moodle_gateway.tests.fakes import FakeNode, host_context, result
from assisthub_core.store import Store

REF = dict(site_ref='https://school.invalid', account_ref='synthetic-account',
           course_id=44669, kind='course_module', object_id=5734372)
QUERY = 'MGM3782 Assessment 2'
PDF = b'%PDF-1.4\n% Synthetic CLI original\n%%EOF\n'


class BundleCmidTests(unittest.TestCase):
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

    def service(self, node=None, **fixture_env):
        root = Path(__file__).resolve().parents[3]
        node = node or NodeGatewayClient(['node', str(root/'attendance/moodle/gateway/tests/fake_cmid_wire_cli.mjs')],
            env=dict(PATH=os.environ['PATH'], SYNTHETIC_EXPORT_DIR=self.config['staging_dir'], **fixture_env))
        env = dict(PATH=os.environ['PATH'], ASSISTHUB_MATERIAL_STAGING_DIR=self.config['staging_dir'],
                   MOODLE_GATEWAY_AUTH_STATE_REF=str(self.root/'unused-synthetic-auth.json'),
                   MOODLE_GATEWAY_BASE_URL=REF['site_ref'])
        return runtime_factory(self.config, environ=env, node=node)(self.store, owner_ref='synthetic-owner', scope='shared')

    def assert_bundle(self, response):
        self.assertEqual(response['status'], 'ok', response)
        b = response['data']['bundle']
        # Public output omits private web-snapshot locators. Validate the full
        # canonical bundle via the owner-bound port, not its sanitized view.
        stored = self.service().core.resolve_bundle(response['data']['bundle_ref'], 'synthetic-owner')
        contract.validate_bundle(stored['bundle'])
        self.assertEqual(b['assignment_ref'], REF)
        self.assertTrue(response['data']['bundle_ref'])
        self.assertTrue(b['coverage']['complete_within_scope'])
        self.assertEqual(b['rubric']['kind'], 'rubric_ranges')
        self.assertEqual([len(c['levels']) for c in b['rubric']['criteria']], [5]*5)
        self.assertTrue(all(e['cmid'] == 5734372 and e['module_instance_id'] is None for e in b['evidence_refs']))
        original = b['attachments'][0]
        sha = hashlib.sha256(PDF).hexdigest()
        self.assertEqual(original['sha256'], sha)
        self.assertEqual((Path(self.store.blob_dir)/sha).read_bytes(), PDF)

    def test_ref_bundle_is_persisted_and_available_from_cache_after_restart(self):
        service = self.service()
        found = service.search_moodle(QUERY, freshness='current')
        self.assertEqual(found['data']['catalog'][0]['object_ref'], REF)
        response = service.get_moodle_assignment_bundle(object_ref=REF, freshness='current')
        self.assert_bundle(response)
        self.assert_bundle(self.service().get_moodle_assignment_bundle(object_ref=REF))
        stored = service.core.resolve_bundle(response['data']['bundle_ref'], 'synthetic-owner')
        self.assertEqual(stored['bundle']['assignment_ref'], REF)

    def test_query_accepts_assign_course_module(self):
        self.assert_bundle(self.service().get_moodle_assignment_bundle(query=QUERY, freshness='current'))

    def test_non_assign_reference_is_unresolved_not_authorization(self):
        response = self.service(SYNTHETIC_MODULE='page').get_moodle_assignment_bundle(object_ref=REF, freshness='current')
        self.assertEqual(response['status'], 'unavailable')
        self.assertEqual(response['error']['code'], 'assignment_reference_unresolved')

    def test_query_non_assign_candidate_is_rejected(self):
        response = self.service(SYNTHETIC_MODULE='page').get_moodle_assignment_bundle(query=QUERY, freshness='current')
        self.assertEqual(response['error']['code'], 'invalid_arguments')

    def test_query_preserves_multiple_candidates_with_lti_external_handoff(self):
        response = self.service(SYNTHETIC_LTI='1').get_moodle_assignment_bundle(query=QUERY, freshness='current')
        self.assertEqual(response['status'], 'unknown', response)
        candidates = response['data']['candidates']
        self.assertEqual(len(candidates), 2)
        self.assertEqual(next(c for c in candidates if c['module_type'] == 'lti')['status'], 'external_handoff')
        self.assertNotIn('bundle_ref', response['data'])

    def test_cross_site_account_rejected_and_other_course_unresolved(self):
        node = FakeNode()
        service = self.service(node)
        for field in ('site_ref', 'account_ref'):
            response = service.get_moodle_assignment_bundle(object_ref=dict(REF, **{field:'other'}), freshness='current')
            self.assertEqual(response['error']['code'], 'invalid_arguments')
        self.assertEqual(node.calls, [])
        response = self.service().get_moodle_assignment_bundle(object_ref=dict(REF, course_id=44670), freshness='current')
        self.assertEqual(response['error']['code'], 'assignment_reference_unresolved')

    def test_denied_mapping_only_requests_auth_for_real_auth_causes(self):
        cases = [('denied', 'assignment_reference_unresolved', 'unavailable'),
                 ('denied', 'scope_mismatch', 'unavailable'),
                 ('denied', 'invalid_request', 'unavailable'),
                 ('denied', 'synthetic_failure', 'unavailable'),
                 ('denied', 'permission_denied', 'needs_authorization'),
                 ('denied', 'http_forbidden', 'needs_authorization'),
                 ('login_required', 'session_expired', 'needs_authorization')]
        for outcome, code, status in cases:
            with self.subTest(code=code):
                r = result(None, outcome)
                r['error']['code'] = code
                self.assertEqual(contract.to_capability_result(r).status, status)
                response = self.service(FakeNode(r)).search_moodle(QUERY, freshness='current')
                self.assertEqual(response['error']['code'], 'needs_authorization' if status == 'needs_authorization' else code)
