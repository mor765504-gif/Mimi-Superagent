import importlib.util
from pathlib import Path
import tempfile
import unittest
import sys
import json

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path.insert(0, str(I0))
sys.path.insert(0, str(ROOT))
from server.features.org_formal.registry import RegistryReader

class RegistryTest(unittest.TestCase):
    def test_shared_fixture_uses_the_same_real_reader_and_contract(self):
        root=ROOT/'tests/features/org_formal/fixtures'
        actual=RegistryReader(root/'seats.yaml',source_kind='fixture',source_id='u15-shared-fixture').read()
        shared=json.loads((root/'seats.v1.json').read_text())
        self.assertEqual(actual['version'],shared['version'])
        self.assertEqual(actual['seats'],shared['seats'])
        self.assertEqual(actual['source']['kind'],'fixture')
        self.assertEqual(actual['contract_version'],'seats.v1')
        self.assertEqual({seat['status'] for seat in actual['seats']},{'active','paused','archived'})

    def test_real_file_changes_are_read_back(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'seats.yaml'
            path.write_text('seats:\n  - id: stable-a\n    name: 同名\n    layer: middle\n    parent: null\n    status: active\n')
            reader = RegistryReader(path, source_kind='registry', source_id='isolated-registry')
            first = reader.read()
            self.assertEqual(first['seats'][0]['seat_id'], 'stable-a')
            path.write_text('seats:\n  - id: stable-a\n    name: 改名\n    layer: middle\n    parent: null\n    status: paused\n  - id: stable-b\n    name: 同名\n    layer: core\n    parent: stable-a\n    status: active\n')
            second = reader.read()
            self.assertNotEqual(first['version'], second['version'])
            self.assertEqual([s['seat_id'] for s in second['seats']], ['stable-a', 'stable-b'])
            self.assertEqual(second['seats'][0]['status'], 'paused')

if __name__ == '__main__':
    unittest.main()
