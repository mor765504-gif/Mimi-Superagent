"""B10 pure leaf plus thin consumer fixtures; no provider or external effects."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from adapters.capability_contracts import EvidenceItem, MaterialRef, to_core_semantics
from adapters.link_intake.retention import HostBinding
from adapters.share_intake.document_deriver import NativeDocumentDeriver
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from adapters.share_intake.service import ShareIntake


def identity(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


class CurrentManualAuthority:
    """Fixture only: a host must bind this comparison to real Core consent/EOF."""
    def __init__(self, selection):
        self.expected = selection
        self.active = True
        self.connected = True
        self.calls = 0
        self.deny_on = None
        self.exception = None

    def check_manual(self, selection):
        self.calls += 1
        if self.exception:
            raise self.exception
        if self.deny_on == self.calls:
            self.active = False
        # Canonical comparison must distinguish native integer IDs and bools.
        return (self.active and self.connected and
                identity(vars(selection) | {'material_ref': selection.material_ref.to_dict(),
                         'evidence_items': [item.to_dict() for item in selection.evidence_items]}) ==
                identity(vars(self.expected) | {'material_ref': self.expected.material_ref.to_dict(),
                         'evidence_items': [item.to_dict() for item in self.expected.evidence_items]}))


class ManualSelectionTests(unittest.TestCase):
    def setUp(self):
        self.material = MaterialRef({'source': 'fixture', 'source_id': 1}, 'revision:1',
            'a' * 64, 'application/pdf', 'original.pdf', 'blob:' + 'a' * 64,
            '2026-10-18T00:00:00Z', ({'kind': 'page', 'page': 2},), 'original')
        self.item = EvidenceItem('evidence:1', self.material, {'kind': 'page', 'page': 2},
            'Observed source text.', 'derived', 'en', 'selected-page', None, None,
            self.material.fetched_at, ('document-job:1', self.material.blob_ref))
        self.selection = ManualSelection(owner='owner:1', task='task:1', selector='selection:1',
            epoch='epoch:1', selection_revision='selection-revision:1', operation='select_manual',
            material_ref=self.material, evidence_items=(self.item,), evidence_status='ok')
        self.authority = CurrentManualAuthority(self.selection)

    def select(self, selection=None, authority=None):
        return select_manual_evidence(selection or self.selection,
            authority=self.authority if authority is None else authority)

    def assert_denied(self, result):
        self.assertNotEqual(result.status, 'ok')
        self.assertIsNone(result.data)
        self.assertEqual(result.evidence_refs, ())

    def test_preserves_typed_full_original_and_evidence_without_official_claim(self):
        result = self.select()
        self.assertEqual(result.status, 'ok')
        self.assertIs(result.data['material_ref'], self.material)
        self.assertIs(result.data['evidence_items'][0], self.item)
        self.assertEqual(result.to_dict()['data']['material_ref'], self.material.to_dict())
        self.assertEqual(result.to_dict()['data']['evidence_items'], [self.item.to_dict()])
        self.assertIs(result.data['official'], False)
        self.assertIs(result.data['official_compliance'], False)
        self.assertEqual(result.data['selection_revision'], self.selection.selection_revision)
        self.assertEqual(self.authority.calls, 2)
        self.assertFalse({'course', 'deadline', 'grade', 'receipt'} & result.data.keys())
        self.assertEqual(result.usage_refs, ())

    def test_missing_or_generic_read_authority_cannot_select(self):
        self.assert_denied(select_manual_evidence(self.selection, authority=None))
        generic_read = Mock(spec=['authorize'])
        generic_read.authorize.return_value = True
        self.assert_denied(select_manual_evidence(self.selection, authority=generic_read))
        generic_read.authorize.assert_not_called()

    def test_each_exact_binding_change_denies_before_release(self):
        for name in ('owner', 'task', 'selector', 'epoch', 'selection_revision', 'operation'):
            with self.subTest(name=name):
                self.assert_denied(self.select(replace(self.selection, **{name: 'different'})))

    def test_full_material_identity_change_including_bool_vs_int_is_denied(self):
        variants = [replace(self.material, source_ref={'source': 'fixture', 'source_id': True}),
            replace(self.material, revision='revision:2'), replace(self.material, sha256='b' * 64),
            replace(self.material, blob_ref='blob:other'), replace(self.material, original_name='other.pdf'),
            replace(self.material, locators=({'kind': 'page', 'page': 3},))]
        for material in variants:
            with self.subTest(material=material):
                selected = replace(self.selection, material_ref=material,
                    evidence_items=(replace(self.item, material_ref=material),))
                self.assert_denied(self.select(selected))

    def test_revoke_at_final_check_drops_all_evidence(self):
        self.authority.deny_on = 2
        self.assert_denied(self.select())

    def test_eof_at_final_check_drops_all_evidence(self):
        def check(selection):
            if self.authority.calls == 1:
                self.authority.connected = False
            return self.authority.check_manual(selection)
        self.assert_denied(self.select(authority=Mock(check_manual=check)))
        self.assertEqual(self.authority.calls, 2)

    def test_no_evidence_inspection_when_initial_authority_denies(self):
        evidence = Mock()
        selected = replace(self.selection, evidence_items=evidence)
        self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=False))))
        self.assertEqual(evidence.mock_calls, [])

    def test_eof_and_replay_do_not_release_previous_success(self):
        self.assertEqual(self.select().status, 'ok')
        self.authority.connected = False
        self.assert_denied(self.select())
        self.assert_denied(self.select())

    def test_new_epoch_requires_new_fresh_authority(self):
        self.assertEqual(self.select().status, 'ok')
        fresh = replace(self.selection, epoch='epoch:2')
        self.assert_denied(self.select(fresh))
        self.assertEqual(self.select(fresh, CurrentManualAuthority(fresh)).status, 'ok')

    def sensitive_selection(self):
        # Synthetic only. Both source_ref and valid dom_path locators carry
        # secrets; even individual userinfo/token/path components must not leak.
        secrets = ('B10_SYNTH_TOKEN', 'B10_SYNTH_USER', 'B10_SYNTH_PASSWORD',
                   '/private/B10_SYNTH_PRIVATE/manual.pdf')
        token, user, password, private_path = secrets
        url = f'https://{user}:{password}@fixture.invalid/manual?token={token}'
        material = replace(self.material,
            source_ref={'source': 'historical-fixture', 'url': url,
                        'private': {'path': private_path, 'token': token}},
            locators=({'kind': 'dom_path', 'path': f'/a[@href="{url}"]'},
                      {'kind': 'dom_path', 'path': private_path}))
        item = replace(self.item, material_ref=material, locator=material.locators[0])
        selected = replace(self.selection, material_ref=material, evidence_items=(item,))
        for secret in secrets:
            self.assertIn(secret, repr(selected))
        return selected, secrets

    def assert_sensitive_denied(self, call, secrets):
        try:
            result = call()
        except Exception as error:
            for secret in secrets:
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, repr(error))
            self.fail('manual selection raised instead of returning a refusal')
        self.assert_denied(result)
        # to_dict is internal serialization, not a redacted/public API. There
        # is no public/redacted contract projection; inspect the existing Core
        # mapping on refusals only, including error.capability_result and gaps.
        surfaces = (str(result), repr(result), str(result.gaps), repr(result.gaps),
                    identity(result.to_dict()), identity(to_core_semantics(result)))
        for surface in surfaces:
            for secret in secrets:
                self.assertNotIn(secret, surface)
        return result

    def test_sensitive_locators_preserve_full_identity_on_internal_success(self):
        selected, secrets = self.sensitive_selection()
        result = self.select(selected, CurrentManualAuthority(selected))
        self.assertEqual(result.status, 'ok')
        self.assertIs(result.data['material_ref'], selected.material_ref)
        self.assertIs(result.data['evidence_items'][0], selected.evidence_items[0])
        self.assertEqual(result.to_dict()['data']['material_ref'], selected.material_ref.to_dict())
        self.assertEqual(result.to_dict()['data']['evidence_items'],
                         [item.to_dict() for item in selected.evidence_items])
        for secret in secrets:
            self.assertIn(secret, identity(result.to_dict()))

    def test_sensitive_locators_never_leak_from_any_refusal_branch(self):
        selected, secrets = self.sensitive_selection()
        item = selected.evidence_items[0]
        material = selected.material_ref
        allow = Mock(check_manual=Mock(return_value=True))
        cases = [('untyped_selection', vars(selected), allow),
                 ('missing_authority', selected, None),
                 ('generic_read', selected, Mock(spec=['authorize'])),
                 ('denied', selected, Mock(check_manual=Mock(return_value=False))),
                 ('truthy_reply', selected, Mock(check_manual=Mock(return_value=1)))]
        for name in ('owner', 'task', 'selector', 'epoch', 'selection_revision', 'operation'):
            cases.append((name, replace(selected, **{name: ''}), allow))
        for status in ('partial', 'unknown', 'failed', 'unavailable', 'needs_authorization',
                       'running', 'empty', 'bogus', None):
            cases.append((f'status_{status}', replace(selected, evidence_status=status), allow))
        cases.extend([
            ('untyped_material', replace(selected, material_ref=material.to_dict()), allow),
            ('snapshot', replace(selected, material_ref=replace(material, kind='web_snapshot')), allow),
            ('empty_items', replace(selected, evidence_items=()), allow),
            ('list_items', replace(selected, evidence_items=[item]), allow),
            ('untyped_item', replace(selected, evidence_items=(item.to_dict(),)), allow),
            ('provenance', replace(selected, evidence_items=(replace(item,
                material_ref=replace(material, revision='other')),)), allow),
            ('original_as_derived', replace(selected,
                evidence_items=(replace(item, evidence_kind='original'),)), allow),
            ('no_derivation', replace(selected,
                evidence_items=(replace(item, derivation_refs=()),)), allow),
            ('duplicate', replace(selected, evidence_items=(item, item)), allow),
        ])
        final_denial = CurrentManualAuthority(selected)
        final_denial.deny_on = 2
        cases.append(('final_denial', selected, final_denial))
        for error_type in (EOFError, PermissionError, OSError, RuntimeError):
            for phase in ('initial', 'final'):
                error = error_type(' '.join(secrets))
                answers = [True, error] if phase == 'final' else [error]
                cases.append((f'{phase}_{error_type.__name__}', selected,
                              Mock(check_manual=Mock(side_effect=answers))))
        for name, candidate, authority in cases:
            with self.subTest(case=name):
                self.assert_sensitive_denied(
                    lambda: select_manual_evidence(candidate, authority=authority), secrets)
        self.assertEqual(final_denial.calls, 2)

    def test_sensitive_validation_exception_text_is_not_released(self):
        selected, secrets = self.sensitive_selection()
        allow = Mock(check_manual=Mock(return_value=True))
        for error_type in (ValueError, TypeError, KeyError, RecursionError):
            with self.subTest(error=error_type.__name__):
                with patch.object(EvidenceItem, 'validate', side_effect=error_type(' '.join(secrets))):
                    self.assert_sensitive_denied(
                        lambda: select_manual_evidence(selected, authority=allow), secrets)

    def test_historical_material_requires_fresh_consent_for_each_epoch(self):
        selected, _ = self.sensitive_selection()
        e1_authority = CurrentManualAuthority(selected)
        old_result = self.select(selected, e1_authority)
        self.assertEqual(old_result.status, 'ok')
        fresh = replace(selected, epoch='epoch:2')
        self.assertIs(fresh.material_ref, selected.material_ref)
        self.assertIs(fresh.evidence_items, selected.evidence_items)
        for _ in range(2):
            denied = self.select(fresh, e1_authority)
            self.assert_denied(denied)
            self.assertEqual(denied.status, 'needs_authorization')
        e2_authority = CurrentManualAuthority(fresh)
        result = self.select(fresh, e2_authority)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.data['epoch'], 'epoch:2')
        self.assertIs(result.data['material_ref'], old_result.data['material_ref'])
        self.assertEqual(result.evidence_refs, old_result.evidence_refs)
        self.assertEqual(e2_authority.calls, 2)
        self.assertEqual(old_result.data['epoch'], 'epoch:1')
        self.assert_denied(self.select(selected, e2_authority))

    def test_old_success_cannot_be_resubmitted_as_new_epoch_selection(self):
        selected, secrets = self.sensitive_selection()
        old_result = self.select(selected, CurrentManualAuthority(selected))
        self.assertEqual(old_result.status, 'ok')
        fresh = replace(selected, epoch='epoch:2')
        authority = CurrentManualAuthority(fresh)
        service = ShareIntake(Mock(), b'fixture-only', 'https://download.example', Mock())
        # The available leaf and thin host entry accept ManualSelection only;
        # neither a stored result nor an epoch-restamped payload is a consent.
        restamped = replace(old_result, data={**old_result.data, 'epoch': fresh.epoch})
        for entry in (select_manual_evidence, service.manual_selection):
            for payload in (old_result, old_result.data, old_result.to_dict(),
                            restamped, restamped.data, restamped.to_dict()):
                with self.subTest(entry=entry.__name__, payload_type=type(payload).__name__):
                    self.assert_sensitive_denied(lambda: entry(payload, authority=authority), secrets)
        self.assertEqual(authority.calls, 0)
        self.assertEqual(old_result.data['epoch'], 'epoch:1')
        self.assertEqual(service.manual_selection(fresh, authority=authority).status, 'ok')

    def test_authority_exception_and_truthy_non_boolean_fail_closed(self):
        for value in (1, 'yes', {'allowed': True}, None):
            with self.subTest(value=value):
                self.assert_denied(self.select(authority=Mock(check_manual=Mock(return_value=value))))
        for error in (EOFError(), PermissionError(), OSError(), RuntimeError()):
            self.authority.exception = error
            self.assert_denied(self.select())

    def test_no_untyped_dict_evidence_or_empty_selection(self):
        for items in ((), (self.item.to_dict(),), [self.item]):
            selected = replace(self.selection, evidence_items=items)
            self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))
        self.assert_denied(self.select(vars(self.selection), Mock(check_manual=Mock(return_value=True))))
        selected = replace(self.selection, material_ref=self.material.to_dict())
        self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))

    def test_wrong_evidence_provenance_cannot_be_laundered_by_same_hash(self):
        for material in (replace(self.material, revision='other'),
                replace(self.material, source_ref={'source': 'fixture', 'source_id': True}),
                replace(self.material, blob_ref='blob:other'),
                replace(self.material, locators=())):
            selected = replace(self.selection, evidence_items=(replace(self.item, material_ref=material),))
            self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))

    def test_material_subclass_cannot_mask_a_different_revision(self):
        original = self.material
        class AliasedMaterial(MaterialRef):
            def to_dict(self):
                return original.to_dict()
        disguised = AliasedMaterial(**(original.to_dict() | {'revision': 'different-revision'}))
        selected = replace(self.selection, evidence_items=(replace(self.item, material_ref=disguised),))
        self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))

    def test_original_kind_missing_derivation_and_duplicate_item_ids_are_refused(self):
        for items in ((replace(self.item, evidence_kind='original'),),
                      (replace(self.item, derivation_refs=()),), (self.item, self.item)):
            selected = replace(self.selection, evidence_items=items)
            self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))
        snapshot = replace(self.material, kind='web_snapshot')
        selected = replace(self.selection, material_ref=snapshot,
            evidence_items=(replace(self.item, material_ref=snapshot),))
        self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))

    def test_changed_excerpt_locator_or_derivation_requires_fresh_selection_binding(self):
        for item in (replace(self.item, excerpt='Changed text'),
                     replace(self.item, locator={'kind': 'page', 'page': 3}),
                     replace(self.item, derivation_refs=('other-job',))):
            self.assert_denied(self.select(replace(self.selection, evidence_items=(item,))))

    def test_non_ok_producer_status_is_never_promoted_or_released(self):
        for status in ('partial', 'unknown', 'failed', 'unavailable', 'needs_authorization', 'running', 'empty', 'bogus'):
            selected = replace(self.selection, evidence_status=status)
            self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))

    def test_invalid_bindings_and_read_import_publish_operations_are_not_accepted(self):
        for name in ('owner', 'task', 'selector', 'epoch', 'selection_revision'):
            for value in ('', ' ', None, 1, True):
                selected = replace(self.selection, **{name: value})
                self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))
        for operation in ('read', 'import_student_manual', 'publish_manual', 'send'):
            selected = replace(self.selection, operation=operation)
            self.assert_denied(self.select(selected, Mock(check_manual=Mock(return_value=True))))

    def test_service_is_thin_and_has_no_read_write_model_delivery_or_cache_effect(self):
        store, core, chat, lark, fetch, link = (Mock() for _ in range(6))
        service = ShareIntake(store, b'fixture-only', 'https://download.example', core,
            chat=chat, channels={'secretary': (lark, 'fixture-chat')}, fetch=fetch, link_host=link)
        result = service.manual_selection(self.selection, authority=self.authority)
        self.assertEqual(result.status, 'ok')
        self.assert_denied(service.manual_selection(self.selection))
        for dependency in (store, core, chat, lark, fetch, link):
            self.assertEqual(dependency.mock_calls, [])

    def test_real_native_parser_items_flow_through_thin_consumer_fixture(self):
        import hashlib
        with tempfile.TemporaryDirectory(prefix='b10-native-') as tmp:
            root = Path(tmp).resolve()
            raw = b'Exact selected text.\n\nAnother paragraph.'
            digest = hashlib.sha256(raw).hexdigest()
            material = replace(self.material, mime='text/plain', original_name='original.txt',
                sha256=digest, blob_ref=digest, locators=(),
                source_ref={**self.material.source_ref, 'access': 'public'})
            (root / digest).write_bytes(raw)
            binding = HostBinding('owner:1', 'task:1', 'selection:1')
            producer = NativeDocumentDeriver(root, binding, 'fixture-chat').derive(material,
                ('document',), opaque_ref='fixture-original', binding=binding, authorize=lambda: True)
            self.assertEqual(producer.status, 'ok')
            selected = replace(self.selection, material_ref=material, evidence_status=producer.status,
                evidence_items=tuple(EvidenceItem.from_dict(item) for item in producer.to_dict()['data']['items']))
            service = ShareIntake(Mock(), b'fixture-only', 'https://download.example', Mock())
            result = service.manual_selection(selected, authority=CurrentManualAuthority(selected))
            self.assertEqual(result.status, 'ok')
            self.assertEqual(result.to_dict()['data']['evidence_items'], producer.to_dict()['data']['items'])


if __name__ == '__main__':
    unittest.main()
