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


class Seam04CatalogAndAuthTests(unittest.TestCase):
    def test_only_cn_and_global_presets_supported(self):
        from deploy.mimi_cli.capabilities import CATALOG_PRESETS, build_capability_catalog
        self.assertEqual(CATALOG_PRESETS, ('cn', 'global'))
        cn = build_capability_catalog('cn')
        gl = build_capability_catalog('global')
        self.assertTrue(cn and gl)
        self.assertTrue(all(item['preset'] in ('cn', 'both') for item in cn))
        self.assertTrue(all(item['preset'] in ('global', 'both') for item in gl))
        for bad in ('eu', 'domestic', '', None):
            with self.assertRaises(ValueError):
                build_capability_catalog(bad)

    def test_cn_preset_prioritizes_tencent_with_selectable_alternatives(self):
        from deploy.mimi_cli.capabilities import build_capability_catalog
        cn = build_capability_catalog('cn')
        ids = [item['id'] for item in cn]
        self.assertLess(ids.index('wecom'), ids.index('feishu'))
        self.assertLess(ids.index('tencent_docs'), ids.index('feishu'))
        by_id = {item['id']: item for item in cn}
        self.assertIn('feishu', by_id['wecom']['alternatives'])
        self.assertIn('wecom', by_id['feishu']['alternatives'])

    def test_unverified_providers_never_official_verified_or_ready(self):
        from deploy.mimi_cli.capabilities import build_capability_catalog, validate_catalog_entry
        cn = build_capability_catalog('cn', auth_statuses={'wecom': {'state': 'AUTHORIZED'}})
        for item in cn:
            self.assertFalse(item['official_mcp_verified'])
            self.assertEqual(item['availability'], 'UNVERIFIED')

        # Even if custom static entry claims official_mcp_verified=True without runtime verification, it stays UNVERIFIED
        custom = [{
            'id': 'custom_mcp', 'name': 'Custom', 'category': 'tools', 'preset': 'cn',
            'official_mcp_verified': True, 'priority_rank': 1, 'alternatives': [],
            'auth_mode': 'oauth', 'shared_auth_provider': None,
            'enabled': True, 'availability': 'UNVERIFIED',
        }]
        res = build_capability_catalog('cn', custom_entries=custom, auth_statuses={'custom_mcp': {'state': 'AUTHORIZED'}})
        self.assertFalse(res[0]['official_mcp_verified'])
        self.assertEqual(res[0]['availability'], 'UNVERIFIED')

        with self.assertRaisesRegex(ValueError, 'unverified_provider_cannot_be_ready'):
            validate_catalog_entry({
                'id': 'bad', 'name': 'Bad', 'category': 'tools', 'preset': 'global',
                'official_mcp_verified': False, 'priority_rank': 1, 'alternatives': [],
                'auth_mode': 'api_key', 'shared_auth_provider': None,
                'enabled': True, 'availability': 'READY',
            })

    def test_verified_provider_transitions_auth_required_to_ready_and_disabled(self):
        from deploy.mimi_cli.capabilities import build_capability_catalog
        res_auth_req = build_capability_catalog(
            'global',
            runtime_verifications={'gmail': True},
            auth_statuses={'gmail': {'state': 'AUTH_REQUIRED'}},
        )
        gmail_req = next(x for x in res_auth_req if x['id'] == 'gmail')
        self.assertTrue(gmail_req['official_mcp_verified'])
        self.assertEqual(gmail_req['availability'], 'AUTH_REQUIRED')

        res_ready = build_capability_catalog(
            'global',
            runtime_verifications={'gmail': True},
            auth_statuses={'gmail': {'state': 'AUTHORIZED'}},
        )
        gmail_ready = next(x for x in res_ready if x['id'] == 'gmail')
        self.assertEqual(gmail_ready['availability'], 'READY')

        res_disabled = build_capability_catalog(
            'global',
            runtime_verifications={'gmail': True},
            auth_statuses={'gmail': {'state': 'AUTHORIZED'}},
            disabled_ids={'gmail'},
        )
        gmail_dis = next(x for x in res_disabled if x['id'] == 'gmail')
        self.assertFalse(gmail_dis['enabled'])
        self.assertEqual(gmail_dis['availability'], 'DISABLED')

    def test_get_connection_status_states_manual_fallback_and_official_auth_merge(self):
        from deploy.mimi_cli.capabilities import get_connection_status
        from adapters.ui26_connections import merge_provider_auth, revoke_provider_auth

        registry = {
            'gmail': {'state': 'AUTHORIZED', 'receipt_ref': 'rcpt-gmail-1', 'last_verified_at': 1700000000.0},
            'wecom': {'state': 'EXPIRED', 'receipt_ref': 'rcpt-wecom-1', 'last_verified_at': 1699999000.0},
            'feishu': {'state': 'UNCONFIGURED'},
        }
        # Unconfigured + manual fallback
        self.assertEqual(
            get_connection_status('github', registry=registry)['state'],
            'UNCONFIGURED',
        )
        self.assertIsNotNone(get_connection_status('github', registry=registry)['manual_fallback_url'])
        self.assertEqual(get_connection_status('wecom', registry=registry)['state'], 'EXPIRED')
        self.assertEqual(get_connection_status('gmail', registry=registry, disabled_ids={'gmail'})['state'], 'DISABLED')

        # Unofficial auth merge MUST be rejected
        with self.assertRaisesRegex(ValueError, 'shared_auth_not_officially_supported'):
            merge_provider_auth(
                registry,
                source_provider='gmail',
                target_provider='feishu',
                shared_provider='google',
                official_support=True,
            )
        with self.assertRaisesRegex(ValueError, 'shared_auth_not_officially_supported'):
            merge_provider_auth(
                registry,
                source_provider='gmail',
                target_provider='calendar',
                shared_provider='google',
                official_support=False,
            )

        # Official shared auth merge preserves separate per-consumer receipts
        merge_provider_auth(
            registry,
            source_provider='gmail',
            target_provider='calendar',
            shared_provider='google',
            official_support=True,
            consumer_receipt_ref='rcpt-calendar-2',
        )
        cal_status = get_connection_status('calendar', registry=registry, shared_auth_provider='google')
        gmail_status = get_connection_status('gmail', registry=registry, shared_auth_provider='google')
        self.assertEqual(cal_status['state'], 'AUTHORIZED')
        self.assertEqual(gmail_status['state'], 'AUTHORIZED')
        self.assertEqual(gmail_status['receipt_ref'], 'rcpt-gmail-1')
        self.assertEqual(cal_status['receipt_ref'], 'rcpt-calendar-2')
        self.assertNotEqual(gmail_status['receipt_ref'], cal_status['receipt_ref'])

        # Revocation handling preserves receipts and marks shared consumers REVOKED
        revoke_provider_auth(registry, 'gmail', shared_provider='google', revoke_shared=True)
        cal_revoked = get_connection_status('calendar', registry=registry, shared_auth_provider='google')
        gmail_revoked = get_connection_status('gmail', registry=registry, shared_auth_provider='google')
        self.assertEqual(gmail_revoked['state'], 'REVOKED')
        self.assertEqual(cal_revoked['state'], 'REVOKED')
        self.assertEqual(gmail_revoked['receipt_ref'], 'rcpt-gmail-1')
        self.assertEqual(cal_revoked['receipt_ref'], 'rcpt-calendar-2')
        self.assertIsNotNone(cal_revoked['manual_fallback_url'])
