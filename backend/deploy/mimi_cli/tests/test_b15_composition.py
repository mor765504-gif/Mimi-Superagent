"""VN18-C0-043: real B14 functions with contract_only lifecycle ports.

These fixtures establish composition, not real seven-domain recovery authority.
"""
from contextlib import closing, contextmanager
from dataclasses import replace
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from deploy.mimi_cli.tests import test_update as update_fixture
from deploy.mimi_cli.tests import test_recovery as recovery_fixture
from deploy.mimi_cli import capabilities as caps, recovery, update as updater
from deploy.mimi_cli.install import install_fence, prepare_install


def evidence():
    return dict(version=caps.COVERAGE_CONTRACT, contract_only=True,
        capabilities={name: dict(owner='contract-owner:'+name,
            evidence='contract_only:explicit-fixture:'+name) for name in caps.FULL_DOMAINS})


def boundary_ports():
    """Preflight-only contract fakes; their paths are never opened by adapters."""
    ports = {name: recovery_fixture.RevertibleDomainContractFake(name,
        Path('/explicit/data')/name, Path('/explicit/control')/name,
        core_contract=recovery_fixture.ContractMemoryFake() if name == 'memory' else None)
        for name in caps.LIFECYCLE_DOMAINS}
    ports['mail'].ingress_fence = ports['spool'].ingress_fence = recovery_fixture.IngressContractFake()
    return ports


class CompositionTests(unittest.TestCase):
    setUp = update_fixture.UpdateTests.setUp
    cli = update_fixture.UpdateTests.cli
    process = update_fixture.UpdateTests.process
    owned_bytes = update_fixture.UpdateTests.owned_bytes

    @contextmanager
    def db(self):
        # sqlite3.Connection.__exit__ commits, but does not close its WAL writer.
        # This fixture exclusively owns an inactive synthetic source; close the
        # seeded connection under both real fences before any installed child.
        with install_fence(self.root), recovery._lock(self.root/'data/core.sqlite3.lock', 0o644):
            recovery._runtime_inactive(self.root)
            with closing(update_fixture.UpdateTests.db(self)) as conn:
                with conn:
                    yield conn
            self.assertFalse(any(Path(str(self.root/'data/core.sqlite3')+suffix).exists()
                                 for suffix in ('-wal', '-shm', '-journal')))

    def inputs(self):
        self.target = self.base/'restored'
        return dict(lifecycle_ports=recovery_fixture.FullRecoveryTests.ports(self),
                    composition_evidence=evidence())

    @contextmanager
    def bound(self):
        inputs = self.inputs()
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root, self.config, fence=fence, purpose='update')
            backed = caps.recovery_operation('backup', root=self.root, destination=self.backup,
                                            fence=fence, **inputs)
            self.assertEqual(backed['state'], 'backed_up_full', backed)
            binding = updater.bind_full_snapshot(stage, self.backup, fence=fence,
                operations=None, composition_evidence=evidence())
            yield stage, fence, binding

    def consume(self, stage, fence, binding, destination=None):
        return updater.consume_full_snapshot(stage, binding, destination or self.backup,
            fence=fence, operations=None, composition_evidence=evidence())

    def test_real_b14_snapshot_binding_manifest_metadata_and_health_gate(self):
        before, receipt = self.owned_bytes(), self.receipt.read_bytes()
        with patch.object(updater, '_snapshot_core', side_effect=AssertionError('core-only fallback')), \
                patch.object(updater, 'apply_install', side_effect=AssertionError('unsafe switch')):
            report = updater.update(self.root, self.config, self.backup, **self.inputs())
        self.assertEqual(report['reason'], 'declared_update_health_unavailable', report)
        self.assertFalse(report['switched'])
        backup = report['backup']
        manifest = json.loads((self.backup/'core/manifest.json').read_text())
        self.assertEqual(backup['schema'], manifest['schema_version'])
        self.assertEqual(backup['manifest_schema'], manifest['schema_version'])
        self.assertEqual(backup['contract'], manifest['contract_version'])
        self.assertEqual(backup['blob_count'], len(manifest['blobs']))
        self.assertEqual(backup['composition_evidence'], evidence())
        record = json.loads(Path(backup['host_binding']).read_text())
        self.assertEqual(record['prior_receipt_revision'], hashlib.sha256(receipt).hexdigest())
        self.assertEqual(record['root'], str(self.root))
        self.assertEqual(record['profile'], 'synthetic')
        self.assertEqual(record['fingerprint'], backup['fingerprint'])
        self.assertEqual(record['core_fingerprint'], recovery.verify_core_snapshot(self.backup/'core')['fingerprint'])
        self.assertEqual(record['coverage_contract'], caps.COVERAGE_CONTRACT)
        self.assertEqual(record['installed_bytes'], 'trusted_distribution_and_authenticated_receipt_reinstall')
        self.assertEqual(self.owned_bytes(), before)
        self.assertEqual(self.receipt.read_bytes(), receipt)
        self.assertEqual({p.name for p in self.backup.iterdir()}, {'core','domains','recovery.json'})

    def test_forged_root_profile_snapshot_receipt_fingerprint_and_contract_refuse(self):
        with self.bound() as (stage, fence, binding):
            raw = binding.path.read_bytes()
            changes = dict(root='/private/tmp/foreign', profile='foreign',
                snapshot=str(self.base/'foreign'), prior_receipt_revision='0'*64,
                fingerprint={}, core_fingerprint={}, coverage_contract='forged')
            for key, value in changes.items():
                with self.subTest(field=key):
                    record = json.loads(raw); record[key] = value
                    binding.path.write_text(json.dumps(record))
                    with self.assertRaisesRegex(ValueError, 'host_binding_revision_conflict'):
                        self.consume(stage, fence, binding)
                    forged = replace(binding, revision=hashlib.sha256(binding.path.read_bytes()).hexdigest())
                    with self.assertRaisesRegex(ValueError, 'host_binding_origin_mismatch'):
                        self.consume(stage, fence, forged)
            binding.path.write_bytes(raw)
            self.assertEqual(self.consume(stage, fence, binding)['state'], 'verified_full_snapshot')

    def test_stale_receipt_checked_before_binding_read_and_no_hash_backfill(self):
        with self.bound() as (stage, fence, binding):
            self.receipt.write_bytes(self.receipt.read_bytes()+b' ')
            with patch.object(updater, 'load_config', side_effect=AssertionError('binding read before receipt')):
                with self.assertRaisesRegex(ValueError, 'inventory_revision_conflict'):
                    self.consume(stage, fence, binding)
            with self.assertRaisesRegex(ValueError, 'inventory_revision_conflict'):
                updater.bind_full_snapshot(stage, self.base/'new', fence=fence,
                    operations=None, composition_evidence=evidence())

    def test_missing_prior_receipt_and_changed_installed_bytes_cannot_backfill(self):
        with install_fence(self.root) as fence:
            stage = prepare_install(self.root, self.config, fence=fence, purpose='update')
            stage.prior_inventory = None
            with self.assertRaisesRegex(ValueError, 'prior_authenticated_receipt_required'):
                updater.bind_full_snapshot(stage, self.backup, fence=fence,
                    operations=None, composition_evidence=evidence())
        with self.bound() as (stage, fence, binding):
            installed = self.root/'app/deploy/mimi_cli/capabilities.py'
            installed.write_bytes(installed.read_bytes()+b'\n# untrusted modification\n')
            with self.assertRaisesRegex(ValueError, 'owned_bytes_revision_conflict'):
                self.consume(stage, fence, binding)

    def test_wrong_stage_profile_and_released_fence_refuse(self):
        with self.bound() as (stage, fence, binding):
            stage.config = dict(stage.config, profile='foreign')
            with self.assertRaisesRegex(ValueError, 'install_inventory_profile_conflict'):
                self.consume(stage, fence, binding)
            stage.config = dict(stage.config, profile='synthetic')
            other = replace(stage)
            with self.assertRaisesRegex(ValueError, 'host_binding_origin_mismatch'):
                self.consume(other, fence, binding)
        with self.assertRaisesRegex(ValueError, 'active_install_fence_required'):
            self.consume(stage, fence, binding)

    def test_same_snapshot_core_subset_and_reverification_required(self):
        with self.bound() as (stage, fence, binding):
            actual = recovery.verify_full_snapshot(self.backup)
            wrong = copy.deepcopy(actual); wrong['fingerprint']['core/core.db'] = '0'*64
            ops = caps.RecoveryOperations(recovery.backup_full, recovery.restore_full_isolated,
                                          lambda path: wrong)
            with self.assertRaisesRegex(ValueError, 'full_core_snapshot_mismatch'):
                updater.consume_full_snapshot(stage, binding, self.backup, fence=fence,
                    operations=ops, composition_evidence=evidence())
            calls = 0
            def changing(path):
                nonlocal calls
                calls += 1
                return actual if calls == 1 else wrong
            ops = replace(ops, verify=changing)
            with self.assertRaisesRegex(ValueError, 'recovery_source_revision_conflict'):
                updater.consume_full_snapshot(stage, binding, self.backup, fence=fence,
                    operations=ops, composition_evidence=evidence())
            # Same-snapshot metadata cannot come from synthetic adapter additions.
            forged = dict(actual, core=dict(schema=999), inventory={'row_counts': 'not ownership'})
            ops = replace(ops, verify=lambda path: forged)
            result = updater.consume_full_snapshot(stage, binding, self.backup, fence=fence,
                operations=ops, composition_evidence=evidence())
            self.assertNotEqual(result['schema'], 999)
            (self.backup/'core/manifest.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'full_recovery_closure_unverified'):
                self.consume(stage, fence, binding)

    def test_missing_maps_aliases_fences_memory_and_coverage_refuse_before_operations(self):
        inputs = self.inputs()
        cases = []
        for domain in caps.LIFECYCLE_DOMAINS:
            ports = dict(inputs['lifecycle_ports']); ports.pop(domain)
            cases.append(dict(inputs, lifecycle_ports=ports))
        cases.append(dict(inputs, lifecycle_ports={name: object() for name in caps.FULL_DOMAINS}))
        ports = dict(inputs['lifecycle_ports']); ports['extra'] = object()
        cases.append(dict(inputs, lifecycle_ports=ports))
        for field in ('capabilities', 'version'):
            bad = evidence(); bad.pop(field)
            cases.append(dict(inputs, composition_evidence=bad))
        bad = evidence(); bad['capabilities']['Student']['evidence'] = ''
        cases.append(dict(inputs, composition_evidence=bad))
        with patch.object(recovery, 'backup_full', side_effect=AssertionError('must validate first')):
            for case in cases:
                result = caps.recovery_operation('backup', root=self.root, destination=self.backup, **case)
                self.assertEqual(result['state'], 'blocked', result)
            ports = inputs['lifecycle_ports']
            ports['memory'].core_contract = None
            self.assertIn('memory', caps.recovery_operation('backup', **inputs)['domain_blockers'])
            ports['mail'].ingress_fence = recovery_fixture.IngressContractFake()
            result = caps.recovery_operation('backup', **inputs)
            self.assertIn('mail', result['domain_blockers'])
        self.assertFalse(self.backup.exists())

    def test_guarded_restore_preserves_report_and_offline_cli_never_calls_it(self):
        inputs = self.inputs()
        report = dict(state='restored_full_local', scope='full', full_ready=False,
            runtime_activated=False, activation_status='blocked', blockers=['retained'],
            domain_blockers={}, readback={'mail': 'retained'}, contract_only=True)
        ops = caps.RecoveryOperations(recovery.backup_full, lambda *a, **kw: report,
                                      recovery.verify_full_snapshot)
        result = caps.recovery_operation('restore', operations=ops, snapshot_dir=self.backup,
            target_root=self.target, **inputs)
        for key, value in report.items():
            self.assertEqual(result[key], value)
        self.assertTrue(caps.full_operation_succeeded(result, 'restore'))
        forged = dict(report, full_ready=True, activation_status='ready_for_host')
        denied = caps.recovery_operation('restore', operations=replace(ops, restore=lambda *a,**kw: forged),
            snapshot_dir=self.backup, target_root=self.target, **inputs)
        self.assertEqual(denied['reason'], 'full_recovery_closure_unverified')
        from deploy.mimi_cli import __main__ as cli
        with patch.object(recovery, 'restore_full_isolated', side_effect=AssertionError('guarded is not offline')), \
                patch('builtins.print') as output:
            code = cli.main(['restore','--full','--offline','--snapshot',str(self.backup),
                             '--target',str(self.target)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.call_args.args[0])['reason'], 'offline_restore_unavailable')

    def test_installed_real_b14_callable_composition_smoke_contract_only(self):
        # Explicit fixture script only: all product imports resolve from installed app.
        script = r'''
from contextlib import closing
import json, os, runpy, sqlite3
from pathlib import Path
from types import SimpleNamespace
from deploy.mimi_cli import capabilities as caps, recovery, update
from deploy.mimi_cli.install import install_fence, prepare_install
root = Path(os.environ['MIMI_TEST_ROOT'])
repo = Path(os.environ['MIMI_CONTRACT_FIXTURE_REPO'])
fixtures = runpy.run_path(str(repo/'deploy/mimi_cli/tests/test_recovery.py'))
for module in (caps, recovery, update):
 assert Path(module.__file__).is_relative_to(root/'app'), module.__file__
f = SimpleNamespace(base=root.parent, root=root, target=root.parent/'restored')
ports = fixtures['FullRecoveryTests'].ports(f)
evidence = dict(version=caps.COVERAGE_CONTRACT, contract_only=True,
 capabilities={n:dict(owner='contract-owner:'+n,evidence='contract_only:fixture:'+n) for n in caps.FULL_DOMAINS})
ops = caps.RecoveryOperations(recovery.backup_full,recovery.restore_full_isolated,recovery.verify_full_snapshot)
snapshot = root.parent/'installed-snapshot'
with install_fence(root) as fence:
 stage = prepare_install(root, root/'config/desired.json', fence=fence, purpose='update')
 checked = update._snapshot(root,snapshot,stage=stage,fence=fence,operations=ops,
  lifecycle_ports=ports,composition_evidence=evidence)
 assert checked['state']=='verified_full_snapshot', checked
 assert checked['composition_evidence']['contract_only'] is True
 assert checked['full_ready'] is False
 partial = dict(ports); partial.pop('product')
 bad = caps.recovery_operation('backup',operations=ops,root=root,destination=root.parent/'bad',
  fence=fence,lifecycle_ports=partial,composition_evidence=evidence)
 assert bad['reason']=='full_ports_required' and 'product' in bad['domain_blockers'],bad
 assert not (root.parent/'bad').exists()
targets = fixtures['FullRecoveryTests'].ports(f,restored=True)
restored = caps.recovery_operation('restore',operations=ops,snapshot_dir=snapshot,
 target_root=f.target,lifecycle_ports=targets,composition_evidence=evidence)
assert restored['state']=='restored_full_local',restored
assert restored['contract_only'] is True and restored['full_ready'] is False
assert restored['activation_status']=='blocked'
with closing(sqlite3.connect((f.target/'data/core.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
 assert db.execute('SELECT value FROM update_probe').fetchall()==[('before',)]
 for sha, in db.execute('SELECT sha256 FROM blobs'):
  assert (f.target/'data/blobs'/sha).read_bytes()==(root/'data/blobs'/sha).read_bytes()
for name in caps.LIFECYCLE_DOMAINS:
 assert (f.target/'domains'/name/'receipts.json').read_bytes()==(root/'domains'/name/'receipts.json').read_bytes()
assert (f.target/'recovery-complete.json').is_file()
print(json.dumps(dict(state='PASS',contract_only=True,real_seven_domain_claim=False,
 restore_readback=True,
 origins={m.__name__:m.__file__ for m in (caps,recovery,update)})))
'''
        env = dict(self.env, MIMI_TEST_ROOT=str(self.root),
            MIMI_CONTRACT_FIXTURE_REPO=str(update_fixture.REPO),
            PYTHONPATH=os.pathsep.join((str(self.root/'app/core'), str(self.root/'app'))))
        result = subprocess.run([sys.executable, '-B', '-c', script], env=env, cwd=self.home,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45)
        (self.logs/'installed-composition.log').write_text(
            result.stdout+result.stderr+'\nactual_exit_code='+str(result.returncode)+'\n')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertTrue(json.loads(result.stdout)['contract_only'])


if __name__ == '__main__':
    unittest.main()
