"""Actual Core issuer/private AF_UNIX route, SYNTHETIC signed native events.

The real TurnSigner/TurnVerifier and held source lifecycle are exercised. Inputs
do not establish actual user approval, installed School forwarding, MM store
epoch provenance, provider I/O, deployment or end-user acceptance.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core import core_protocol as p
from assisthub_core.material_authority import MaterialAuthority
from assisthub_core.server import CoreServer
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from core.tests.test_material_authority import event, material, KEY


class ProcessingInputs:
    def inputs(self):
        self.now = [1800000000.0]
        self.signer = TurnSigner(KEY, owner='owner', chat='chat', clock=lambda: self.now[0])

    def signed(self, payload, purpose='processing_issue', who=None):
        return dict(payload=payload, credential=self.signer.issue(
            who or event('processing-approval', 'Approve processing this original with this exact operation'),
            purpose, payload))

    def binding(self, native, operation='transcribe_audio'):
        return dict(contract='MM-PROCESS/1', principal=dict(
            **{k: native[k] for k in ('owner', 'chat', 'profile', 'task')}, host='synthetic-native-host'),
            material_ref=material(), operation=operation,
            arguments_sha256=hashlib.sha256(b'synthetic-canonical-arguments').hexdigest(),
            attempt_id='synthetic-issued-attempt', store_epoch='synthetic-current-mm-epoch')

    def begin_args(self, binding=None, actions=None, who=None, purpose='processing_issue'):
        binding = self.bound if binding is None else binding
        who = who or event('processing-approval', 'Approve processing this original with this exact operation')
        payload = dict(binding=deepcopy(binding),
            allowed_actions=['dispatch', 'resume', 'release'] if actions is None else actions,
            consent=dict(kind='explicit_processing_approval', event_id=who['event_id'], action=binding['operation']))
        return dict(envelope=self.signed(payload, purpose, who), binding=deepcopy(binding))

    def decision(self, grant, binding=None, action='release'):
        return dict(ticket=grant['ticket'], binding=deepcopy(self.bound if binding is None else binding), action=action)


class ProcessingAuthorityWireTests(ProcessingInputs, unittest.TestCase):
    def setUp(self):
        self.inputs()
        # Short POSIX temp base; resolve macOS's /tmp alias before strict path checks.
        self.tmp = tempfile.TemporaryDirectory(prefix='proc-', dir=Path('/tmp').resolve())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.server = None
        self.start()
        self.addCleanup(self.stop)
        self.source = p.CoreSession(self.root/'h.sock').connect()
        self.addCleanup(self.source.close)
        self.challenge = self.source.material_authority('challenge', {})
        payload = dict(challenge=self.challenge, materials=[material()], actions=['read'])
        self.native = self.source.material_authority('issue', self.signed(payload, 'material_issue', event()))
        self.bound = self.binding(self.native)

    def start(self, verifier=True):
        self.server = CoreServer(self.root/'core.db', self.root/'blobs', self.root/'w.sock',
            host_socket_path=self.root/'h.sock', material_turn_verifier=(
                TurnVerifier(KEY, owner='owner', chat='chat', clock=lambda: self.now[0]) if verifier else None))
        self.server.start()
        self.host = p.CoreClient(self.root/'h.sock')

    def stop(self):
        if self.server is not None:
            self.server.stop()
            self.server = None

    def issue(self, **kwargs):
        return self.host.material_authority('processing_begin', self.begin_args(**kwargs))

    def allowed(self, grant, operation='processing_check', **kwargs):
        result = self.host.material_authority(operation, self.decision(grant, **kwargs))
        self.assertEqual(set(result), {'allowed'})
        self.assertIs(type(result['allowed']), bool)
        return result['allowed']

    def denied(self, operation, args, client=None):
        with self.assertRaises(p.CoreError) as caught:
            (client or self.host).material_authority(operation, args)
        self.assertIn(caught.exception.code, ('SERVICE_REJECTED', 'BAD_REQUEST', 'SERVICE_UNAVAILABLE'))

    def test_private_begin_exact_grant_and_repeatable_current_release(self):
        packet = self.begin_args()
        grant = self.host.material_authority('processing_begin', packet)
        self.assertEqual(set(grant), {'ticket', 'binding', 'allowed_actions'})
        self.assertEqual(grant['binding'], self.bound)
        self.assertEqual(grant['allowed_actions'], ['dispatch', 'resume', 'release'])
        self.assertTrue(grant['ticket'])
        for _ in range(2):
            for action in ('dispatch', 'resume', 'release'):
                self.assertIs(self.allowed(grant, action=action), True)
            self.assertIs(self.allowed(grant, operation='processing_release'), True)
        self.denied('processing_begin', packet)  # Native nonce is consumed once.

    def test_read_manual_credentials_and_tickets_never_promote(self):
        for purpose in ('material_issue', 'material_read', 'manual_issue'):
            self.denied('processing_begin', self.begin_args(purpose=purpose))
        self.assertIs(self.allowed({'ticket': self.native['selector']}), False)
        ref = material()
        payload = dict(binding=self.native, material=ref, action='read', tool='inspect_media',
                       arguments={'material_ref': ref})
        read = self.host.material_authority('begin', self.signed(payload, 'material_read', event()))
        self.assertIs(self.allowed(read), False)
        # Native source event itself and upload/read scope are not processing approval.
        self.denied('processing_begin', self.begin_args(who=event()))
        for actions in (['read'], ['select_manual'], ['*'], ['dispatch', 'dispatch'], [], [True], [1], [{}]):
            self.denied('processing_begin', self.begin_args(actions=actions))

    def test_wrong_signature_payload_purpose_and_actor_deny(self):
        packet = self.begin_args()
        for change in ('mac', 'event', 'payload', 'binding'):
            broken = deepcopy(packet)
            if change == 'mac':
                broken['envelope']['credential']['mac'] = '0'*64
            elif change == 'event':
                broken['envelope']['credential']['claims']['event']['text'] = 'forged approval'
            elif change == 'payload':
                broken['envelope']['payload']['allowed_actions'] = ['release']
            else:
                broken['binding']['attempt_id'] = 'other'
            self.denied('processing_begin', broken)
        self.denied('processing_begin', dict(packet, envelope=dict(payload=packet['envelope']['payload'], credential={})))
        for text in ('', '  ', '/stop', '/read'):
            self.denied('processing_begin', self.begin_args(who=event('approval', text)))
        foreign = TurnSigner(KEY, owner='foreign', chat='chat', clock=lambda: self.now[0])
        broken = self.begin_args()
        broken['envelope']['credential'] = foreign.issue(dict(event(), sender='foreign'),
            'processing_issue', broken['envelope']['payload'])
        self.denied('processing_begin', broken)
        self.assertEqual(self.server.services.material_authority.processing.tickets, {})

    def test_explicit_matching_consent_required_even_with_valid_native_signature(self):
        for key, value in (('kind', 'read_approval'), ('event_id', 'different'), ('action', 'inspect_visual')):
            packet = self.begin_args()
            packet['envelope']['payload']['consent'][key] = value
            packet['envelope'] = self.signed(packet['envelope']['payload'])
            self.denied('processing_begin', packet)

    def test_issuance_requires_current_source_actor_task_and_original(self):
        variants = []
        for key in ('owner', 'chat', 'profile', 'task'):
            bound = deepcopy(self.bound); bound['principal'][key] = 'other'; variants.append(bound)
        bound = deepcopy(self.bound); bound['material_ref']['revision'] = 'other'; variants.append(bound)
        for bound in variants:
            self.denied('processing_begin', self.begin_args(binding=bound))
        self.host.material_authority('revoke', self.signed({'binding': self.native},
            'material_revoke', event('stop', '/stop')))
        self.denied('processing_begin', self.begin_args())

    def test_every_binding_dimension_and_action_rechecked_for_publication(self):
        grant = self.issue()
        variants = []
        for key in ('owner', 'chat', 'profile', 'host', 'task'):
            bound = deepcopy(self.bound); bound['principal'][key] = 'other'; variants.append(bound)
        for key, value in (('contract', 'MM-READ/1'), ('operation', 'inspect_visual'),
                           ('arguments_sha256', 'a'*64), ('attempt_id', 'other'), ('store_epoch', 'new-epoch')):
            bound = deepcopy(self.bound); bound[key] = value; variants.append(bound)
        for key, value in (('source_ref', {'surface':'school-lark','event_id':'other'}),
                           ('revision', 'other'), ('sha256', 'b'*64), ('mime', 'audio/flac'),
                           ('original_name', 'other'), ('blob_ref', 'other'),
                           ('fetched_at', '2026-10-10T00:00:00Z'), ('locators', [{'page': 1}]), ('kind', 'derived')):
            bound = deepcopy(self.bound); bound['material_ref'][key] = value; variants.append(bound)
        for bound in variants:
            for operation in ('processing_check', 'processing_release'):
                with self.subTest(binding=bound, operation=operation):
                    try:
                        self.assertIs(self.allowed(grant, operation=operation, binding=bound), False)
                    except p.CoreError as exc:
                        self.assertIn(exc.code, ('SERVICE_REJECTED', 'BAD_REQUEST'))
            self.assertIs(self.allowed(grant), True)
        for action in ('read', '*', '', True, 1, [], {}):
            self.assertIs(self.allowed(grant, action=action), False)
        self.assertIs(self.allowed(grant, operation='processing_release', action='dispatch'), False)

    def test_explicit_operation_scope_and_subset_actions(self):
        for operation in ('transcribe_audio', 'inspect_visual', 'parse_document'):
            bound = dict(self.bound, operation=operation)
            grant = self.issue(binding=bound, actions=['resume', 'release'])
            self.assertIs(self.allowed(grant, binding=bound, action='dispatch'), False)
            self.assertIs(self.allowed(grant, binding=bound, action='resume'), True)
            self.assertIs(self.allowed(grant, binding=bound, operation='processing_release'), True)
        for operation in ('asr', 'ocr', 'transcribe_audio.extra', '*'):
            self.denied('processing_begin', self.begin_args(binding=dict(self.bound, operation=operation)))

    def test_native_processing_stop_and_parent_stop_are_current(self):
        grant = self.issue()
        payload = dict(ticket=grant['ticket'], binding=self.bound)
        self.denied('processing_revoke', self.signed(payload, 'processing_revoke'))
        self.assertIs(self.allowed(grant), True)
        self.assertEqual(self.host.material_authority('processing_revoke', self.signed(
            payload, 'processing_revoke', event('stop', '/stop'))), {'revoked': True})
        self.assertIs(self.allowed(grant), False)
        self.assertIs(self.allowed(grant, operation='processing_release'), False)
        self.denied('processing_revoke', self.signed(payload, 'processing_revoke', event('stop', '/stop')))
        grant = self.issue()
        self.host.material_authority('revoke', self.signed({'binding': self.native},
            'material_revoke', event('stop', '/stop')))
        self.assertIs(self.allowed(grant), False)
        self.assertIs(self.allowed(grant, operation='processing_release'), False)

    def test_disconnect_expiry_and_clock_rollback_cannot_revive(self):
        grant = self.issue()
        self.now[0] += 300
        self.assertIs(self.allowed(grant), False)
        self.now[0] -= 300
        self.assertIs(self.allowed(grant), False)
        grant = self.issue()
        self.now[0] -= 1
        self.assertIs(self.allowed(grant), False)
        self.now[0] += 1
        grant = self.issue()
        self.source.close()
        self.assertIs(self.allowed(grant), False)
        self.assertIs(self.allowed(grant, operation='processing_release'), False)
        self.denied('processing_begin', self.begin_args())

    def test_restart_same_database_denies_old_ticket_and_old_or_fresh_signature(self):
        packet = self.begin_args()
        grant = self.host.material_authority('processing_begin', packet)
        self.source.close(); self.stop(); self.start()
        self.assertIs(self.allowed(grant), False)
        self.assertIs(self.allowed(grant, operation='processing_release'), False)
        self.denied('processing_begin', packet)
        self.denied('processing_begin', self.begin_args())
        self.denied('processing_restore', self.decision(grant))

    def test_public_socket_and_missing_verifier_deny_all_routes(self):
        packet = self.begin_args()
        grant = self.host.material_authority('processing_begin', packet)
        stop = self.signed(dict(ticket=grant['ticket'], binding=self.bound),
                           'processing_revoke', event('stop', '/stop'))
        requests = [('processing_begin', packet), ('processing_check', self.decision(grant)),
                    ('processing_release', self.decision(grant)), ('processing_revoke', stop)]
        public = p.CoreClient(self.root/'w.sock')
        for operation, args in requests:
            self.denied(operation, args, public)
        self.source.close(); self.stop(); self.start(verifier=False)
        for operation, args in requests:
            self.denied(operation, args)

    def test_malformed_fields_never_internal_or_grant(self):
        for value in (None, [], {}, True, 'text'):
            self.denied('processing_begin', dict(envelope=value, binding=self.bound))
            self.denied('processing_begin', dict(envelope=self.begin_args()['envelope'], binding=value))
        for key in ('attempt_id', 'store_epoch', 'arguments_sha256'):
            for value in (None, True, 1, [], {}, ' '):
                self.denied('processing_begin', self.begin_args(binding=dict(self.bound, **{key: value})))
        for key in ('principal', 'material_ref'):
            self.denied('processing_begin', self.begin_args(binding=dict(self.bound, **{key: {}})))
        grant = self.issue()
        for value in (None, True, 1, [], {}, ' ', ' x '):
            self.denied('processing_check', dict(self.decision(grant), ticket=value))


class ProcessingAuthorityDirectTests(ProcessingInputs, unittest.TestCase):
    def setUp(self):
        self.inputs()
        self.authority = MaterialAuthority(TurnVerifier(KEY, owner='owner', chat='chat', clock=lambda: self.now[0]))
        self.addCleanup(self.authority.close)
        self.source, self.peer = socket.socketpair()
        self.addCleanup(self.source.close); self.addCleanup(self.peer.close)
        challenge = self.authority.call('challenge', {}, self.source)
        payload = dict(challenge=challenge, materials=[material()], actions=['read'])
        self.native = self.authority.call('issue', self.signed(payload, 'material_issue', event()), self.source)
        self.bound = self.binding(self.native)

    def call(self, operation, args):
        return self.authority.call(operation, args, self.source)

    def test_monotonic_deadline_and_close_fail_closed(self):
        with patch('assisthub_core.processing_authority.monotonic', return_value=1000):
            grant = self.call('processing_begin', self.begin_args())
        with patch('assisthub_core.processing_authority.monotonic', return_value=1300):
            self.assertEqual(self.call('processing_release', self.decision(grant)), {'allowed': False})
        with patch('assisthub_core.processing_authority.monotonic', return_value=1000):
            self.assertEqual(self.call('processing_check', self.decision(grant)), {'allowed': False})
        self.authority.close()
        from assisthub_core.material_authority import AuthorityUnavailable
        with self.assertRaises(AuthorityUnavailable):
            self.call('processing_begin', self.begin_args())

    def test_copies_are_invocation_local_and_disconnect_invalidates(self):
        packet = self.begin_args()
        grant = self.call('processing_begin', packet)
        packet['envelope']['payload']['allowed_actions'].clear()
        grant['binding']['principal']['host'] = 'mutated'
        grant['allowed_actions'].clear()
        self.assertEqual(self.call('processing_check', self.decision(grant)), {'allowed': True})
        # All calls use MaterialAuthority.call's existing RLock, no second lock.
        self.authority.disconnect(self.source)
        self.assertEqual(self.call('processing_release', self.decision(grant)), {'allowed': False})
        self.assertEqual(self.authority.processing.tickets, {})

    def test_canonical_json_does_not_equate_boolean_or_float_with_integer(self):
        # Issue a fresh actual source with a valid original locator, rather than
        # mutating the registry to simulate source admission.
        source, peer = socket.socketpair()
        self.addCleanup(source.close); self.addCleanup(peer.close)
        challenge = self.authority.call('challenge', {}, source)
        ref = material(); ref['locators'] = [{'kind': 'time_range', 'start_s': 1, 'end_s': 2}]
        payload = dict(challenge=challenge, materials=[ref], actions=['read'])
        native = self.authority.call('issue', self.signed(payload, 'material_issue', event()), source)
        bound = self.binding(native); bound['material_ref'] = ref
        grant = self.call('processing_begin', self.begin_args(binding=bound))
        changed = deepcopy(bound); changed['material_ref']['locators'][0]['start_s'] = 1.0
        self.assertEqual(self.call('processing_check', self.decision(grant, binding=changed)), {'allowed': False})
        changed['material_ref']['locators'][0]['start_s'] = True
        from assisthub_core.contracts import ContractError
        with self.assertRaises(ContractError):
            self.call('processing_check', self.decision(grant, binding=changed))
        self.assertEqual(self.call('processing_release', self.decision(grant, binding=bound)), {'allowed': True})
