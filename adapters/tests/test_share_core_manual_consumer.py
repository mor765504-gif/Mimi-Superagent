"""Contract-only B10 consumer composition; NOT real Core issuer/RC evidence.

The dedicated issuer implementation/wire is absent from this worktree. The
fixture below implements only the already frozen check_manual(selection) port;
it must never be installed as a product authority or cited as native consent.
No provider, external send, shared service assembly or Core ticket release.
"""
from dataclasses import replace
import json

import pytest

from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.share_intake.core_manual_consumer import CoreManualConsumer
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


@pytest.fixture
def selected():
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


def test_contract_only_current_issuer_to_typed_selection(selected):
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


@pytest.mark.parametrize('field', ['owner', 'task', 'selector', 'epoch',
                                  'selection_revision', 'operation'])
def test_contract_only_foreign_subject_scope_and_epoch(selected, field):
    issuer = ContractOnlyManualIssuer(selected)
    consumer = CoreManualConsumer(authority=issuer)
    assert_refused(consumer.select_manual(replace(selected, **{field: 'foreign'})))


@pytest.mark.parametrize('source_id', [True, 2])
def test_contract_only_foreign_source_including_bool_integer_alias(selected, source_id):
    issuer = ContractOnlyManualIssuer(selected)
    foreign = replace(selected.material_ref,
        source_ref={'surface': 'contract-only', 'event_id': source_id})
    candidate = replace(selected, material_ref=foreign,
        evidence_items=(replace(selected.evidence_items[0], material_ref=foreign),))
    assert_refused(CoreManualConsumer(authority=issuer).select_manual(candidate))


def test_contract_only_changed_evidence_cannot_borrow_material_authority(selected):
    issuer = ContractOnlyManualIssuer(selected)
    candidate = replace(selected, evidence_items=(replace(selected.evidence_items[0],
        excerpt='Not the consented excerpt.'),))
    assert_refused(CoreManualConsumer(authority=issuer).select_manual(candidate))


@pytest.mark.parametrize('state', ['active', 'source_connected', 'expired'])
@pytest.mark.parametrize('phase', [1, 2])
def test_contract_only_revocation_disconnect_expiry_before_payload_return(selected, state, phase):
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


def test_contract_only_previous_success_does_not_cache_or_restore_authority(selected):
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


def test_contract_only_fresh_epoch_needs_new_dedicated_authority(selected):
    issuer = ContractOnlyManualIssuer(selected)
    consumer = CoreManualConsumer(authority=issuer)
    fresh = replace(selected, epoch='epoch:2')
    assert_refused(consumer.select_manual(fresh))
    replacement = CoreManualConsumer(authority=ContractOnlyManualIssuer(fresh))
    assert replacement.select_manual(fresh).status == 'ok'
    assert_refused(replacement.select_manual(selected))


def test_missing_port_and_generic_material_read_grant_cannot_authorize(selected):
    class GenericReadOnly:
        def authorize(self, *args, **kwargs):
            pytest.fail('manual consumer must not call generic read authority')

    for authority in (None, GenericReadOnly(), {'allowed': True, 'action': 'read'}):
        assert_refused(CoreManualConsumer(authority=authority).select_manual(selected))


@pytest.mark.parametrize('decision', [1, 'true', {'allowed': True}, None])
def test_non_boolean_decisions_never_release_payload(selected, decision):
    class WrongDecision:
        def check_manual(self, selection):
            return decision

    assert_refused(CoreManualConsumer(authority=WrongDecision()).select_manual(selected))


@pytest.mark.parametrize('phase', [1, 2])
def test_port_failure_is_a_redacted_refusal_at_either_check(selected, phase):
    issuer = ContractOnlyManualIssuer(selected)

    def fail():
        if len(issuer.seen) == phase:
            raise EOFError('CONTRACT_ONLY_PRIVATE_DETAIL')

    issuer.before_check = fail
    result = CoreManualConsumer(authority=issuer).select_manual(selected)
    assert_refused(result)
    assert 'CONTRACT_ONLY_PRIVATE_DETAIL' not in repr(result.to_dict())


@pytest.mark.parametrize('status', ['partial', 'unknown', 'failed', 'unavailable',
                                     'needs_authorization', 'empty', 'running'])
def test_current_contract_authority_never_promotes_non_ok_producer(selected, status):
    candidate = replace(selected, evidence_status=status)
    issuer = ContractOnlyManualIssuer(candidate)
    assert_refused(CoreManualConsumer(authority=issuer).select_manual(candidate))
