"""The same synthetic JSON cases drive both protocol consumers."""
import copy
import importlib
import json
from pathlib import Path
import unittest

FIXTURES = Path(__file__).resolve().parents[3] / 'attendance/moodle/fixtures/contracts'


class ContractTests(unittest.TestCase):
    pass


def fixture_test(item, accepted, version):
    def check(self):
        contract = importlib.import_module('adapters.moodle_gateway.contract')
        self.assertEqual(contract.PROTOCOL_VERSION, version)
        original = copy.deepcopy(item['payload'])
        if accepted:
            value = contract.validate_contract(item['type'], item['payload'])
            self.assertEqual(value, original, 'explicit nulls and fields round-trip')
            value['__mutated'] = True
            self.assertEqual(item['payload'], original)
            if item['type'] == 'EvidenceRef':
                from adapters.capability_contracts import MaterialRef
                material = contract.to_material_ref(item['payload'])
                self.assertIsInstance(material, MaterialRef)
                self.assertEqual(material.source_ref, original['source_ref'])
                self.assertEqual(material.revision, original['revision'])
                self.assertEqual(material.original_name, original['original_name'])
                self.assertEqual(material.to_dict(), {key: original[key] for key in (
                    'source_ref', 'revision', 'sha256', 'mime', 'original_name',
                    'blob_ref', 'fetched_at', 'locators', 'kind')})
            if item['type'] == 'GatewayResult':
                from adapters.capability_contracts import CapabilityResult, to_core_semantics
                result = contract.to_capability_result(item['payload'])
                self.assertIsInstance(result, CapabilityResult)
                # The shared legacy fixture's generic denied has no observed
                # permission cause; R5 no longer treats it as authorization.
                expected = 'unavailable' if original['outcome'] == 'denied' and original['error']['code'] == 'denied' else item['expected_status']
                if original['outcome'] == 'partial':
                    expected = 'partial'  # Native capability outcome; Core public status stays unknown.
                self.assertEqual(result.status, expected)
                self.assertEqual(result.to_dict()['gaps'], original['coverage_gaps'])
                self.assertEqual(result.to_dict()['evidence_refs'], original['evidence'])
                self.assertEqual(result.to_dict()['data'], None if original['outcome'] == 'empty' else original,
                                 'preserve metadata except genuinely empty F0 data')
                projected = to_core_semantics(result)
                if original['outcome'] == 'partial':
                    self.assertEqual(projected['status'], 'unknown')
                if original['outcome'] in ('login_required', 'denied', 'unavailable'):
                    self.assertEqual(projected['status'], 'unavailable')
        else:
            with self.assertRaises(contract.ContractError):
                contract.validate_contract(item['type'], item['payload'])
        self.assertEqual(item['payload'], original)
    return check


for group, accepted in [('valid', True), ('invalid', False)]:
    fixture = json.loads((FIXTURES / (group + '.json')).read_text())
    if not fixture['cases']:
        raise AssertionError('fixtures must not be empty')
    for index, item in enumerate(fixture['cases']):
        setattr(ContractTests, f'test_{group}_{index:03d}_{item["name"].replace("-", "_")}',
                fixture_test(item, accepted, fixture['protocol_version']))
