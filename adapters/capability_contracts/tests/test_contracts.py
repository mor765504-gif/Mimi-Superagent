import copy
import dataclasses
import json
from pathlib import Path
import unittest

from adapters.capability_contracts import (
    PROTOCOL_VERSION, ContractError, MaterialRef, EvidenceItem, EvidencePack,
    CapabilityResult, ProviderJob, SourceProfile, MemoryProjection, EngineeringRole,
    may_resubmit, strip_model_supplied_bindings, resolve_role,
    moodle_evidence_ref_to_material_ref, material_ref_to_moodle_evidence_ref,
    to_core_semantics,
)
from assisthub_core import contracts as core
from assisthub_core.core_protocol import make_response

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
TYPES = {t.__name__: t for t in (MaterialRef, EvidenceItem, EvidencePack,
         CapabilityResult, ProviderJob, SourceProfile, MemoryProjection, EngineeringRole)}


def samples():
    return json.loads((FIXTURES / 'valid.json').read_text())['samples']


class ContractsTests(unittest.TestCase):
    def test_valid_json_roundtrip_all_types(self):
        fixture = json.loads((FIXTURES / 'valid.json').read_text())
        self.assertEqual(fixture['protocol_version'], PROTOCOL_VERSION)
        self.assertEqual(set(fixture['samples']), set(TYPES))
        for name, payload in fixture['samples'].items():
            with self.subTest(name=name):
                obj = TYPES[name].from_dict(payload)
                obj.validate()
                self.assertEqual(obj.to_dict(), payload)
                self.assertEqual(json.loads(json.dumps(obj.to_dict())), payload)
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(obj, next(iter(payload)), None)

    def test_missing_fields_rejected_for_every_type(self):
        for name, payload in samples().items():
            for field in payload:
                with self.subTest(name=name, field=field):
                    bad = copy.deepcopy(payload)
                    del bad[field]
                    with self.assertRaises(ContractError):
                        TYPES[name].from_dict(bad)

    def test_invalid_json_cases(self):
        fixture = json.loads((FIXTURES / 'invalid.json').read_text())
        for case in fixture['cases']:
            with self.subTest(case=case['name']):
                if case['operation'] == 'parse':
                    with self.assertRaises(ContractError):
                        TYPES[case['type']].from_dict(case['payload'])
                elif case['operation'] == 'moodle':
                    with self.assertRaises(ContractError):
                        moodle_evidence_ref_to_material_ref(case['payload'])
                elif case['operation'] == 'resubmit':
                    job = ProviderJob.from_dict(case['payload'])
                    self.assertFalse(may_resubmit(job))
                elif case['operation'] == 'strip':
                    self.assertEqual(strip_model_supplied_bindings(case['payload']), case['expected'])
                else:
                    self.fail('unhandled fixture operation')

    def test_enum_exhaustiveness_and_core_boundary(self):
        mapping = {'ok': 'ok', 'partial': 'unknown', 'empty': 'empty',
                   'unavailable': 'unavailable', 'needs_authorization': 'unavailable',
                   'running': 'unknown', 'failed': 'unavailable', 'unknown': 'unknown'}
        for status, expected in mapping.items():
            payload = samples()['CapabilityResult']
            payload.update(status=status, data=None if status == 'empty' else {'value': 7},
                           gaps=['unread'] if status == 'partial' else [],
                           job_ref='job-synthetic' if status == 'running' else None)
            result = CapabilityResult.from_dict(payload)
            projected = to_core_semantics(result)
            self.assertEqual(projected['capability_outcome'], status)
            self.assertEqual(projected['status'], expected)
            self.assertEqual(projected['evidence'], payload['evidence_refs'])
            self.assertEqual(projected['pending_count'], int(status == 'running'))
            envelope = core.make_tool_response('get_evidence', as_of='2026-01-02T00:00:00Z', **projected)
            core.validate_tool_response(envelope)
            self.assertEqual(envelope['contract_version'], '1.1')
            response = make_response('synthetic-request', result=envelope)
            self.assertTrue(response['ok'])
            self.assertEqual(response['result']['status'], expected)
            if expected == 'unavailable':
                self.assertIsNone(projected['data'])
                self.assertEqual(projected['error']['code'], status)
            else:
                self.assertEqual(projected['data']['capability_result'], payload)

    def test_job_resubmission_never_retries_uncertain_send(self):
        self.assertTrue(may_resubmit(None))
        for state in ('accepted', 'running', 'succeeded', 'failed', 'cancelled', 'unknown'):
            payload = samples()['ProviderJob']
            payload['state'] = state
            self.assertEqual(may_resubmit(ProviderJob.from_dict(payload)), state == 'failed')

    def test_nullable_times_never_fill_each_other(self):
        payload = samples()['EvidenceItem']
        payload.update(published_at=None, effective_at=None, locator=None)
        obj = EvidenceItem.from_dict(payload)
        self.assertIsNone(obj.published_at)
        self.assertIsNone(obj.effective_at)
        self.assertIsNone(obj.locator)
        self.assertEqual(obj.retrieved_at, payload['retrieved_at'])

    def test_declared_locator_shapes(self):
        valid = [{'kind': 'page', 'page': 2}, {'kind': 'paragraph', 'paragraph': 1},
                 {'kind': 'time_range', 'start_s': 0, 'end_s': 3.5},
                 {'kind': 'bbox', 'x': 0, 'y': 1, 'width': 20, 'height': 10},
                 {'kind': 'table_cell', 'table': 1, 'row': 2, 'column': 3},
                 {'kind': 'dom_path', 'path': 'main > table'}]
        for locator in valid:
            payload = samples()['EvidenceItem']
            payload['locator'] = locator
            self.assertEqual(EvidenceItem.from_dict(payload).to_dict()['locator'], locator)

    def test_all_evidence_kinds_remain_distinct(self):
        for kind in ('original', 'web_snapshot', 'transcript_raw', 'transcript_clean',
                     'translation', 'summary', 'ocr', 'derived'):
            payload = samples()['EvidenceItem']
            payload['evidence_kind'] = kind
            if kind == 'web_snapshot':
                payload['material_ref']['kind'] = 'web_snapshot'
            self.assertEqual(EvidenceItem.from_dict(payload).evidence_kind, kind)

    def test_model_bindings_strip_recursively_without_mutation(self):
        payload = {'owner': 'other', 'data': {'task_ref': 'other-task', 'text': 'safe',
                   'list': [{'owner_ref': 'other', 'chat_id': 'elsewhere',
                             'credential_ref': 'secret', 'budget': 99}]}}
        saved = copy.deepcopy(payload)
        self.assertEqual(strip_model_supplied_bindings(payload), {'data': {'text': 'safe', 'list': [{}]}})
        self.assertEqual(payload, saved)
        with self.assertRaises(ContractError):
            MemoryProjection.from_model_dict(samples()['MemoryProjection'])
        clean = MemoryProjection.from_model_dict(samples()['MemoryProjection'],
                                                 host_bindings={'owner_ref': 'host-owner'})
        self.assertEqual(clean.owner_ref, 'host-owner')

    def test_nested_values_are_immutable_and_detached(self):
        payload = samples()['CapabilityResult']
        payload['data'] = {'values': [1]}
        obj = CapabilityResult.from_dict(payload)
        payload['data']['values'].append(2)
        self.assertEqual(obj.to_dict()['data'], {'values': [1]})
        with self.assertRaises(TypeError):
            obj.data['values'] = []

    def test_moodle_common_subset_roundtrip_no_new_identity(self):
        fixture = json.loads((FIXTURES / 'moodle.json').read_text())
        for evidence in fixture['valid']:
            material = moodle_evidence_ref_to_material_ref(evidence)
            self.assertEqual(material.to_dict()['source_ref'], evidence['source_ref'])
            self.assertEqual(material.kind, evidence['kind'])
            projected = material_ref_to_moodle_evidence_ref(material)
            expected = {key: evidence[key] for key in samples()['MaterialRef']}
            self.assertEqual(projected, expected)
            self.assertEqual(moodle_evidence_ref_to_material_ref(projected), material)
        self.assertEqual(fixture['valid'][1]['kind'], 'web_snapshot')

    def test_roles_do_not_fallback_to_available_other_model(self):
        payload = samples()['EngineeringRole']
        target = EngineeringRole.from_dict({**payload, 'available': False})
        alternative = EngineeringRole.from_dict({**payload, 'role': 'other', 'model_id': 'other-model'})
        for wanted, roles in [('builder', [target, alternative]), ('missing', [alternative])]:
            result = resolve_role(roles, wanted)
            self.assertEqual(result.status, 'unavailable')
            self.assertIsNone(result.data)
        unknown = EngineeringRole.from_dict({**payload, 'available': None})
        self.assertEqual(resolve_role([unknown, alternative], 'builder').status, 'unavailable')
        self.assertEqual(resolve_role([alternative], 'other').data['model_id'], 'other-model')
        unverified = EngineeringRole.from_dict({**payload, 'verified_at': None})
        self.assertEqual(resolve_role([unverified], 'builder').status, 'unavailable')
        with self.assertRaises(ContractError):
            resolve_role([alternative, alternative], 'other')

    def test_original_snapshot_cross_label_rejected(self):
        for evidence_kind, material_kind in [('original', 'web_snapshot'),
                                              ('web_snapshot', 'original')]:
            payload = samples()['EvidenceItem']
            payload['evidence_kind'] = evidence_kind
            payload['material_ref']['kind'] = material_kind
            with self.assertRaises(ContractError):
                EvidenceItem.from_dict(payload)

    def test_wrong_json_shapes_and_nonfinite_numbers_rejected(self):
        for name, payload in samples().items():
            for field in payload:
                for wrong in (42, {'wrong': []}, [False]):
                    if field == 'source_ref' and isinstance(wrong, dict):
                        continue  # Non-Moodle providers may use their own source identity shape.
                    if field in ('data', 'facts', 'conflicts', 'missing_items', 'gaps'):
                        continue  # These are deliberately opaque JSON/arrays.
                    changed = copy.deepcopy(payload)
                    changed[field] = wrong
                    with self.subTest(name=name, field=field, wrong=wrong):
                        with self.assertRaises(ContractError):
                            TYPES[name].from_dict(changed)
        with self.assertRaises(ContractError):
            CapabilityResult.from_dict({**samples()['CapabilityResult'], 'data': float('nan')})
        with self.assertRaises(ContractError):
            MaterialRef.from_dict({1: 'nonstring-key'})

    def test_direct_construction_validates_and_empty_remains_empty(self):
        with self.assertRaises(ContractError):
            CapabilityResult('ok', None, (), ('missing',), (), None)
        for data in (None, [], {}):
            payload = {**samples()['CapabilityResult'], 'status': 'empty', 'data': data}
            self.assertEqual(CapabilityResult.from_dict(payload).to_dict()['data'], data)
        payload = samples()['ProviderJob']
        payload['provider_job_id'] = None
        job = ProviderJob.from_dict(payload)
        self.assertFalse(may_resubmit(job))

    def test_unknown_fields_and_blank_unknowns_fail(self):
        for name, payload in samples().items():
            with self.subTest(name=name):
                with self.assertRaises(ContractError):
                    TYPES[name].from_dict({**payload, 'unexpected': 1})
        payload = samples()['MaterialRef']
        with self.assertRaises(ContractError):
            MaterialRef.from_dict({**payload, 'original_name': ''})
        with self.assertRaises(ContractError):
            CapabilityResult.from_dict({**samples()['CapabilityResult'], 'status': 'success'})


if __name__ == '__main__':
    unittest.main()
