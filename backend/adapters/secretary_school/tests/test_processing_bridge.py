"""contract_only: real School code, synthetic inputs and frozen Core replies.

CoreClient.material_authority is a fixture here, NOT the actual processing
issuer. C0 must compose the exact committed Core producer before real acceptance.
No manual selection/consent loader or provider is supplied by this bridge.
"""
import asyncio
from contextlib import closing
from copy import deepcopy
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from adapters.multimodal.production import ProcessingBrokerAuthority
from adapters.secretary_school.broker import BrokerServer
from adapters.secretary_school.runtime import SchoolBroker, refused
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
from assisthub_core.store import Store, open_reader


class ProcessingBridgeContractOnlyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='processing-bridge-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(self.store.close)
        key = b'p'*32  # Synthetic only; no installed credentials.
        self.signer = TurnSigner(key, owner='owner', chat='chat')
        self.verifier = TurnVerifier(key, owner='owner', chat='chat')
        self.host = self.root/'host.sock'
        self.broker = SchoolBroker(self.store, self.verifier, provider_env={},
            spool_dir=self.root/'usage', material_host_socket=self.host)
        self.binding = dict(contract='MM-PROCESS/1',
            principal=dict(owner='owner', chat='chat', profile='secretary-school',
                host='native-host', task='native-task'),
            material_ref=dict(source_ref=dict(surface='school-lark', event_id='approve-1'),
                revision='approve-1', sha256=hashlib.sha256(b'synthetic audio').hexdigest(),
                mime='audio/wav', original_name='test.wav', blob_ref='blob:synthetic',
                fetched_at='2026-10-19T00:00:00Z', locators=[], kind='original'),
            operation='transcribe_audio', arguments_sha256='a'*64,
            attempt_id='native-attempt', store_epoch='actual-operation-epoch-fixture')
        self.payload = dict(binding=deepcopy(self.binding), allowed_actions=['dispatch','release'],
            consent=dict(kind='explicit_processing_approval', event_id='approve-1', action='transcribe_audio'))
        event = dict(sender='owner', chat='chat', profile='secretary-school',
            event_id='approve-1', text='Explicit synthetic processing approval')
        self.envelope = dict(payload=self.payload,
            credential=self.signer.issue(event, 'processing_issue', self.payload))
        self.begin = dict(envelope=self.envelope, binding=self.binding)
        self.grant = dict(ticket='opaque-fixture-ticket', binding=deepcopy(self.binding),
            allowed_actions=['dispatch','release'])

    def call(self, name, args, credential=None):
        return asyncio.run(self.broker.call(name, args, {} if credential is None else credential))

    def query(self, action='dispatch'):
        return dict(ticket=self.grant['ticket'], binding=deepcopy(self.binding), action=action)

    def test_exact_begin_inner_envelope_forwarded_without_outer_verification_or_mutation(self):
        original = deepcopy(self.begin)
        with patch('assisthub_core.core_protocol.CoreClient.material_authority', return_value=self.grant) as core, \
                patch.object(self.verifier, 'verify', side_effect=AssertionError('outer verifier used')) as verify:
            self.assertEqual(self.call('processing_begin', self.begin), dict(status='ok', data=self.grant))
        core.assert_called_once_with('processing_begin', original)
        verify.assert_not_called()
        self.assertEqual(self.begin, original)

    def test_exact_check_release_each_use_current_core_decision(self):
        with patch('assisthub_core.core_protocol.CoreClient.material_authority',
                side_effect=[{'allowed':True}, {'allowed':False}, {'allowed':True}]) as core:
            self.assertEqual(self.call('processing_check', self.query()), dict(status='ok', data={'allowed':True}))
            self.assertEqual(self.call('processing_check', self.query())['status'], 'needs_authorization')
            self.assertEqual(self.call('processing_release', self.query('release')),
                dict(status='ok', data={'allowed':True}))
        self.assertEqual([c.args for c in core.call_args_list], [
            ('processing_check', self.query()), ('processing_check', self.query()),
            ('processing_release', self.query('release'))])

    def test_outer_credentials_and_malformed_requests_refused_without_core(self):
        with patch('assisthub_core.core_protocol.CoreClient.material_authority') as core:
            for credential in (self.envelope['credential'], [], '', False):
                self.assertEqual(self.call('processing_begin', self.begin, credential), refused())
            self.assertEqual(asyncio.run(self.broker.call('processing_begin', self.begin, None)), refused())
            for name in ('processing_begin','processing_check','processing_release'):
                self.assertEqual(self.call(name, {}), refused())
            bad = deepcopy(self.begin); bad['envelope']['credential'] = {}
            self.assertEqual(self.call('processing_begin', bad), refused())
            for action in ('read','*','dispatch'):
                self.assertEqual(self.call('processing_release', self.query(action)), refused())
        core.assert_not_called()

    def test_wrong_signed_binding_is_forwarded_unchanged_to_core_and_never_repaired(self):
        for dimension in ('principal','material_ref','operation','arguments_sha256','attempt_id','store_epoch'):
            changed = deepcopy(self.begin)
            if dimension in ('principal','material_ref'):
                key = 'owner' if dimension == 'principal' else 'revision'
                changed['binding'][dimension][key] = 'foreign'
            else:
                changed['binding'][dimension] = 'foreign'
            with self.subTest(dimension=dimension), patch(
                    'assisthub_core.core_protocol.CoreClient.material_authority',
                    side_effect=CoreError('SERVICE_REJECTED', 'synthetic issuer refusal')) as core:
                self.assertEqual(self.call('processing_begin', changed)['status'], 'needs_authorization')
                core.assert_called_once_with('processing_begin', changed)
                self.assertEqual(changed['envelope'], self.envelope)

    def test_errors_unknown_transport_outcome_no_retry_or_diagnostic_leak(self):
        errors = [(CoreError(code, 'private fixture detail'), status) for code, status in (
            ('SERVICE_REJECTED','needs_authorization'), ('BAD_REQUEST','needs_authorization'),
            ('UNKNOWN_OP','unavailable'), ('SERVICE_UNAVAILABLE','unavailable'), ('INTERNAL','unavailable'))]
        errors += [(CoreUnavailable('private fixture detail'),'unavailable'),
            (TimeoutError('private fixture detail'),'unavailable'), (ValueError('private fixture detail'),'unavailable')]
        for error, expected in errors:
            with self.subTest(error=str(error)), patch(
                    'assisthub_core.core_protocol.CoreClient.material_authority', side_effect=error) as core:
                result = self.call('processing_begin', self.begin)
                self.assertEqual(result['status'], expected)
                self.assertIsNone(result['data'])
                self.assertNotIn('private', str(result))
                core.assert_called_once()

    def test_unconfigured_has_no_ambient_fallback(self):
        self.broker.material_host_socket = None
        with patch('assisthub_core.core_protocol.CoreClient.material_authority') as core:
            self.assertEqual(self.call('processing_begin', self.begin)['status'], 'unavailable')
        core.assert_not_called()

    def test_malformed_or_widened_grants_and_truthy_decisions_never_become_success(self):
        foreign = deepcopy(self.grant); foreign['binding']['principal']['owner'] = 'foreign'
        invalid = [None, {}, {'status':'ok','data':self.grant}, foreign,
            dict(self.grant, ticket=''), dict(self.grant, extra=True),
            dict(self.grant, allowed_actions=['dispatch','resume','release']),
            dict(self.grant, allowed_actions=['read']), dict(self.grant, allowed_actions=['dispatch','dispatch'])]
        for grant in invalid:
            with self.subTest(grant=grant), patch(
                    'assisthub_core.core_protocol.CoreClient.material_authority', return_value=grant):
                result = self.call('processing_begin', self.begin)
                self.assertEqual(result['status'], 'unavailable')
                self.assertIsNone(result['data'])
        for decision in (None, {}, {'allowed':1}, {'allowed':'true'}, {'allowed':True,'extra':1}):
            with patch('assisthub_core.core_protocol.CoreClient.material_authority', return_value=decision):
                self.assertEqual(self.call('processing_check', self.query())['status'], 'unavailable')

    def test_unknown_names_and_native_imports_still_refused_without_forwarding(self):
        with patch('assisthub_core.core_protocol.CoreClient.material_authority') as core:
            for name in ('processing_issue','processing_revoke','processing_begin_extra',
                    'import_student_manual','import_student_document'):
                self.assertEqual(self.call(name, self.begin), refused())
        core.assert_not_called()

    def test_native_mm_client_real_school_socket_contract_only_success(self):
        server = BrokerServer(self.root/'broker.sock', self.broker, school_uid=os.geteuid())
        server.start(); self.addCleanup(server.stop)
        authority = ProcessingBrokerAuthority(str(self.root/'broker.sock'))
        with patch('assisthub_core.core_protocol.CoreClient.material_authority',
                side_effect=[self.grant, {'allowed':True}, {'allowed':True}]) as core:
            self.assertEqual(authority.begin(self.envelope, binding=self.binding), self.grant)
            self.assertEqual(authority.check(**self.query()), {'allowed':True})
            self.assertEqual(authority.release(**self.query('release')), {'allowed':True})
        self.assertEqual([c.args[0] for c in core.call_args_list],
            ['processing_begin','processing_check','processing_release'])

    def test_derived_registration_denial_survives_actual_broker_socket(self):
        from adapters.secretary_school.broker import BrokerClient
        class Denied:
            def attest(self, token, payload):
                raise PermissionError('revoked')
        self.broker.extraction_capability = Denied()
        server = BrokerServer(self.root/'derived.sock', self.broker, school_uid=os.geteuid())
        server.start(); self.addCleanup(server.stop)
        args = dict(capability='opaque', original_query={}, processing_query={}, relation={})
        result = BrokerClient(self.root/'derived.sock').call_sync('material_derived_register', args, {})
        self.assertEqual(result['status'], 'needs_authorization')

    def test_real_school_socket_peer_uid_refusal_precedes_core(self):
        from adapters.secretary_school.broker import BrokerClient
        server = BrokerServer(self.root/'denied.sock', self.broker, school_uid=os.geteuid()+10000)
        server.start(); self.addCleanup(server.stop)
        closed = threading.Event()
        shutdown_request = server.server.shutdown_request

        def close_peer(request):
            shutdown_request(request)
            closed.set()

        with closing(open_reader(self.store.db_path)) as reader:
            before = tuple(reader.iterdump())
        with patch.object(server.server, 'shutdown_request', side_effect=close_peer), \
                patch.object(self.broker, 'call', wraps=self.broker.call) as broker_call, patch(
                    'assisthub_core.core_protocol.CoreClient.material_authority', autospec=True,
                    side_effect=CoreClient.material_authority) as core:
            # No request is sent: the real UID check refuses and closes the
            # accepted peer before request parsing or any typed response.
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                peer.settimeout(2)
                peer.connect(str(self.root/'denied.sock'))
                with peer.makefile('rb') as incoming:
                    self.assertEqual(json.loads(incoming.readline()), refused())
                    self.assertEqual(incoming.read(1), b'')
            self.assertTrue(closed.wait(2), 'server did not close denied peer')
            closed.clear()
            with self.assertRaises((ValueError, BrokenPipeError, ConnectionResetError)) as error:
                BrokerClient(self.root/'denied.sock', timeout=2).call_sync(
                    'processing_begin', self.begin, {})
            self.assertTrue(closed.wait(2), 'server did not close processing client peer')
            if isinstance(error.exception, ValueError):
                self.assertEqual(str(error.exception), 'invalid_processing_response')
            else:
                self.assertIn(error.exception.errno, (errno.EPIPE, errno.ECONNRESET))
            broker_call.assert_not_called()
            core.assert_not_called()
        with closing(open_reader(self.store.db_path)) as reader:
            self.assertEqual(tuple(reader.iterdump()), before)
            for table in ('source_events', 'receipts', 'tasks', 'events', 'cases',
                          'waiting', 'action_requests'):
                self.assertEqual(reader.execute('SELECT count(*) FROM '+table).fetchone()[0], 0, table)
        self.assertFalse((self.root/'usage').exists())


if __name__ == '__main__':
    unittest.main()
