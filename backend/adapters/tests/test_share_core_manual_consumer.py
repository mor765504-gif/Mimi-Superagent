"""Consumer unit/contract tests; NOT native consent or installed RC evidence.

The contract-only fixture must never be installed as product authority. Transport
unit tests mock replies; actual Core wire coverage is in the integration module.
"""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from assisthub_core.core_protocol import CoreClient, CoreSession
from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.share_intake.core_manual_consumer import (
    CoreManualAuthority, CoreManualConsumer, manual_selection_payload,
)
from adapters.share_intake.manual_selection import ManualSelection


def identity(selection):
    return json.dumps({**vars(selection),
        'material_ref': selection.material_ref.to_dict(),
        'evidence_items': [item.to_dict() for item in selection.evidence_items]},
        sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


class ContractOnlyManualIssuer:
    """Synthetic current authority; no real Core issuance, signature or socket."""

    def __init__(self, selection):
        self.expected = identity(selection)
        self.active = True
        self.source_connected = True
        self.now = 0
        self.expires_at = 10
        self.seen = []
        self.before_check = lambda: None

    def check_manual(self, selection):
        self.seen.append(selection)
        self.before_check()
        return (self.active and self.source_connected and self.now < self.expires_at
                and identity(selection) == self.expected)


def selected_fixture():
    material = MaterialRef({'surface': 'contract-only', 'event_id': 1}, 'revision:1',
        'a' * 64, 'application/pdf', 'fixture.pdf', 'blob:' + 'a' * 64,
        '2026-10-19T00:00:00Z', ({'kind': 'page', 'page': 2},), 'original')
    evidence = EvidenceItem('evidence:1', material, {'kind': 'page', 'page': 2},
        'Contract-only derived excerpt.', 'derived', 'en', 'selected-page', None, None,
        material.fetched_at, ('document-job:1', material.blob_ref))
    return ManualSelection('owner:1', 'task:1', 'selector:1', 'epoch:1',
        'selection-revision:1', 'select_manual', material, (evidence,), 'ok')


def assert_refused(result):
    assert result.status != 'ok'
    assert result.data is None
    assert result.evidence_refs == ()


class CoreManualConsumerTests(unittest.TestCase):
    def test_contract_only_current_issuer_to_typed_selection(self):
        selected = selected_fixture()
        issuer = ContractOnlyManualIssuer(selected)
        result = CoreManualConsumer(authority=issuer).select_manual(selected)
        assert result.status == 'ok'
        assert result.data['material_ref'] is selected.material_ref
        assert result.data['evidence_items'] == selected.evidence_items
        assert result.evidence_refs == ('evidence:1',)
        assert result.data['official'] is False
        assert result.data['official_compliance'] is False
        assert len(issuer.seen) == 2
        assert all(value is selected for value in issuer.seen)

    def test_contract_only_foreign_subject_scope_and_epoch(self):
        for field in ['owner', 'task', 'selector', 'epoch',
                                          'selection_revision', 'operation']:
            with self.subTest(field=field):
                selected = selected_fixture()
                issuer = ContractOnlyManualIssuer(selected)
                consumer = CoreManualConsumer(authority=issuer)
                assert_refused(consumer.select_manual(replace(selected, **{field: 'foreign'})))

    def test_contract_only_foreign_source_including_bool_integer_alias(self):
        for source_id in [True, 2]:
            with self.subTest(source_id=source_id):
                selected = selected_fixture()
                issuer = ContractOnlyManualIssuer(selected)
                foreign = replace(selected.material_ref,
                    source_ref={'surface': 'contract-only', 'event_id': source_id})
                candidate = replace(selected, material_ref=foreign,
                    evidence_items=(replace(selected.evidence_items[0], material_ref=foreign),))
                assert_refused(CoreManualConsumer(authority=issuer).select_manual(candidate))

    def test_contract_only_changed_evidence_cannot_borrow_material_authority(self):
        selected = selected_fixture()
        issuer = ContractOnlyManualIssuer(selected)
        candidate = replace(selected, evidence_items=(replace(selected.evidence_items[0],
            excerpt='Not the consented excerpt.'),))
        assert_refused(CoreManualConsumer(authority=issuer).select_manual(candidate))

    def test_contract_only_revocation_disconnect_expiry_before_payload_return(self):
        for state in ['active', 'source_connected', 'expired']:
            for phase in [1, 2]:
                with self.subTest(state=state, phase=phase):
                    selected = selected_fixture()
                    issuer = ContractOnlyManualIssuer(selected)

                    def invalidate():
                        if len(issuer.seen) == phase:
                            if state == 'expired':
                                issuer.now = issuer.expires_at
                            else:
                                setattr(issuer, state, False)

                    issuer.before_check = invalidate
                    result = CoreManualConsumer(authority=issuer).select_manual(selected)
                    assert_refused(result)
                    assert result.gaps == ('current_manual_selection_required',)
                    assert len(issuer.seen) == phase

    def test_contract_only_previous_success_does_not_cache_or_restore_authority(self):
        selected = selected_fixture()
        issuer = ContractOnlyManualIssuer(selected)
        consumer = CoreManualConsumer(authority=issuer)
        prior = consumer.select_manual(selected)
        assert prior.status == 'ok'
        issuer.active = False
        for _ in range(2):
            assert_refused(consumer.select_manual(selected))
        for restored in (prior, prior.data, prior.to_dict()):
            assert_refused(consumer.select_manual(restored))
        assert len(issuer.seen) == 4

    def test_contract_only_fresh_epoch_needs_new_dedicated_authority(self):
        selected = selected_fixture()
        issuer = ContractOnlyManualIssuer(selected)
        consumer = CoreManualConsumer(authority=issuer)
        fresh = replace(selected, epoch='epoch:2')
        assert_refused(consumer.select_manual(fresh))
        replacement = CoreManualConsumer(authority=ContractOnlyManualIssuer(fresh))
        assert replacement.select_manual(fresh).status == 'ok'
        assert_refused(replacement.select_manual(selected))

    def test_missing_port_and_generic_material_read_grant_cannot_authorize(self):
        selected = selected_fixture()
        class GenericReadOnly:
            def authorize(self, *args, **kwargs):
                raise AssertionError('manual consumer must not call generic read authority')

        for authority in (None, GenericReadOnly(), {'allowed': True, 'action': 'read'}):
            assert_refused(CoreManualConsumer(authority=authority).select_manual(selected))

    def test_non_boolean_decisions_never_release_payload(self):
        for decision in [1, 'true', {'allowed': True}, None]:
            with self.subTest(decision=decision):
                selected = selected_fixture()
                class WrongDecision:
                    def check_manual(self, selection):
                        return decision

                assert_refused(CoreManualConsumer(authority=WrongDecision()).select_manual(selected))

    def test_port_failure_is_a_redacted_refusal_at_either_check(self):
        for phase in [1, 2]:
            with self.subTest(phase=phase):
                selected = selected_fixture()
                issuer = ContractOnlyManualIssuer(selected)

                def fail():
                    if len(issuer.seen) == phase:
                        raise EOFError('CONTRACT_ONLY_PRIVATE_DETAIL')

                issuer.before_check = fail
                result = CoreManualConsumer(authority=issuer).select_manual(selected)
                assert_refused(result)
                assert 'CONTRACT_ONLY_PRIVATE_DETAIL' not in repr(result.to_dict())

    def test_current_contract_authority_never_promotes_non_ok_producer(self):
        for status in ['partial', 'unknown', 'failed', 'unavailable',
                                             'needs_authorization', 'empty', 'running']:
            with self.subTest(status=status):
                selected = selected_fixture()
                candidate = replace(selected, evidence_status=status)
                issuer = ContractOnlyManualIssuer(candidate)
                assert_refused(CoreManualConsumer(authority=issuer).select_manual(candidate))

    def test_transport_exact_wire_and_boolean_only(self):
        for method,operation in [
            ('check_manual', 'manual_check'), ('release_manual', 'manual_release')]:
            for reply,expected in [
                ({'allowed': True}, True), ({'allowed': False}, False),
                ({'allowed': 1}, False), ({'allowed': 'true'}, False),
                ({'allowed': {'allowed': True}}, False), ({}, False), (None, False)]:
                with self.subTest(method=method, operation=operation, reply=reply, expected=expected):
                    selected = selected_fixture()
                    client = CoreClient('/unused-unit-socket')
                    source = CoreSession('/unused-unit-socket')
                    # Unit-only connection sentinel; this is not a live authority fixture.
                    source.connection = object()
                    authority = CoreManualAuthority(client=client, source=source, ticket='host-ticket')
                    with patch.object(client, 'material_authority', return_value=reply) as call:
                        assert getattr(authority, method)(selected) is expected
                    call.assert_called_once_with(operation, {
                        'ticket': 'host-ticket', 'selection': json.loads(identity(selected))})

    def test_transport_errors_are_redacted_and_closed_source_does_not_reconnect(self):
        selected = selected_fixture()
        client = CoreClient('/unused-unit-socket')
        source = CoreSession('/unused-unit-socket')
        source.connection = object()
        authority = CoreManualAuthority(client=client, source=source, ticket='host-ticket')
        with patch.object(client, 'material_authority', side_effect=EOFError('PRIVATE_DETAIL')):
            for method in (authority.check_manual, authority.release_manual):
                assert method(selected) is False
        source.connection = None
        with patch.object(client, 'material_authority') as call:
            assert authority.check_manual(selected) is False
            assert authority.release_manual(selected) is False
            call.assert_not_called()

    def test_explicit_release_failure_never_returns_checked_payload(self):
        for release in [False, 1, 'true', None, EOFError('PRIVATE_DETAIL')]:
            with self.subTest(release=release):
                selected = selected_fixture()
                issuer = ContractOnlyManualIssuer(selected)
                with patch.object(issuer, 'release_manual', create=True) as final:
                    if isinstance(release, Exception):
                        final.side_effect = release
                    else:
                        final.return_value = release
                    result = CoreManualConsumer(authority=issuer).select_manual_and_release(selected)
                    assert_refused(result)
                    assert 'PRIVATE_DETAIL' not in repr(result.to_dict())
                    final.assert_called_once_with(selected)
                assert len(issuer.seen) == 2

    def test_pure_check_contract_stays_non_consuming_and_release_requires_port(self):
        selected = selected_fixture()
        issuer = ContractOnlyManualIssuer(selected)
        consumer = CoreManualConsumer(authority=issuer)
        assert consumer.select_manual(selected).status == 'ok'
        assert_refused(consumer.select_manual_and_release(selected))
        assert manual_selection_payload(selected) == json.loads(identity(selected))

    def test_invalid_selection_and_non_ok_result_do_not_release(self):
        selected = selected_fixture()
        issuer = ContractOnlyManualIssuer(selected)
        with patch.object(issuer, 'release_manual', create=True) as final:
            consumer = CoreManualConsumer(authority=issuer)
            assert_refused(consumer.select_manual_and_release({'allowed': True}))
            assert_refused(consumer.select_manual_and_release(
                replace(selected, evidence_status='partial')))
            final.assert_not_called()


if __name__ == '__main__':
    unittest.main()
