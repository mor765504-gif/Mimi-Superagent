"""Real AF_UNIX Core producer; authority is SYNTHETIC signed native events.

No MM fixture/port is promoted, no provider/send, and no real user consent.
"""
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from assisthub_core import core_protocol as p
from assisthub_core.server import CoreServer
from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from core.tests.test_material_authority import event, material, KEY


def selection(binding):
    ref = MaterialRef.from_dict(material())
    evidence = EvidenceItem('synthetic-ocr-1', ref, None, 'synthetic text',
                            'ocr', 'en', None, None, None, None, ('synthetic-derivation-1',))
    return dict(owner=binding['owner'], task=binding['task'], selector=binding['selector'],
                epoch=binding['epoch'], selection_revision='selection-1', operation='select_manual',
                material_ref=ref.to_dict(), evidence_items=[evidence.to_dict()], evidence_status='ok')


class ManualAuthorityWireTests(unittest.TestCase):
    def setUp(self):
        # Keep AF_UNIX paths short on both macOS and Linux.
        self.tmp = tempfile.TemporaryDirectory(prefix='m-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = [1800000000.0]
        self.signer = TurnSigner(KEY, owner='owner', chat='chat', clock=lambda: self.now[0])
        self.server = None
        self.start()
        self.addCleanup(self.stop)
        self.source = p.CoreSession(self.root/'h.sock').connect()
        self.addCleanup(self.source.close)
        self.challenge = self.source.material_authority('challenge', {})
        payload = dict(challenge=self.challenge, materials=[material()], actions=['read'])
        self.binding = self.source.material_authority('issue', self.signed(payload, 'material_issue', event()))
        self.selected = selection(self.binding)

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

    def signed(self, payload, tool='manual_issue', who=None):
        return dict(payload=payload, credential=self.signer.issue(
            who or event('manual-consent-1', 'Select this exact derived evidence manually'), tool, payload))

    def issue(self, selected=None, source=None, **overrides):
        payload = dict(challenge=self.challenge, binding=self.binding,
                       selection=self.selected if selected is None else selected)
        payload.update(overrides)
        packet = self.signed(payload)
        grant = (source or self.source).material_authority('manual_issue', packet)
        return grant, packet

    def check_args(self, grant, selected=None):
        return dict(ticket=grant['ticket'], selection=self.selected if selected is None else selected)

    def check(self, grant, selected=None, op='manual_check'):
        return self.host.material_authority(op, self.check_args(grant, selected))['allowed']

    def assert_denied(self, op, args, client=None):
        with self.assertRaises(p.CoreError) as caught:
            (client or self.host).material_authority(op, args)
        self.assertIn(caught.exception.code, ('SERVICE_REJECTED', 'BAD_REQUEST', 'SERVICE_UNAVAILABLE'))

    def test_real_private_issue_two_checks_and_exact_once_release(self):
        grant, _ = self.issue()
        self.assertEqual(set(grant), {'ticket', 'expires_at'})
        self.assertEqual(grant['expires_at'], self.now[0] + 300)
        self.assertIs(self.check(grant), True)
        self.assertIs(self.check(grant), True)
        self.assertIs(self.check(grant, op='manual_release'), True)
        self.assertIs(self.check(grant), False)
        self.assertIs(self.check(grant, op='manual_release'), False)

    def test_read_ticket_and_read_signature_never_authorize_manual(self):
        ref = material()
        payload = dict(binding=self.binding, material=ref, action='read', tool='inspect_media',
                       arguments={'material_ref': ref})
        read = self.host.material_authority('begin', self.signed(payload, 'material_read', event()))
        self.assertIs(self.check(read), False)
        payload = dict(challenge=self.challenge, binding=self.binding, selection=self.selected)
        self.assert_denied('manual_issue', self.signed(payload, 'material_issue', event()), self.source)
        self.assertIs(self.check({'ticket': self.binding['selector']}), False)

    def test_unsigned_tampered_or_wrong_purpose_native_packet_denied(self):
        payload = dict(challenge=self.challenge, binding=self.binding, selection=self.selected)
        packet = self.signed(payload)
        tampered = deepcopy(packet)
        tampered['payload']['selection']['selection_revision'] = 'tampered'
        self.assert_denied('manual_issue', tampered, self.source)
        tampered = deepcopy(packet)
        tampered['credential']['claims']['event']['text'] = 'forged native consent'
        self.assert_denied('manual_issue', tampered, self.source)
        tampered = deepcopy(packet)
        tampered['credential']['mac'] = '0'*64
        self.assert_denied('manual_issue', tampered, self.source)
        self.assert_denied('manual_issue', self.signed(payload, 'manual_revoke'), self.source)
        # Neither restored-looking ticket data nor host socket possession signs consent.
        self.assert_denied('manual_issue', dict(payload=payload, credential={}), self.source)
        self.assertEqual(self.server.services.material_authority.manual.tickets, {})
        granted = self.source.material_authority('manual_issue', packet)
        self.assertIs(self.check(granted), True)

    def test_exact_selection_every_identity_and_evidence_content(self):
        grant, _ = self.issue()
        variants = []
        for key in ('owner', 'task', 'selector', 'epoch', 'selection_revision', 'operation', 'evidence_status'):
            changed = deepcopy(self.selected); changed[key] = 'other'; variants.append(changed)
        for key, value in (('revision', 'other'), ('sha256', 'b'*64), ('source_ref', {'surface':'school-lark','event_id':'other'}),
                           ('blob_ref', 'other'), ('fetched_at', '2026-10-10T00:00:00Z')):
            changed = deepcopy(self.selected); changed['material_ref'][key] = value
            changed['evidence_items'][0]['material_ref'][key] = value; variants.append(changed)
        for key, value in (('evidence_id', 'other'), ('excerpt', 'changed'), ('derivation_refs', ['other']),
                           ('evidence_kind', 'summary'), ('locator', {'kind':'page','page':2})):
            changed = deepcopy(self.selected); changed['evidence_items'][0][key] = value; variants.append(changed)
        for changed in variants:
            with self.subTest(changed=changed):
                try:
                    self.assertIs(self.check(grant, changed), False)
                    self.assertIs(self.check(grant, changed, op='manual_release'), False)
                except p.CoreError as exc:
                    self.assertIn(exc.code, ('SERVICE_REJECTED', 'BAD_REQUEST'))
                self.assertIs(self.check(grant), True)

    def test_issuance_binds_native_actor_task_material_source_and_epoch(self):
        for key in ('owner', 'task', 'selector', 'epoch'):
            changed = deepcopy(self.selected); changed[key] = 'other'
            payload = dict(challenge=self.challenge, binding=self.binding, selection=changed)
            with self.subTest(key=key):
                self.assert_denied('manual_issue', self.signed(payload), self.source)
        changed = deepcopy(self.selected)
        changed['material_ref']['revision'] = 'other'
        changed['evidence_items'][0]['material_ref']['revision'] = 'other'
        self.assert_denied('manual_issue', self.signed(dict(challenge=self.challenge,
            binding=self.binding, selection=changed)), self.source)
        with p.CoreSession(self.root/'h.sock') as foreign:
            challenge = foreign.material_authority('challenge', {})
            self.assert_denied('manual_issue', self.signed(dict(challenge=challenge,
                binding=self.binding, selection=self.selected)), foreign)
        self.assert_denied('manual_issue', self.signed(dict(challenge=dict(self.challenge, epoch='old'),
            binding=self.binding, selection=self.selected)), self.source)
        # Native verification rejects foreign sender even with a valid synthetic MAC.
        other = TurnSigner(KEY, owner='foreign', chat='chat', clock=lambda:self.now[0])
        payload = dict(challenge=self.challenge, binding=self.binding, selection=self.selected)
        self.assert_denied('manual_issue', dict(payload=payload,
            credential=other.issue(dict(event(), sender='foreign'), 'manual_issue', payload)), self.source)
        for text in ('', '   ', '/read', '/stop'):
            self.assert_denied('manual_issue', self.signed(payload, who=event('manual', text)), self.source)

    def test_manual_revoke_between_checks_and_native_stop_required(self):
        grant, _ = self.issue()
        self.assertIs(self.check(grant), True)
        args = self.check_args(grant)
        self.assert_denied('manual_revoke', self.signed(args, 'manual_revoke'))
        self.assertIs(self.check(grant), True)
        reply = self.host.material_authority('manual_revoke', self.signed(args, 'manual_revoke', event('stop', '/stop')))
        self.assertIs(reply['revoked'], True)
        self.assertIs(self.check(grant), False)
        self.assertIs(self.check(grant, op='manual_release'), False)

    def test_parent_revoke_between_checks_also_fences_release(self):
        grant, _ = self.issue()
        self.assertIs(self.check(grant), True)
        self.host.material_authority('revoke', self.signed({'binding':self.binding}, 'material_revoke', event('stop', '/stop')))
        self.assertIs(self.check(grant), False)
        self.assertIs(self.check(grant, op='manual_release'), False)
        self.assert_denied('manual_issue', self.signed(dict(challenge=self.challenge,
            binding=self.binding, selection=self.selected)), self.source)

    def test_held_source_disconnect_invalidates_immediately(self):
        grant, _ = self.issue()
        self.assertIs(self.check(grant), True)
        self.source.close()
        self.assertIs(self.check(grant), False)
        self.assertIs(self.check(grant, op='manual_release'), False)

    def test_restart_same_database_refuses_restored_ticket_and_old_consent(self):
        grant, packet = self.issue()
        self.source.close(); self.stop(); self.start()
        with p.CoreSession(self.root/'h.sock') as fresh:
            new_epoch = fresh.material_authority('challenge', {})['epoch']
            self.assertNotEqual(new_epoch, self.binding['epoch'])
            self.assertIs(self.check(grant), False)
            self.assertIs(self.check(grant, op='manual_release'), False)
            self.assert_denied('manual_issue', packet, fresh)
            self.assert_denied('manual_restore', self.check_args(grant), fresh)
            self.assert_denied('manual_issue', self.signed(packet['payload']), fresh)
        self.assertEqual(self.server.services.material_authority.manual.tickets, {})

    def test_native_expiry_replay_and_no_reissue_after_release(self):
        grant, packet = self.issue()
        self.assert_denied('manual_issue', packet, self.source)
        self.assertIs(self.check(grant, op='manual_release'), True)
        self.assert_denied('manual_issue', packet, self.source)
        current, expired_packet = self.issue()
        self.now[0] += 300
        self.assertIs(self.check(current), False)
        self.assertIs(self.check(current, op='manual_release'), False)
        self.assert_denied('manual_issue', expired_packet, self.source)
        self.now[0] -= 300
        self.assertIs(self.check(current), False, 'observed expiry must not revive on clock rollback')
        self.now[0] += 300
        # Even a never-used signature expires; expiry is not only replay denial.
        self.now[0] -= 300
        payload = dict(challenge=self.challenge, binding=self.binding, selection=self.selected)
        unused = self.signed(payload)
        self.now[0] += 300
        self.assert_denied('manual_issue', unused, self.source)

    def test_monotonic_expiry_and_wall_clock_rollback_fail_closed(self):
        with patch('assisthub_core.manual_authority.monotonic', return_value=1000):
            grant, _ = self.issue()
        with patch('assisthub_core.manual_authority.monotonic', return_value=1300):
            self.assertIs(self.check(grant), False)
        grant, _ = self.issue()
        self.now[0] -= 1
        self.assertIs(self.check(grant), False)

    def test_no_verifier_and_public_socket_deny_every_manual_operation(self):
        grant, packet = self.issue()
        public = p.CoreClient(self.root/'w.sock')
        for op, args in (('manual_issue', packet), ('manual_check', self.check_args(grant)),
                         ('manual_release', self.check_args(grant)),
                         ('manual_revoke', self.signed(self.check_args(grant), 'manual_revoke', event('stop','/stop')))):
            with self.subTest(op=op):
                self.assert_denied(op, args, public)
        self.source.close(); self.stop(); self.start(verifier=False)
        for op, args in (('challenge', {}), ('manual_issue', packet), ('manual_check', self.check_args(grant)),
                         ('manual_release', self.check_args(grant))):
            self.assert_denied(op, args)

    def test_malformed_packets_never_internal_or_grant(self):
        payload = dict(challenge=self.challenge, binding=self.binding, selection=self.selected)
        for args in ({}, {'payload':payload}, {'payload':[], 'credential':{}},
                     {'payload':payload, 'credential':None}):
            self.assert_denied('manual_issue', args, self.source)
        for value in (None, True, 1, [], {}, ' ', ' x '):
            for field in ('owner', 'task', 'selector', 'epoch', 'selection_revision'):
                changed = deepcopy(self.selected); changed[field] = value
                with self.subTest(field=field, value=value):
                    self.assert_denied('manual_issue', self.signed(dict(payload, selection=changed)), self.source)
        for field, value in (('selector', []), ('generation', True), ('epoch', [])):
            self.assert_denied('manual_issue', self.signed(dict(payload, binding=dict(self.binding, **{field:value}))), self.source)
        for selected in (None, [], {}, dict(self.selected, extra=True), dict(self.selected, evidence_items=[]),
                         dict(self.selected, evidence_items=[{}])):
            self.assert_denied('manual_issue', self.signed(dict(payload, selection=selected)), self.source)
        grant, _ = self.issue()
        for args in ({}, {'ticket':[],'selection':self.selected}, {'ticket':grant['ticket'],'selection':None}):
            self.assert_denied('manual_check', args)
            self.assert_denied('manual_release', args)
        self.assertIs(self.check(grant), True)

    def test_duplicate_original_or_unbound_derived_evidence_denied(self):
        variants = []
        duplicate = deepcopy(self.selected)
        duplicate['evidence_items'] *= 2; variants.append(duplicate)
        for key, value in (('evidence_kind', 'original'), ('derivation_refs', []), ('evidence_id', ' bad ')):
            changed = deepcopy(self.selected); changed['evidence_items'][0][key] = value; variants.append(changed)
        changed = deepcopy(self.selected)
        changed['evidence_items'][0]['material_ref']['revision'] = 'other'; variants.append(changed)
        for changed in variants:
            self.assert_denied('manual_issue', self.signed(dict(challenge=self.challenge,
                binding=self.binding, selection=changed)), self.source)

    def test_concurrent_release_has_one_winner_under_authority_lock(self):
        grant, _ = self.issue()
        barrier = threading.Barrier(3)
        results = []
        def release():
            barrier.wait()
            results.append(self.check(grant, op='manual_release'))
        threads = [threading.Thread(target=release) for _ in range(2)]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join(timeout=5)
        self.assertEqual(sorted(results), [False, True])
        self.assertIs(self.check(grant), False)
