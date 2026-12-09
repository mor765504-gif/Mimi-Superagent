from core.tests.authority_fixture import client_for
"""D17 real mail-only shared wiring; synthetic local HTTP and actual AF_UNIX IPC."""
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from assisthub_core import contracts as c, tasks
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable, OPS, PROTOCOL_VERSION
from assisthub_core.server import CoreServer
from assisthub_core.service_host import HOST_ONLY_OPS, SERVICE_OPS
from adapters.gcal_projection.google import GoogleApi
from adapters.google_sources import gmail, mail_processing, watch
from assisthub_core.usage.normalize import from_generic_usage

EVIDENCE = Path(os.environ.get('ASSISTHUB_MAIL_WIRING_TEST_ROOT', tempfile.gettempdir()))
NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)
ACCOUNT = 'fixture@example.invalid'
GRANT = dict(owner_ref='legacy', scope='shared', account_ref=ACCOUNT, read=True, write=True)
BINDINGS = {'mail-reader': GRANT,
            'no-read': {**GRANT, 'read': False}, 'no-write': {**GRANT, 'write': False},
            'other-account': {**GRANT, 'account_ref': 'other@example.invalid'},
            'other-owner': {**GRANT, 'owner_ref': 'other'},
            'other-scope': {**GRANT, 'scope': 'private'}}


def message(text='Reflection essay is due 15 October 2026.', mid='m'):
    return {'id': mid, 'threadId': 't', 'internalDate': str(int(NOW.timestamp()*1000)),
            'labelIds': ['INBOX'], 'payload': {'mimeType': 'text/plain',
            'headers': [{'name': 'From', 'value': 'Synthetic Lecturer <teacher@example.edu>'},
                        {'name': 'Subject', 'value': 'Reflection essay'}],
            'body': {'data': base64.urlsafe_b64encode(text.encode()).decode().rstrip('=')}}}


def envelope(text='Reflection essay is due 15 October 2026.', *, account=ACCOUNT, mid='m'):
    msg = message(text, mid)
    return gmail.semantic_observation_envelope(msg, {'id': 't', 'messages': [msg]},
                                               NOW.isoformat(), account_ref=account)


class SyntheticGoogle:
    """Real urllib/token handling; synthetic authentication accepted only on loopback."""
    def __init__(self, msg):
        self.msg, self.calls = msg, []
        fixture = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def answer(self, status, data):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def do_POST(self):
                values = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                if self.path != '/token' or values.get('refresh_token') != ['synthetic-refresh']:
                    return self.answer(403, {})
                fixture.calls.append(('POST', '/token'))
                self.answer(200, {'access_token': 'synthetic-access', 'expires_in': 3600})
            def do_GET(self):
                path = urlsplit(self.path).path
                if self.headers.get('Authorization') != 'Bearer synthetic-access':
                    return self.answer(401, {})
                fixture.calls.append(('GET', path))
                if path.endswith('/profile'):
                    return self.answer(200, {'emailAddress': ACCOUNT})
                if '/messages/' in path:
                    return self.answer(200, fixture.msg)
                if '/threads/' in path:
                    return self.answer(200, {'id': 't', 'messages': [fixture.msg]})
                self.answer(404, {})
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:%d' % self.http.server_port
        self.api = GoogleApi({'client_id': 'synthetic-client', 'client_secret': 'synthetic-secret',
                              'refresh_token': 'synthetic-refresh', 'token_uri': self.base+'/token'})
    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=5)


class SyntheticModel:
    model = 'offline-fixture'
    def __init__(self, effect, *, before=None):
        self.effect, self.before, self.calls = effect, before, []
    def json_chat(self, system, user, subsystem):
        self.calls.append((system, user, subsystem))
        if self.before:
            self.before()
        prompt = json.loads(user)
        text = prompt['observation']['text']
        answer = {'event_kind': 'change', 'coverage': {k: True for k in (
            'complete', 'thread_complete', 'attachments_complete', 'scope_resolved')},
            'evidence': [{'effect_index': 0, 'quote': text, 'message_id': prompt['observation']['message_id']}],
            'unresolved': [], 'effects': [self.effect]}
        usage = from_generic_usage({'input_tokens': 1, 'output_tokens': 1},
            attempt_id='d17-'+prompt['observation']['message_id'], subsystem=subsystem,
            provider='fixture', requested_model=self.model, started_at=NOW.isoformat())
        return answer, usage


class MissingRouteRedTest(unittest.TestCase):
    def test_real_host_route_is_registered_even_when_unconfigured(self):
        with tempfile.TemporaryDirectory(dir=EVIDENCE, prefix='red-') as temp:
            root = Path(temp)
            with CoreServer(root/'db', root/'blobs', root/'c.sock', service_scopes={},
                            host_socket_path=root/'h.sock'):
                with self.assertRaises(CoreError) as caught:
                    CoreClient(root/'h.sock').service('state_interpretation', 'basis',
                        {'receipt_id': 'synthetic-missing'}, scope='mail-reader')
                self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')


class MailWiringTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=EVIDENCE, prefix='w-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db, self.blobs = self.root/'db', self.root/'blobs'
        self.public_path, self.host_path = self.root/'c.sock', self.root/'h.sock'
        self.home = self.root/'home'
        self.home.mkdir()
        env_patch = patch.dict(os.environ, {'HOME': str(self.home)})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.server = None
        self.addCleanup(self.close_server)
        self.start_server()
        self.receipt = self.public.ingest(envelope())
        self.assertEqual(self.receipt['status'], 'accepted')
        self.args = {'receipt_id': self.receipt['receipt_id'], 'expected_versions': [],
                     'effects': [{'type': 'record_task', 'args': {'title': 'Mail task'}}]}
    def start_server(self):
        self.server = CoreServer(self.db, self.blobs, self.public_path, service_scopes={},
                                 host_socket_path=self.host_path, mail_bindings=BINDINGS)
        self.server.start()
        self.public, self.host = client_for(self.server), CoreClient(self.host_path)
    def close_server(self):
        if self.server is not None:
            self.server.stop()
            self.server = None
    def service(self, operation, args, selector='mail-reader', client=None):
        return (client or self.host).service('state_interpretation', operation, args, scope=selector)
    def denied(self, operation, args, *, selector='mail-reader', client=None, code='BAD_REQUEST'):
        with self.assertRaises(CoreError) as caught:
            self.service(operation, args, selector, client)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)
    def count(self, table):
        return self.server.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def basis(self):
        return self.service('basis', {'receipt_id': self.receipt['receipt_id']})
    def task(self):
        result = self.public.tool('record_task', {'title': 'Reflection essay', 'due': '2026-10-10'})
        self.assertEqual(result['status'], 'ok')
        return result['data']['task']
    def version(self, task):
        return {'object_kind': 'task', 'object_id': task['task_id'], 'version': task['version']}
    def task_args(self, task):
        return {**self.args, 'expected_versions': [self.version(task)],
                'effects': [{'type': 'reschedule_task', 'args': {'task_id': task['task_id'], 'due': '2026-10-15'}}]}

    def test_readonly_basis_and_applied_state_through_real_socket(self):
        before = self.server.store.conn.total_changes
        basis = self.basis()
        self.assertEqual(self.server.store.conn.total_changes, before)
        self.assertEqual(basis['observation_ref']['content_hash'], self.receipt['content_hash'])
        result = self.service('apply', self.args)
        self.assertTrue(result['applied'])
        self.assertEqual(result['request_key'], basis['request_key'])
        self.assertEqual(result['effects'][0]['receipt']['task']['title'], 'Mail task')
        self.assertEqual((self.count('tasks'), self.count('task_events'), self.count('interpretation_receipts')), (1, 1, 1))

    def test_watcher_authenticated_local_http_normal_ingest_host_basis_apply_store(self):
        prior = self.public.ingest(envelope('Reflection essay is due 10 October 2026.', mid='wm'))
        self.assertEqual(prior['status'], 'accepted')
        original = self.service('apply', {'receipt_id': prior['receipt_id'], 'expected_versions': [],
            'effects': [{'type': 'record_task', 'args': {'title': 'Reflection essay', 'due': '2026-10-10'}}]})
        self.assertTrue(original['applied'])
        task = original['effects'][0]['receipt']['task']
        baseline = tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts'))
        self.assertEqual(baseline, (1, 1, 1))
        # Watcher ingests the newer revision of this same canonical source wm
        # through authenticated HTTP; its host apply must prove real continuity.
        fixture = SyntheticGoogle(message(mid='wm'))
        self.addCleanup(fixture.close)
        effect = {'type': 'reschedule_task', 'args': {'task_id': task['task_id'], 'due': '2026-10-15'}}
        def before_apply():
            self.assertEqual(tasks._row(self.server.store.conn, task['task_id'])['due_at'], '2026-10-10')
            self.assertEqual(self.count('interpretation_receipts'), baseline[2])
        model = SyntheticModel(effect, before=before_apply)
        with patch.object(gmail, 'API', fixture.base+'/gmail/v1/users/me'):
            watcher = watch.Watcher(fixture.api, self.public, watch.State(self.root/'state.json'), model,
                now=lambda: NOW, account=lambda: watch.account_scope(fixture.api),
                semantic_core=self.host, semantic_selector='mail-reader')
            result = watcher.read_university(['wm'])
            self.assertEqual((result['read'], result['items'], result['core_failed']), (1, 1, 0))
            self.assertEqual(tasks._row(self.server.store.conn, task['task_id'])['due_at'], '2026-10-15')
            self.assertEqual(tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts')),
                             (baseline[0], baseline[1]+1, baseline[2]+1))
            self.assertEqual(self.count('usage_ledger'), 1)
            slot = mail_processing.slot_of(ACCOUNT, 't', 'wm')
            saved = watcher.checkpoints.load_stage(watcher._receipt_key(slot))['payload']
            self.assertTrue(saved['receipt']['applied'])
            self.assertEqual(watcher.read_university(['wm'])['read'], 0)
        self.assertEqual(len(model.calls), 1)
        self.assertIn(('POST', '/token'), fixture.calls)
        self.assertTrue(any(path.endswith('/profile') for method, path in fixture.calls if method == 'GET'))
        self.assertTrue(any('/threads/' in path for method, path in fixture.calls if method == 'GET'))
        self.assertEqual(watcher.state.account_ref, ACCOUNT)

    def test_regular_socket_and_missing_read_write_selectors_denied(self):
        for op, args in [('basis', {'receipt_id': self.receipt['receipt_id']}), ('apply', self.args)]:
            self.denied(op, args, client=self.public, code='SERVICE_REJECTED')
            self.denied(op, args, selector='missing', code='SERVICE_UNAVAILABLE')
            self.denied(op, args, selector=None)
        self.denied('basis', {'receipt_id': self.receipt['receipt_id']}, selector='no-read', code='SERVICE_REJECTED')
        self.denied('apply', self.args, selector='no-write', code='SERVICE_REJECTED')
        self.assertEqual(self.count('interpretation_receipts'), 0)

    def test_manual_v4_fresh_mail_actual_watcher_returns_review_without_success(self):
        task = self.task()
        for version, due in ((1, '2026-10-12'), (2, '2026-10-15'), (3, '2026-10-20')):
            task = self.server.store.command('reschedule_task', dict(
                task_id=task['task_id'], due=due, expected_version=version), NOW)['task']
        self.assertEqual(task['version'], 4)
        before = tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts'))
        fixture = SyntheticGoogle(message('Reflection essay current due changes to 17 October 2026.', mid='authority-review'))
        self.addCleanup(fixture.close)
        model = SyntheticModel(dict(type='reschedule_task', args=dict(task_id=task['task_id'], due='2026-10-17')))
        with patch.object(gmail, 'API', fixture.base+'/gmail/v1/users/me'):
            watcher = watch.Watcher(fixture.api, self.public, watch.State(self.root/'authority-state.json'), model,
                now=lambda: NOW, account=lambda: watch.account_scope(fixture.api),
                semantic_core=self.host, semantic_selector='mail-reader')
            result = watcher.read_university(['authority-review'])
        # The caller counts only successful writes as read; review is separate.
        self.assertEqual((result['read'], result['items'], result['review_pending'], result['core_failed']), (0, 0, 1, 0))
        self.assertNotIn('authority-review', watcher.state.read_ids)
        self.assertEqual(watcher._semantic_reviews[0]['reason'], 'unknown_target')
        self.assertIsNone(watcher._semantic_reviews[0]['candidate']['proposal'])
        self.assertEqual(tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts')), before)
        current = tasks._row(self.server.store.conn, task['task_id'])
        self.assertEqual((current['due_at'], current['version']), ('2026-10-20', 4))
        slot = mail_processing.slot_of(ACCOUNT, 't', 'authority-review')
        self.assertIsNone(watcher.checkpoints.load_stage(watcher._receipt_key(slot)))
        actual = self.server.store.conn.execute("SELECT r.receipt_id FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE e.kind='email_semantic' AND e.source_event_id LIKE ?", ('%:semantic:authority-review',)).fetchone()
        self.assertIsNotNone(actual)
        self.assertEqual(self.service('basis', {'receipt_id': actual[0]})['subject_candidates'], [])
        self.assertIn(('POST', '/token'), fixture.calls)

    def test_actual_watcher_can_create_genuine_new_deadline(self):
        fixture = SyntheticGoogle(message(mid='authority-new'))
        self.addCleanup(fixture.close)
        model = SyntheticModel(dict(type='record_task', args=dict(title='Reflection essay', due='2026-10-15')))
        with patch.object(gmail, 'API', fixture.base+'/gmail/v1/users/me'):
            watcher = watch.Watcher(fixture.api, self.public, watch.State(self.root/'new-state.json'), model,
                now=lambda: NOW, account=lambda: watch.account_scope(fixture.api),
                semantic_core=self.host, semantic_selector='mail-reader')
            result = watcher.read_university(['authority-new'])
        self.assertEqual((result['items'], result['review_pending'], result['core_failed']), (1, 0, 0))
        self.assertEqual(tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts')), (1, 1, 1))
        self.assertEqual(self.server.store.conn.execute('SELECT due_at FROM tasks').fetchone()[0], '2026-10-15')

    def test_wrong_account_kind_and_source_receipts_denied(self):
        receipts = [self.public.ingest(envelope(account='other@example.invalid')),
                    self.public.ingest(c.make_envelope('gmail', 'legacy-email', 'email', {'snippet': 'old'}, NOW.isoformat())),
                    self.public.ingest(c.make_envelope('manual', 'manual', 'note', {'text': 'fixture'}, NOW.isoformat()))]
        for receipt in receipts:
            for operation in ('basis', 'apply'):
                args = {'receipt_id': receipt['receipt_id']} if operation == 'basis' else {**self.args, 'receipt_id': receipt['receipt_id']}
                self.denied(operation, args, code='SERVICE_REJECTED')
        for operation in ('basis', 'apply'):
            args = {'receipt_id': self.receipt['receipt_id']} if operation == 'basis' else self.args
            self.denied(operation, args, selector='other-account', code='SERVICE_REJECTED')
        self.assertEqual(self.count('tasks'), 0)

    def test_caller_authority_key_ref_hash_clock_and_unknown_operations_denied(self):
        fields = {'owner_ref': 'forged', 'scope': 'private', 'request_key': 'forged',
                  'observation_refs': [], 'proposal_hash': 'a'*64, 'clock': NOW.isoformat(), 'now': NOW.isoformat()}
        for operation in ('basis', 'apply'):
            args = {'receipt_id': self.receipt['receipt_id']} if operation == 'basis' else self.args
            for field, value in fields.items():
                with self.subTest(operation=operation, field=field):
                    self.denied(operation, {**args, field: value})
            request = {'scope': 'mail-reader', 'operation': operation, 'args': args}
            for field, value in fields.items():
                if field == 'scope':
                    continue
                with self.assertRaises(CoreError) as caught:
                    self.host.call('state_interpretation', {**request, field: value})
                self.assertEqual(caught.exception.code, 'BAD_REQUEST')
        for op in ('submit', 'execute', 'apply_interpretation'):
            self.denied(op, self.args)
        for field, value in fields.items():
            bad = {**self.args, 'effects': [{'type': 'record_task', 'args': {'title': 'Forged', field: value}}]}
            self.denied('apply', bad)
        self.assertEqual(self.count('tasks'), 0)

    def test_server_binding_has_no_nonlegacy_source_authority(self):
        for selector in ('other-owner', 'other-scope'):
            self.denied('basis', {'receipt_id': self.receipt['receipt_id']}, selector=selector, code='SERVICE_REJECTED')
            self.assertEqual(self.service('apply', self.args, selector)['reason'], 'authority_unavailable')
        self.assertEqual(self.count('tasks'), 0)

    def test_actual_source_freshness_and_missing_observation(self):
        newer = self.public.ingest(envelope('Reflection essay is due 16 October 2026.'))
        self.assertEqual(newer['status'], 'conflict')
        self.denied('basis', {'receipt_id': self.receipt['receipt_id']}, code='SERVICE_REJECTED')
        self.assertEqual(self.service('apply', self.args)['reason'], 'stale_observation')
        self.denied('basis', {'receipt_id': 'missing'}, code='SERVICE_REJECTED')
        self.denied('apply', {**self.args, 'receipt_id': 'missing'}, code='SERVICE_REJECTED')
        self.assertEqual(self.count('tasks'), 0)

    def test_strict_cas_missing_vector_and_changed_target_reject_without_effects(self):
        task = self.task()
        args = self.task_args(task)
        self.assertEqual(self.service('apply', {**args, 'expected_versions': []})['reason'], 'missing_expected_version')
        for version in (True, '1', 1.0, 0):
            self.denied('apply', {**args, 'expected_versions': [{**self.version(task), 'version': version}]})
        self.public.tool('reschedule_task', {'task_id': task['task_id'], 'due': '2026-10-11'})
        self.assertEqual(self.service('apply', args)['reason'], 'version_conflict')
        self.assertEqual(self.count('interpretation_receipts'), 0)
        self.assertEqual(tasks._row(self.server.store.conn, task['task_id'])['due_at'], '2026-10-11')

    def test_original_replay_after_target_and_source_mutation_and_restart_changed_intent_conflict(self):
        prior = self.public.ingest(envelope('Reflection essay is due 10 October 2026.'))
        self.assertEqual(prior['status'], 'conflict')
        prior_basis = self.service('basis', {'receipt_id': prior['receipt_id']})
        created = self.service('apply', {'receipt_id': prior['receipt_id'], 'expected_versions': [],
            'effects': [{'type': 'record_task', 'args': {'title': 'Reflection essay', 'due': '2026-10-10'}}]})
        self.assertTrue(created['applied'])
        task = created['effects'][0]['receipt']['task']
        baseline = tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts'))
        self.assertEqual(baseline, (1, 1, 1))
        self.receipt = self.public.ingest(envelope('Reflection essay current deadline is due 15 October 2026.'))
        self.assertEqual(self.receipt['status'], 'conflict')
        current_ref = self.basis()['observation_ref']
        self.assertEqual(current_ref['idempotency_key'], prior_basis['observation_ref']['idempotency_key'])
        self.assertEqual(current_ref['version'], prior_basis['observation_ref']['version']+1)
        self.args = {**self.args, 'receipt_id': self.receipt['receipt_id']}
        args = self.task_args(task)
        original = self.service('apply', args)
        self.assertTrue(original['applied'])
        self.assertEqual(tuple(self.count(t) for t in ('tasks', 'task_events', 'interpretation_receipts')),
                         (baseline[0], baseline[1]+1, baseline[2]+1))
        self.public.tool('reschedule_task', {'task_id': task['task_id'], 'due': '2026-10-16'})
        self.public.ingest(envelope('Reflection essay is due 17 October 2026.'))
        before = self.count('task_events')
        self.close_server()
        self.start_server()
        self.assertEqual(self.service('apply', args), original)
        changed = copy.deepcopy(args)
        changed['effects'][0]['args']['due'] = '2026-10-18'
        self.assertEqual(self.service('apply', changed), {'applied': False, 'reason': 'idempotency_conflict'})
        self.assertEqual((self.count('tasks'), self.count('interpretation_receipts'), self.count('task_events')),
                         (baseline[0], baseline[2]+1, before))
        self.assertEqual(tasks._row(self.server.store.conn, task['task_id'])['due_at'], '2026-10-16')

    def test_later_child_refusal_rolls_back_rows_events_and_parent_receipt(self):
        # Keep the late-child rollback test behind genuine existing mail proof.
        prior=self.public.ingest(envelope(mid='late-origin'))
        created=self.service('apply',dict(receipt_id=prior['receipt_id'],expected_versions=[],
            effects=[dict(type='record_task',args=dict(title='Reflection essay'))]))
        self.assertTrue(created['applied'])
        task=created['effects'][0]['receipt']['task']
        self.public.tool('complete_task', {'task_id': task['task_id']})
        task = tasks._row(self.server.store.conn, task['task_id'])
        args = {**self.args, 'expected_versions': [self.version(task)], 'effects': [
            {'type': 'record_task', 'args': {'title': 'Rolled back task'}},
            {'type': 'record_waiting', 'args': {'subject': 'Rolled back waiting'}},
            {'type': 'complete_task', 'args': {'task_id': task['task_id']}}]}
        tables = ('tasks', 'task_events', 'waiting', 'waiting_events', 'interpretation_receipts')
        before = tuple(self.count(t) for t in tables)
        result = self.service('apply', args)
        self.assertEqual((result['applied'], result['reason'], result['effect_index']), (False, 'already_done', 2))
        self.assertEqual(tuple(self.count(t) for t in tables), before)
        self.assertFalse(self.server.store.conn.in_transaction)

    def test_bound_delivery_lost_apply_reply_restarts_and_replays_without_new_effects(self):
        prior=self.public.ingest(envelope(mid='delivery-origin'))
        created=self.service('apply',dict(receipt_id=prior['receipt_id'],expected_versions=[],
            effects=[dict(type='record_task',args=dict(title='Reflection essay'))]))
        self.assertTrue(created['applied'])
        task=created['effects'][0]['receipt']['task']
        class DeliveryModel(SyntheticModel):
            def json_chat(self,*args):
                answer,usage=super().json_chat(*args)
                answer['event_kind']='delivery'
                return answer,usage
        model=DeliveryModel(dict(type='complete_task',args=dict(task_id=task['task_id'])))
        test=self
        class LoseFirstReply:
            dropped=False
            def service(self,domain,op,args,**kw):
                result=test.host.service(domain,op,args,**kw)
                if op=='apply' and not self.dropped:
                    self.dropped=True
                    raise CoreUnavailable('synthetic response loss after actual socket commit')
                return result
        host=LoseFirstReply()
        fixture=SyntheticGoogle(message('Reflection essay was delivered.',mid='delivery'))
        self.addCleanup(fixture.close)
        watcher=watch.Watcher(fixture.api,self.public,watch.State(self.root/'delivery-state.json'),model,
            now=lambda:NOW,account=lambda:watch.account_scope(fixture.api),semantic_core=host,semantic_selector='mail-reader')
        tables=('tasks','task_events','waiting','waiting_events','cases','case_events','case_relations','interpretation_receipts')
        def snapshot():
            return {t:[tuple(r) for r in self.server.store.conn.execute('SELECT * FROM '+t+' ORDER BY rowid')] for t in tables}
        with patch.object(gmail,'API',fixture.base+'/gmail/v1/users/me'):
            first=watcher.read_university(['delivery'])
            self.assertTrue(host.dropped)
            self.assertEqual(first['core_failed'],1)
            self.assertEqual(tasks._row(self.server.store.conn,task['task_id'])['status'],'done')
            before=snapshot()
            self.close_server();self.start_server()
            second=watcher.read_university(['delivery'])
        self.assertEqual(second['items'],1,second)
        self.assertEqual(len(model.calls),1)
        self.assertEqual(snapshot(),before)
        self.assertTrue(watcher.checkpoints.load_stage(watcher._receipt_key(mail_processing.slot_of(ACCOUNT,'t','delivery'))))

    def test_finite_protocol_and_no_public_interpretation_tools(self):
        self.assertEqual(PROTOCOL_VERSION, '1')
        for registry in (OPS, SERVICE_OPS, HOST_ONLY_OPS):
            self.assertIn('state_interpretation', registry)
            self.assertNotIn('student_deadline', registry)
        for name in ('apply_interpretation', 'apply_mail_interpretation', 'state_interpretation'):
            self.assertNotIn(name, c.NAMED_TOOLS)
            with self.assertRaises(CoreError) as caught:
                self.public.tool(name, self.args)
            self.assertEqual(caught.exception.code, 'BAD_REQUEST')


if __name__ == '__main__':
    unittest.main()
