"""Real socket and temporary Core Store; no production authority or effects."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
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
                       for action in ('read', 'write', 'export'))
        grants += (Grant('customer-a', 'alice', 'owner', 'enterprise', 'context', 'read',
                         self.now + timedelta(days=1), False),)
        from deploy.mimi_cli.enterprise_service import FINANCE, MEETINGS
        grants += tuple(Grant('customer-a','alice','owner','enterprise_finance',op,'execute',
            self.now+timedelta(days=1),False) for op in FINANCE)
        grants += tuple(Grant(binding.customer,'alice','owner','enterprise_meetings',op,'execute',self.now+timedelta(days=1),False) for op in MEETINGS)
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
                        customer_id='customer-a', principal_id='alice', generation=1,
                        capabilities=dict(finance='available', meetings='available',
                                          browser='unconfigured'),
                        operations=dict(list_materials='available', get_revision='available',
                                        revise='available', revise_cell='available', answer='unconfigured', export='unconfigured',
                                        load_transcript='available', save_transcript='available',
                                        get_minutes='unconfigured', confirm_action='available', receipt='available', receipt_by_key='available'))
        from deploy.mimi_cli.enterprise_service import FINANCE, MEETINGS
        expected['permissions'] = dict(finance={op:True for op in FINANCE},meetings={op:True for op in MEETINGS})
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
        self.assertEqual(result['capabilities'], dict(finance='unconfigured', meetings='available', browser='unconfigured'))

    def test_access_tracks_real_ports_tables_and_bound_handlers(self):
        service = self.bind()
        before = self.client.enterprise_access('trusted')
        self.assertEqual(before['operations']['get_revision'], 'unconfigured')
        self.assertEqual(before['operations']['list_materials'], 'unconfigured')
        self.assertEqual(before['operations']['save_transcript'], 'available')
        service.finance_key = lambda customer, document: customer + ':' + document
        service.material_listing = lambda customer: []
        after = self.client.enterprise_access('trusted')
        self.assertEqual(after['capabilities']['finance'], 'available')
        for name in ('get_revision', 'list_materials', 'revise', 'load_transcript', 'save_transcript'):
            self.assertEqual(after['operations'][name], 'available')
        for name in ('answer', 'export', 'get_minutes'):
            self.assertEqual(after['operations'][name], 'unconfigured')
        with self.server.store._lock:
            self.server.store.conn.execute('DROP TABLE finance_edit_receipts')
        after_table_removed = self.client.enterprise_access('trusted')
        self.assertEqual(after_table_removed['operations']['revise'], 'available')
        self.assertEqual(after_table_removed['operations']['revise_cell'], 'unconfigured')
        self.assertEqual(after_table_removed['operations']['get_revision'], 'available')
        handler = self.server.services.enterprise_hosts.pop('enterprise_meetings')
        try:
            self.assertEqual(self.client.enterprise_access('trusted')['operations']['load_transcript'], 'unconfigured')
        finally:
            self.server.services.enterprise_hosts['enterprise_meetings'] = handler

    def test_lifecycle_enforcement_and_unrelated_actions(self):
        states = {('meetings', 'save_transcript'): 'paused', ('finance', 'get_revision'): 'retired',
                  ('meetings', 'get_minutes'): 'failed'}
        self.bind(finance_key=lambda customer, doc: customer + ':' + doc,
                  material_listing=lambda customer: [], lifecycle_status=lambda domain, op: states.get((domain, op)))
        projected = self.client.enterprise_access('trusted')
        self.assertEqual(projected['operations']['save_transcript'], 'paused')
        self.assertEqual(projected['operations']['get_revision'], 'retired')
        self.assertEqual(projected['operations']['get_minutes'], 'failed')
        self.assertEqual(projected['operations']['load_transcript'], 'available')
        self.assertEqual(projected['capabilities']['meetings'], 'available')
        save = dict(transcript_id='meeting', expected_revision=0, segments=[])
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'save_transcript', save))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'get_revision', dict(document_id='doc', revision='r1')))
        self.assertEqual(self.call('finance', 'list_materials')['payload'], [])
        states.pop(('meetings', 'save_transcript'))
        self.assertEqual(self.call('meetings', 'save_transcript', save)['payload']['revision'], 1)
        self.assertEqual(self.call('meetings', 'load_transcript', dict(transcript_id='meeting'))['payload']['revision'], 1)
        states[('meetings', 'save_transcript')] = 'retired'
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'save_transcript', dict(save, expected_revision=1)))
        states[('meetings', 'save_transcript')] = 'invalid'
        self.error('SERVICE_UNAVAILABLE', lambda: self.client.enterprise_access('trusted'))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'save_transcript', dict(save, expected_revision=1)))

    def test_lifecycle_change_rolls_back_save(self):
        calls = [0]
        def lifecycle(domain, op):
            if (domain, op) == ('meetings', 'save_transcript'):
                calls[0] += 1
                if calls[0] == 2:
                    return 'paused'
            return None
        self.bind(lifecycle_status=lifecycle)
        save = dict(transcript_id='meeting', expected_revision=0, segments=[])
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'save_transcript', save))
        self.assertEqual(self.call('meetings', 'save_transcript', save)['payload']['revision'], 1)

    def test_registration_errors_and_unavailable(self):
        self.error('SERVICE_REJECTED', lambda: self.public.call('enterprise_finance', {}))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'list_materials'))
        self.bind()
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'list_materials'))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'get_minutes', dict(transcript_id='meeting', revision=1)))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('finance', 'answer', dict(document_id='doc', revision='r1', fact_ids=['f'])))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'no_such_action'))
        self.error('BAD_REQUEST', lambda: self.client.call('enterprise_finance', dict(selector='trusted', operation='list_materials', args={}, principal='alice')))
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'load_transcript', {'transcript_id':'meeting'}, 'forged'))

    def test_actual_finance_evidence_and_minutes_over_socket(self):
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.jobs import begin_processing, complete_sourced_processing
        calls = []
        def generator(snapshot):
            calls.append(snapshot)
            return dict(decisions=[dict(text='Decision', segment_indices=[0])], disagreements=[], unresolved=[], actions=[])
        self.bind(finance_key=lambda customer, doc: customer + ':' + doc, minutes_generator=generator)
        operations = self.client.enterprise_access('trusted')['operations']
        self.assertEqual([operations[k] for k in ('answer', 'export', 'get_minutes', 'confirm_action')],
                         ['unconfigured', 'unconfigured', 'available', 'available'])
        cell = dict(document_id='doc', revision='r1', page=1, table=1, row=1, column=1, text='42', verification_status='unverified')
        self.call('finance', 'revise', dict(document_id='doc', expected=None, revision='r1', cells=[cell]))
        repo = SQLiteRepository(self.server.store)
        job = begin_processing(repo, 'job', 'customer-a:doc', 'r1')
        fact = dict(id='f', payload=dict(value='42', currency='USD', unit='one', period='2025'),
                    sources=[dict(cell, document_id='customer-a:doc')])
        complete_sourced_processing(repo, 'job', job['attempt'], 'customer-a:doc', 'r1', [fact])
        request = dict(document_id='doc', revision='r1', fact_ids=['f'])
        answer = self.call('finance', 'answer', request)['payload']
        self.assertEqual(answer['facts'][0]['sources'][0]['document_id'], 'doc')
        self.assertEqual(json.loads(self.call('finance', 'export', request)['payload']), answer)
        self.error('BAD_REQUEST', lambda: self.call('finance', 'answer', dict(request, fact_ids=['missing'])))
        self.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=0,
                                                     segments=[dict(text='hello', start_ms=0, end_ms=20)]))
        req = dict(transcript_id='meeting', revision=1)
        minutes = self.call('meetings', 'get_minutes', req)['payload']
        self.assertEqual(minutes['sections']['decisions'][0]['segmentIndexes'], [0])
        self.assertEqual(self.call('meetings', 'get_minutes', req)['payload'], minutes)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM enterprise_minutes').fetchone()[0], 1)
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
        self.error('SERVICE_REJECTED', lambda: self.call('finance', 'export', request))
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'get_minutes', req))

    def test_minutes_revocation_during_generation_rolls_back(self):
        def generator(snapshot):
            self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
            return dict(decisions=[], disagreements=[], unresolved=[], actions=[])
        self.bind(minutes_generator=generator)
        self.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=0,
                                                     segments=[dict(text='hello', start_ms=0, end_ms=20)]))
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'get_minutes',
                   dict(transcript_id='meeting', revision=1)))
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM enterprise_minutes').fetchone()[0], 0)

    def test_lifecycle_pause_during_final_policy_check_rolls_back(self):
        paused = [False]
        reads = [0]
        def current():
            reads[0] += 1
            if reads[0] == 3:
                paused[0] = True
            return self.value
        self.source.current = current
        self.bind(lifecycle_status=lambda domain, op: 'paused' if paused[0] else None)
        save = dict(transcript_id='meeting', expected_revision=0, segments=[])
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'save_transcript', save))
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0], 0)

    def test_confirmation_and_receipts_over_socket(self):
        import hashlib
        from assisthub_core.enterprise_meetings.action_repository import encode
        generator = lambda _: dict(decisions=[], disagreements=[], unresolved=[],
                                   actions=[dict(text='Follow up', segment_indices=[0])])
        states = [False]
        self.bind(minutes_generator=generator, lifecycle_status=lambda domain, op: 'paused' if states[0] and op == 'confirm_action' else None)
        segment = dict(text='hello', start_ms=0, end_ms=20)
        self.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=0, segments=[segment]))
        view = self.client.enterprise_meetings('trusted', 'get_minutes', dict(transcript_id='meeting', revision=1))['payload']
        self.assertEqual(view['sections']['actions'][0]['segmentIndexes'], [0])
        proposal = hashlib.sha256(encode(['meeting', 1, view['sections']['actions'][0]]).encode()).hexdigest()
        grants = self.value.authority.grants + tuple(
            Grant('customer-a', 'alice', 'owner', 'meeting_action', proposal, action,
                  self.now + timedelta(days=1), False) for action in ('read', 'write'))
        from deploy.mimi_cli.enterprise_service import FINANCE, MEETINGS
        grants += tuple(Grant(self.binding.customer,'alice','owner','enterprise_finance',op,'execute',
            self.now+timedelta(days=1),False) for op in FINANCE)
        grants += tuple(Grant(self.binding.customer,'alice','owner','enterprise_meetings',op,'execute',self.now+timedelta(days=1),False) for op in MEETINGS)
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', True, grants))
        minute = dict(text='Follow up', sources=[dict(transcript_id='meeting', revision=1, **segment)])
        args = dict(idempotency_key='intent', minute=minute, assignee='alice', deadline='2026-11-30')
        reads = [0]
        def current():
            reads[0] += 1
            if reads[0] == 9:
                states[0] = True
            return self.value
        self.source.current = current
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'confirm_action', args))
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 0)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0], 0)
        states[0] = False
        self.source.current = lambda: self.value
        receipt = self.client.enterprise_meetings('trusted', 'confirm_action', args)['payload']
        self.assertEqual(receipt['status'], 'created')
        self.assertEqual(self.call('meetings', 'confirm_action', args)['payload'], receipt)
        self.assertEqual(self.call('meetings', 'receipt_by_key', dict(idempotency_key='intent'))['payload'], receipt)
        self.assertEqual(self.call('meetings', 'receipt', dict(receipt_id=receipt['receipt_id']))['payload'], receipt)
        self.assertIsNone(self.call('meetings', 'receipt_by_key', dict(idempotency_key='absent'))['payload'])
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)
        self.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=1, segments=[segment]))
        self.error('BAD_REQUEST', lambda: self.call('meetings', 'confirm_action', dict(args, idempotency_key='stale')))
        self.error('BAD_REQUEST', lambda: self.call('meetings', 'confirm_action', dict(args, deadline='2026-12-01')))
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', False, ()))
        self.error('SERVICE_REJECTED', lambda: self.call('meetings', 'receipt', dict(receipt_id=receipt['receipt_id'])))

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
            for kind, obj in [('financial_document', 'doc'), ('transcript', 'meeting')])+ (Grant(
                'customer-a','alice','owner','enterprise_finance','get_revision','execute',self.now+timedelta(days=1),False),Grant('customer-a','alice','owner','enterprise_meetings','load_transcript','execute',self.now+timedelta(days=1),False))))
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
        from deploy.mimi_cli.enterprise_service import FINANCE, MEETINGS
        grants += tuple(Grant(self.binding.customer,'alice','owner','enterprise_finance',op,'execute',
            self.now+timedelta(days=1),False) for op in FINANCE)
        grants += tuple(Grant(self.binding.customer,'alice','owner','enterprise_meetings',op,'execute',self.now+timedelta(days=1),False) for op in MEETINGS)
        self.value = self.projection.TrustedProjection(self.binding, 'owner', AuthoritySnapshot('alice', True, grants))
        self.error('BAD_REQUEST', lambda: self.call('finance', 'get_revision', dict(document_id='doc', revision='r1')))
        self.error('SERVICE_UNAVAILABLE', lambda: self.call('meetings', 'load_transcript', dict(transcript_id='meeting')))
        cell['text'] = 'B'
        self.call('finance', 'revise', dict(document_id='doc', expected=None, revision='r1', cells=[cell]))
        self.assertEqual(self.call('finance', 'get_revision', dict(document_id='doc', revision='r1'))['payload']['cells'][0]['text'], 'B')
