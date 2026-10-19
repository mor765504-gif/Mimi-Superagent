"""Finite declarations are references, never runtime or restore authority."""
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path('/tmp/ah-qle-erec9/absent-install')


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.desired = json.loads((Path(__file__).resolve().parents[2]/'mimi.example.json').read_text())

    def describe(self, **kwargs):
        from deploy.mimi_cli.capabilities import capability_state_list
        return capability_state_list(ROOT, self.desired, **kwargs)

    def test_finite_declarations_core_bytes_only_ready(self):
        rows = self.describe()
        self.assertIsInstance(rows, tuple)
        self.assertEqual([r['capability'] for r in rows], ['Core','Lark','Google','Memory','Search','Student','Intake'])
        self.assertEqual(rows[0]['declaration_status'], 'ready')
        self.assertEqual(rows[0]['snapshot_scope'], 'core_only')
        for row in rows:
            self.assertEqual(row['activation_status'], 'blocked')
            self.assertFalse(row['full_ready'])
        self.assertTrue(all(r['declaration_status']=='blocked' for r in rows[1:]))

    def test_explicit_enablement_and_unknown_pack_never_aliases(self):
        self.desired['lark'] = {'enabled':True,'credential_ref':{'file':'/never-read/key','key':'key'}}
        self.desired['google_accounts'] = [{'id':'test','credential_ref':{'file':'/never-read/google','key':'key'},
                                         'metadata_ref':'/never-read/meta','required_scopes':['test']}]
        self.desired['search_backend'] = 'explicit-provider'
        self.desired['packs'] = ['student','invented']
        rows = {r['capability']:r for r in self.describe()}
        for name in ('Lark','Google','Memory','Search'):
            self.assertTrue(rows[name]['enabled'])
            self.assertEqual(rows[name]['declaration_status'],'blocked')
        for name in ('Student','Intake'):
            self.assertIsNone(rows[name]['enabled'])
            self.assertIn('unknown_pack:student', rows[name]['blockers'])
            self.assertIn('unknown_pack:invented', rows[name]['blockers'])

    def test_pure_no_path_or_environment_discovery_or_input_mutation(self):
        desired = copy.deepcopy(self.desired)
        with patch.dict(os.environ, {'ASSISTHUB_MULTIMODAL_HOST':'/private/never-read'}), \
                patch.object(Path,'stat',side_effect=AssertionError('filesystem discovery')), \
                patch('builtins.open',side_effect=AssertionError('file read')):
            self.describe(declared_paths={'multimodal_root':'/nonexistent/materials'})
        self.assertEqual(self.desired, desired)

    def test_declared_path_references_do_not_enable_or_authorize(self):
        rows = {r['capability']:r for r in self.describe(declared_paths={'lark_state':'/not-present/state.json'})}
        self.assertFalse(rows['Lark']['enabled'])
        self.assertEqual(rows['Lark']['declaration_status'],'blocked')
        self.assertIn('/not-present/state.json',rows['Lark']['state_paths'])
        self.assertIn('current_host_authority_unverified',rows['Lark']['blockers'])

    def test_unknown_reference_fields_and_unsafe_lexical_paths_refuse(self):
        for refs in ({'authority':lambda:True},{'lark_state':'relative'}, {'lark_state':'/tmp/../secret'}):
            with self.subTest(refs=refs),self.assertRaises(ValueError):
                self.describe(declared_paths=refs)

    def test_desired_validation_is_existing_strict_contract(self):
        self.desired['recovery_authorized'] = True
        with self.assertRaises(ValueError):
            self.describe()

    def test_declared_ingest_spool_cannot_claim_complete_core_closure(self):
        core=self.describe(declared_paths={'ingest_spool':'/explicit/spool'})[0]
        self.assertEqual(core['declaration_status'],'blocked')
        self.assertIn('ingest_spool_writer_contract_missing',core['blockers'])

    def test_enabled_lark_declares_bounded_snapshot_not_runtime_or_effect_authority(self):
        self.desired['lark']={'enabled':True,'credential_ref':{'file':'/unread/current','key':'key'}}
        rows={r['capability']:r for r in self.describe(declared_paths={'lark_state':'/explicit/state.json'})}
        self.assertEqual(rows['Lark']['snapshot_scope'],'core_lark')
        self.assertEqual(rows['Lark']['declaration_status'],'ready')
        self.assertTrue(rows['Lark']['current_authority_required'])
        self.assertEqual(rows['Lark']['activation_status'],'blocked');self.assertFalse(rows['Lark']['full_ready'])
        for name in ('Google','Memory','Search','Student','Intake'):
            self.assertEqual(rows[name]['declaration_status'],'blocked')


    def test_composition_missing_dependency_is_structured_without_narrow_fallback(self):
        import builtins
        from deploy.mimi_cli.capabilities import recovery_operation
        actual = builtins.__import__
        def missing(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 1 and 'recovery' in fromlist:
                raise ImportError('private host values must stay private')
            return actual(name, globals, locals, fromlist, level)
        with patch('builtins.__import__', side_effect=missing):
            for operation in ('backup', 'restore', 'verify'):
                result = recovery_operation(operation)
                self.assertEqual(result['reason'], 'full_recovery_port_unavailable')
                self.assertNotIn('private host', json.dumps(result))

    def test_composition_requires_callable_trio_and_exact_coverage(self):
        from deploy.mimi_cli.capabilities import RecoveryOperations, recovery_operation, coverage_evidence
        for operations in (object(), RecoveryOperations(lambda: {}, None, lambda: {})):
            result = recovery_operation('backup', operations=operations)
            self.assertEqual(result['reason'], 'full_recovery_operations_invalid')
        from deploy.mimi_cli.tests.test_b15_composition import evidence
        for name in ('Core','Lark','Google','Memory','Search','Student','Intake'):
            value = evidence(); value['capabilities'].pop(name)
            with self.assertRaisesRegex(ValueError, 'full_capability_coverage_required'):
                coverage_evidence(value)
        value = evidence(); value['capabilities']['mail'] = value['capabilities'].pop('Core')
        with self.assertRaisesRegex(ValueError, 'full_capability_coverage_required'):
            coverage_evidence(value)
