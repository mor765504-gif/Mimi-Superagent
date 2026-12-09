"""Evidence reuse preserves its original baseline and checks the impact binding."""
from dataclasses import replace
import unittest

from engineering.parallel_control.contracts import EvidenceRecord
from engineering.parallel_control.evidence import ChangeSet, EnvironmentRef, ClockSample, can_reuse


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.record = EvidenceRecord(
            evidence_id='e1', producer='host-tests', candidate_sha='old-candidate',
            target_sha='old-target', environment_ref='python-3.11',
            dependency_digest='deps-v1', fixture_digest='fixture-v1',
            assertion_digest='assert-v1', command_ref='unit', observed_at=10., outcome='PASS')
        self.change = ChangeSet(changed_paths=('docs/guide.md',),
                                dependency_paths=('src/',), dependencies_known=True,
                                dependency_digest='deps-v1', fixture_digest='fixture-v1',
                                assertion_digest='assert-v1')
        self.env = EnvironmentRef(environment_ref='python-3.11')
        self.now = ClockSample(wall_time=20.)

    def test_root_scope_invalidates_reuse_in_both_directions(self):
        for changed, dependency in (('src/runtime.py', '.'), ('.', 'src'), ('.', '.')):
            with self.subTest(changed=changed, dependency=dependency):
                result = can_reuse(self.record, replace(self.change,
                    changed_paths=(changed,), dependency_paths=(dependency,)), self.env, self.now)
                self.assertFalse(result.reusable)
                self.assertTrue(result.required_validation)
                self.assertEqual(result.evidence_refs, ())
        self.assertEqual(self.record.evidence_id, 'e1')
        self.assertEqual(self.record.candidate_sha, 'old-candidate')

    def test_root_shared_and_interface_scopes_require_registration_and_counterpart(self):
        from engineering.parallel_control.contracts import CheckSpec, ImpactSpec
        from engineering.parallel_control.integration import Integration
        import sys
        checks = (CheckSpec(command_ref='unit', argv=(sys.executable, '-c', 'pass'), assertion_digest='a'),
                  CheckSpec(command_ref='smoke', argv=(sys.executable, '-c', 'pass'), assertion_digest='b', kind='smoke'))
        impact = ImpactSpec(write_set=('.',), checks=checks, environment_ref='fixture',
                            dependency_digest='d', fixture_digest='f', shared_paths=('.',), interface_paths=('.',))
        manager = object.__new__(Integration)
        self.assertEqual(manager._scope_reason(('src/runtime.py',), impact),
                         'shared schema/configuration change unregistered')
        registered = replace(impact, registered_shared_paths=('.',))
        self.assertEqual(manager._scope_reason(('src/runtime.py',), registered),
                         'interface counterpart smoke missing')
        self.assertIsNone(manager._scope_reason(('src/runtime.py',),
                          replace(registered, counterpart_smoke_refs=('smoke',))))
        self.assertIsNone(manager._scope_reason(('src-other/runtime.py',),
                          replace(impact, shared_paths=('src',), interface_paths=('src',))))

    def test_evidence_invalidation(self):
        decision = can_reuse(self.record, self.change, self.env, self.now)
        self.assertTrue(decision.reusable)
        self.assertEqual(decision.evidence_refs, ('e1',))
        self.assertEqual(self.record.candidate_sha, 'old-candidate')
        cases = [
            replace(self.change, changed_paths=('poetry.lock',)),
            replace(self.change, permissions_changed=True),
            replace(self.change, migrations_changed=True),
            replace(self.change, shared_config_changed=True),
            replace(self.change, assertion_digest='assert-v2'),
            replace(self.change, fixture_digest='fixture-v2'),
            replace(self.change, dependency_digest='deps-v2'),
            replace(self.change, dependencies_known=False),
            replace(self.change, changed_paths=('src/service.py',)),
        ]
        for change in cases:
            with self.subTest(change=change):
                result = can_reuse(self.record, change, self.env, self.now)
                self.assertFalse(result.reusable)
                self.assertTrue(result.required_validation)
                self.assertTrue(result.reason)
        self.assertFalse(can_reuse(self.record, self.change,
                                   replace(self.env, environment_ref='python-3.12'), self.now).reusable)

    def test_live_expiry_and_failed_evidence(self):
        live = replace(self.env, live=True)
        for expiry in (None, 19., 20.):
            with self.subTest(expiry=expiry):
                self.assertFalse(can_reuse(replace(self.record, valid_until=expiry),
                                          self.change, live, self.now).reusable)
        self.assertTrue(can_reuse(replace(self.record, valid_until=21.),
                                 self.change, live, self.now).reusable)
        self.assertFalse(can_reuse(replace(self.record, outcome='FAIL'),
                                  self.change, self.env, self.now).reusable)
        self.assertFalse(can_reuse(replace(self.record, valid_until=19.),
                                  self.change, self.env, self.now).reusable)

    def test_path_overlap_and_lockfiles(self):
        for path in ('src', 'src/a.py', 'nested/package-lock.json', 'Cargo.lock',
                     'uv.lock', 'requirements.txt', 'go.sum', 'pnpm-lock.yaml'):
            with self.subTest(path=path):
                self.assertFalse(can_reuse(self.record,
                    replace(self.change, changed_paths=(path,)), self.env, self.now).reusable)
        self.assertTrue(can_reuse(self.record,
            replace(self.change, changed_paths=('src-other/a.py',)), self.env, self.now).reusable)


if __name__ == '__main__':
    unittest.main()
