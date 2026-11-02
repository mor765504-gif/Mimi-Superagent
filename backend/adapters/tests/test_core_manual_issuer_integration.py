"""Actual Core AF_UNIX issuer -> B10 -> release, with synthetic native events.

The native signer/verifier and Core code are real; the key, events, material and
derived evidence are synthetic. Test-only observation ingest below is not an
installed final writer, real user consent, processing permission or an RC.
"""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError, CoreSession
from assisthub_core.server import CoreServer
from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.share_intake.core_manual_consumer import (
    CoreManualAuthority, CoreManualConsumer, manual_selection_payload,
)
from adapters.share_intake.manual_selection import ManualSelection
from core.tests.test_material_authority import KEY, event, material


@contextmanager
def native_fixture():
    with tempfile.TemporaryDirectory(prefix='b10-', dir=Path('/tmp').resolve()) as tmp:
        host = SimpleNamespace(root=Path(tmp), now=1800000000.0, sources=[])
        host.signer = TurnSigner(KEY, owner='owner', chat='chat', clock=lambda: host.now)

        def start():
            host.server = CoreServer(host.root/'core.db', host.root/'blobs', host.root/'w.sock',
                host_socket_path=host.root/'h.sock', material_turn_verifier=TurnVerifier(
                    KEY, owner='owner', chat='chat', clock=lambda: host.now))
            host.server.start()
            host.client = CoreClient(host.root/'h.sock')

        def signed(payload, purpose, who):
            return dict(payload=payload, credential=host.signer.issue(who, purpose, payload))

        start()
        host.start, host.signed = start, signed
        try:
            host.source = CoreSession(host.root/'h.sock').connect()
            host.sources.append(host.source)
            host.challenge = host.source.material_authority('challenge', {})
            host.material = MaterialRef.from_dict(material())
            payload = dict(challenge=host.challenge, materials=[host.material.to_dict()], actions=['read'])
            host.binding = host.source.material_authority('issue',
                signed(payload, 'material_issue', event()))
            evidence = EvidenceItem('synthetic-evidence', host.material, {'kind': 'page', 'page': 2},
                'Synthetic native-derived text.', 'ocr', 'en', 'synthetic-scope', None, None,
                host.material.fetched_at, ('synthetic-document-job', host.material.blob_ref))
            host.selection = ManualSelection(host.binding['owner'], host.binding['task'],
                host.binding['selector'], host.binding['epoch'], 'selection:1',
                'select_manual', host.material, (evidence,), 'ok')

            def issue():
                payload = dict(challenge=host.challenge, binding=host.binding,
                    selection=manual_selection_payload(host.selection))
                grant = host.source.material_authority('manual_issue', signed(payload,
                    'manual_issue', event('manual-consent', 'Select this exact evidence manually')))
                host.ticket = grant['ticket']
                host.authority = CoreManualAuthority(client=host.client,
                    source=host.source, ticket=host.ticket)
                host.consumer = CoreManualConsumer(authority=host.authority)
                return grant

            host.issue = issue
            yield host
        finally:
            for source in host.sources:
                source.close()
            host.server.stop()


def refused(result):
    assert result.status != 'ok'
    assert result.data is None
    assert result.evidence_refs == ()


class CoreManualIssuerIntegrationTests(unittest.TestCase):
    def test_native_issue_pure_checks_then_explicit_once_only_release(self):
        with native_fixture() as native:
            grant = native.issue()
            assert set(grant) == {'ticket', 'expires_at'}
            assert grant['expires_at'] == native.now + 300
            with patch.object(native.client, 'material_authority',
                              wraps=native.client.material_authority) as wire:
                assert native.consumer.select_manual(native.selection).status == 'ok'
                assert [call.args[0] for call in wire.call_args_list] == ['manual_check', 'manual_check']
                wire.reset_mock()
                result = native.consumer.select_manual_and_release(native.selection)
                assert result.status == 'ok'
                assert result.data['material_ref'] == native.material
                assert result.data['evidence_items'] == native.selection.evidence_items
                assert result.data['official'] is False
                assert result.data['official_compliance'] is False
                assert [call.args[0] for call in wire.call_args_list] == [
                    'manual_check', 'manual_check', 'manual_release']
                for call in wire.call_args_list:
                    assert call.args[1] == dict(ticket=native.ticket,
                        selection=manual_selection_payload(native.selection))
            assert native.source.connection is not None
            assert native.authority.check_manual(native.selection) is False
            assert native.authority.release_manual(native.selection) is False
            refused(native.consumer.select_manual_and_release(native.selection))

    def test_native_release_then_test_host_observation_persists_without_restored_authority(self):
        with native_fixture() as native:
            native.issue()
            result = native.consumer.select_manual_and_release(native.selection)
            assert result.status == 'ok'
            # This is explicit test-host composition using the existing ingest API.
            # The adapter itself performs no write and promises no cross-RPC transaction.
            payload = dict(selection=result.to_dict(), observed_at='2026-10-19T00:00:00Z',
                           attempt_id='synthetic-b10-observation')
            envelope = contracts.make_envelope('manual', 'synthetic-b10', 'note', payload,
                                               payload['observed_at'])
            receipt = native.client.ingest(envelope)
            assert receipt['status'] == 'accepted'
            assert native.client.ingest(envelope)['status'] == 'duplicate'
            native.source.close()
            native.server.stop()
            with sqlite3.connect(native.root/'core.db') as db:
                row = db.execute('SELECT payload_json, content_hash FROM source_events '
                                 'WHERE idempotency_key=?', (envelope['idempotency_key'],)).fetchone()
                assert json.loads(row[0]) == payload
                assert row[1] == envelope['content_hash']
                assert db.execute('SELECT count(*) FROM source_events').fetchone()[0] == 1
                assert db.execute('SELECT count(*) FROM source_observations').fetchone()[0] == 2
            native.start()
            fresh_source = CoreSession(native.root/'h.sock').connect()
            native.sources.append(fresh_source)
            authority = CoreManualAuthority(client=native.client, source=fresh_source, ticket=native.ticket)
            consumer = CoreManualConsumer(authority=authority)
            refused(consumer.select_manual_and_release(native.selection))
            refused(consumer.select_manual_and_release(payload['selection']))
            assert authority.release_manual(native.selection) is False

    def test_native_foreign_subject_and_evidence_cannot_borrow_ticket(self):
        for field in ['owner', 'task', 'selector', 'epoch', 'selection_revision',
                                          'evidence_content', 'evidence_provenance', 'material']:
            with self.subTest(field=field):
                with native_fixture() as native:
                    native.issue()
                    selected = native.selection
                    if field == 'evidence_content':
                        changed = replace(selected, evidence_items=(replace(selected.evidence_items[0],
                                                                           excerpt='foreign text'),))
                    elif field == 'evidence_provenance':
                        changed = replace(selected, evidence_items=(replace(selected.evidence_items[0],
                                                                           derivation_refs=('foreign-job',)),))
                    elif field == 'material':
                        ref = replace(selected.material_ref, revision='foreign')
                        changed = replace(selected, material_ref=ref,
                                          evidence_items=(replace(selected.evidence_items[0], material_ref=ref),))
                    else:
                        changed = replace(selected, **{field: 'foreign'})
                    refused(native.consumer.select_manual_and_release(changed))
                    assert native.authority.release_manual(changed) is False
                    assert native.authority.check_manual(selected) is True

    def test_native_signed_stop_at_each_check_or_final_release_denies(self):
        for boundary in [1, 2, 3]:
            with self.subTest(boundary=boundary):
                with native_fixture() as native:
                    native.issue()
                    args = dict(ticket=native.ticket, selection=manual_selection_payload(native.selection))
                    # Native revoke requires signed /stop, even on the private host socket.
                    with self.assertRaises(CoreError):
                        native.client.material_authority('manual_revoke', native.signed(
                            args, 'manual_revoke', event('not-stop', 'ordinary text')))
                    wire = native.client.material_authority
                    calls = []

                    def revoke_at_boundary(operation, arguments):
                        calls.append(operation)
                        if len(calls) == boundary:
                            assert wire('manual_revoke', native.signed(args, 'manual_revoke',
                                event('stop', '/stop'))) == {'revoked': True}
                        return wire(operation, arguments)

                    with patch.object(native.client, 'material_authority', side_effect=revoke_at_boundary):
                        refused(native.consumer.select_manual_and_release(native.selection))
                    assert len(calls) == boundary
                    assert native.authority.release_manual(native.selection) is False

    def test_native_disconnect_before_checks_or_release_never_returns_evidence(self):
        for boundary in [1, 2, 3]:
            with self.subTest(boundary=boundary):
                with native_fixture() as native:
                    native.issue()
                    wire = native.client.material_authority
                    calls = []

                    def disconnect_at_boundary(operation, arguments):
                        calls.append(operation)
                        if len(calls) == boundary:
                            native.source.close()
                        return wire(operation, arguments)

                    with patch.object(native.client, 'material_authority', side_effect=disconnect_at_boundary):
                        refused(native.consumer.select_manual_and_release(native.selection))
                    assert len(calls) == boundary
                    assert native.authority.release_manual(native.selection) is False

    def test_native_read_ticket_is_not_manual_or_processing_authority(self):
        with native_fixture() as native:
            ref = native.material.to_dict()
            payload = dict(binding=native.binding, material=ref, action='read',
                           tool='inspect_media', arguments={'material_ref': ref})
            read = native.client.material_authority('begin', native.signed(payload, 'material_read', event()))
            authority = CoreManualAuthority(client=native.client, source=native.source, ticket=read['ticket'])
            refused(CoreManualConsumer(authority=authority).select_manual_and_release(native.selection))
            assert authority.release_manual(native.selection) is False
            # Manual checks did not consume/promote this separate native read ticket.
            assert native.client.material_authority('check', dict(ticket=read['ticket'],
                binding=native.binding, material=ref, action='read')) == {'allowed': True}

    def test_native_expiry_and_unavailable_transport_fail_closed(self):
        with native_fixture() as native:
            native.issue()
            unreachable = CoreManualAuthority(client=CoreClient(native.root/'missing.sock', timeout=0.1),
                source=native.source, ticket=native.ticket)
            refused(CoreManualConsumer(authority=unreachable).select_manual_and_release(native.selection))
            assert unreachable.release_manual(native.selection) is False
            assert native.authority.check_manual(native.selection) is True
            native.now += 300
            refused(native.consumer.select_manual_and_release(native.selection))
            assert native.authority.release_manual(native.selection) is False
            native.now -= 300
            refused(native.consumer.select_manual_and_release(native.selection))


if __name__ == '__main__':
    unittest.main()
