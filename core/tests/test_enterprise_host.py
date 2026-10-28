"""Real socket and temporary Core Store; no production authority or effects."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
from assisthub_core.server import CoreServer
from deploy.mimi_cli.enterprise_service import bind_enterprise
from deploy.mimi_cli import enterprise_binding as projection_module


class EnterpriseSocketTests(unittest.TestCase):
    def setUp(self):
        self.projection = projection_module
        self.temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = datetime.now(timezone.utc)
        binding = self.projection.HostBinding('customer-a', 'alice', 'session', 1)
        self.binding = binding
        grants = tuple(Grant('customer-a', 'alice', 'owner', kind, obj, action,
                             self.now + timedelta(days=1), False)
                       for kind, obj in [('financial_document', 'doc'), ('transcript', 'meeting')]
                       for action in ('read', 'write'))
        grants += (Grant('customer-a', 'alice', 'owner', 'enterprise', 'context', 'read',
                         self.now + timedelta(days=1), False),)
        self.value = self.projection.TrustedProjection(binding, 'owner', AuthoritySnapshot('alice', True, grants))
        self.source = type('Source', (), {'current': lambda _: self.value})()
        self._start()

    def _start(self):
        self.server = CoreServer(self.root/'core.db', self.root/'blobs', self.root/'s',
                                 host_socket_path=self.root/'h', service_scopes={},
                                 memory_authority_path=self.root/'memory-authority')
        self.server.start()
        self.client = CoreClient(self.root/'h')
        self.public = CoreClient(self.root/'s')

    def tearDown(self):
        self.server.stop()

    @contextmanager
    def context(self, selector):
        yield (self.source, self.binding) if selector == 'trusted' else None

    def bind(self, **kwargs):
        return bind_enterprise(self.server.services, self.context,
            clock=lambda: self.now, **kwargs)

    def call(self, domain, operation, args=None, selector='trusted'):
        return self.client.call('enterprise_'+domain, dict(selector=selector, operation=operation, args=args or {}))

    def error(self, code, fn):
        with self.assertRaises(CoreError) as e:
            fn()
        self.assertEqual(e.exception.code, code)

    def test_access_context_host_only_current_binding_and_capabilities(self):
        self.error('SERVICE_REJECTED', lambda: self.public.enterprise_access('trusted'))
        self.error('SERVICE_UNAVAILABLE', lambda: self.client.enterprise_access('trusted'))
        self.bind(finance_key=lambda customer, doc: customer + ':' + doc,
                  material_listing=lambda customer: [])
        expected = dict(version='enterprise-context/1', session_id='session',
                        customer_id='customer-a', principal_id='alice',
                        capabilities=dict(finance='unconfigured', meetings='unconfigured',
                                          browser='unconfigured'))
        self.assertEqual(self.client.enterprise_access('trusted'), expected)
        self.error('SERVICE_REJECTED', lambda: self.client.enterprise_access('missing'))
        self.error('BAD_REQUEST', lambda: self.client.call('enterprise_access',
            dict(selector='trusted', operation='read_context', args={}, principal_id='bob')))
        self.error('BAD_REQUEST', lambda: self.client.call('enterprise_access',
            dict(selector='trusted', operation='read_context', args={'customer_id': 'other'})))
        previous = self.value
        self.value = self.projection.TrustedProjection(
            self.projection.HostBinding('other', 'bob', 'other-session', 2), 'owner',
            AuthoritySnapshot('bob', True, ()))
        self.error('SERVICE_REJECTED', lambda: self.client.enterprise_access('trusted'))
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
        self.error('SERVICE_REJECTED', lambda: self.client.enterprise_access('trusted'))
        self.value = previous
        reads = iter((previous, previous, previous, None))
        self.source.current = lambda: next(reads)
        self.error('SERVICE_REJECTED', lambda: self.client.enterprise_access('trusted'))

    def test_access_context_new_session_and_unconfigured_ports(self):
        self.bind()
        binding = self.projection.HostBinding('customer-b', 'bob', 'session-b', 2)
        grant = Grant('customer-b', 'bob', 'owner', 'enterprise', 'context', 'read',
                      self.now + timedelta(days=1), False)
        self.binding = binding
        self.value = self.projection.TrustedProjection(binding, 'owner', AuthoritySnapshot('bob', True, (grant,)))
        result = self.client.enterprise_access('trusted')
        self.assertEqual((result['customer_id'], result['principal_id'], result['session_id']),
                         ('customer-b', 'bob', 'session-b'))
        self.assertEqual(result['capabilities'], dict(finance='unconfigured', meetings='unconfigured', browser='unconfigured'))

    def test_registration_errors_and_unavailable(self):
        self.error('SERVICE_REJECTED', lambda: self.public.call('enterprise_finance', {}))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'list_materials'))
        self.bind()
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'list_materials'))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'get_minutes'))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'answer'))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'no_such_action'))
        self.error('BAD_REQUEST', lambda: self.client.call('enterprise_finance', dict(selector='trusted', operation='list_materials', args={}, principal='alice')))
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'load_transcript', {'transcript_id':'meeting'}, 'forged'))

    def test_real_store_revision_persistence_and_policy(self):
        key = lambda customer, doc: customer + ':' + doc
        self.bind(finance_key=key, material_listing=lambda customer: [dict(document_id='doc', title='Actual title', revision='r1')])
        cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='42', verification_status='unverified')
        args = dict(document_id='doc', expected=None, revision='r1', cells=[cell])
        self.assertEqual(self.call('finance', 'revise', args)['payload']['revision'], 'r1')
        self.assertEqual(self.call('finance', 'list_materials')['payload'][0]['title'], 'Actual title')
        self.assertEqual(self.call('finance', 'get_revision', dict(document_id='doc', revision='r1'))['payload']['cells'], [cell])
        edit = dict(document_id='doc', revision='r1', cell=cell, text='43', request_key='edit-1')
        from assisthub_core.enterprise_finance import jobs
        has_table = self.server.store.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='finance_edit_receipts'").fetchone() is not None
        if hasattr(jobs, 'edit_cell') and has_table:
            receipt = self.call('finance', 'revise', edit)['payload']
            self.assertEqual(receipt['document_id'], 'doc')
            self.assertEqual(receipt['request_key'], 'edit-1')
            self.assertEqual(self.call('finance', 'revise', edit)['payload'], receipt)
            self.error('BAD_REQUEST', lambda: self.call('finance', 'revise', dict(edit, text='different')))
        else:
            self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'revise', edit))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'revise', args))
        save = dict(transcript_id='meeting', expected_revision=0, segments=[dict(text='hello', start_ms=0, end_ms=20)])
        self.assertEqual(self.call('meetings', 'save_transcript', save)['payload']['revision'], 1)
        self.assertEqual(self.call('meetings', 'save_transcript', save)['outcome'], 'conflict')
        self.assertEqual(self.call('meetings', 'load_transcript', {'transcript_id':'meeting'})['payload']['segments'], save['segments'])
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'load_transcript', {'transcript_id':'meeting'}))
        self.error('SERVICE_REJECTED', lambda: self.call('finance', 'get_revision', {'document_id':'doc', 'revision':'r1'}))
        self.server.stop()
        self._start()
        self.bind(finance_key=key)
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', True, tuple(
            Grant('customer-a', 'alice', 'owner', kind, obj, 'read', self.now + timedelta(days=1), False)
            for kind, obj in [('financial_document', 'doc'), ('transcript', 'meeting')])))
        self.assertEqual(self.call('finance', 'get_revision', {'document_id':'doc','revision':'r1'})['payload']['cells'], [cell])
        self.assertEqual(self.call('meetings', 'load_transcript', {'transcript_id':'meeting'})['payload']['revision'], 1)
        other = self.projection.HostBinding('customer-b', 'alice', 'session', 2)
        self.value = self.projection.TrustedProjection(other, 'owner', self.value.authority)
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'load_transcript', {'transcript_id':'meeting'}))

    def test_policy_change_rolls_back_effect_and_list_filters(self):
        self.bind(finance_key=lambda customer, doc: customer + ':' + doc,
                  material_listing=lambda customer: [dict(document_id='doc', title='Real', revision='r1'),
                                                     dict(document_id='other', title='Hidden', revision='r1')])
        self.assertEqual([m['document_id'] for m in self.call('finance', 'list_materials')['payload']], ['doc'])
        original = self.value
        reads = [0]
        def current():
            reads[0] += 1
            if reads[0] == 3:
                self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
            return self.value
        self.source.current = current
        save = dict(transcript_id='meeting', expected_revision=0, segments=[dict(text='x', start_ms=0, end_ms=1)])
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'save_transcript', save))
        self.source.current = lambda: original
        self.assertEqual(self.call('meetings', 'save_transcript', save)['payload']['revision'], 1)

    def test_same_object_id_is_isolated_between_customers(self):
        self.bind(finance_key=lambda customer, doc: customer + ':' + doc)
        cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='A', verification_status='unverified')
        self.call('finance', 'revise', dict(document_id='doc', expected=None, revision='r1', cells=[cell]))
        self.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=0, segments=[]))
        self.binding = self.projection.HostBinding('customer-b', 'alice', 'session-b', 2)
        grants = tuple(Grant('customer-b', 'alice', 'owner', kind, obj, action, self.now + timedelta(days=1), False)
                       for kind, obj in [('financial_document', 'doc'), ('transcript', 'meeting')]
                       for action in ('read', 'write'))
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', True, grants))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'get_revision', dict(document_id='doc', revision='r1')))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'load_transcript', dict(transcript_id='meeting')))
        cell['text'] = 'B'
        self.call('finance', 'revise', dict(document_id='doc', expected=None, revision='r1', cells=[cell]))
        self.assertEqual(self.call('finance', 'get_revision', dict(document_id='doc', revision='r1'))['payload']['cells'][0]['text'], 'B')
