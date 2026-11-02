"""All Git writes, including the P3 smoke, are confined to synthetic repositories."""
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from engineering.parallel_control.contracts import HostContext, Operation, ResourceClaim
from engineering.parallel_control.integration import Integration, ImpactSpec, CheckSpec
from engineering.parallel_control.effects import EffectPort, EffectReceipt, PreparedEffect


class SyntheticGitFinalizer(EffectPort):
    """Socket-free sink fixture exposing the preflight/write race with real Git."""

    def __init__(self, git, run, advanced_sha, *, atomic):
        self.git, self.run, self.advanced_sha = git, run, advanced_sha
        self.atomic = atomic
        self.calls = []

    def prepare(self, op, ctx):
        self.calls.append('prepare')
        return PreparedEffect(op.op_id, op.op_id)

    def execute(self, prepared_ref):
        self.calls.append('execute')
        if self.git('rev-parse', 'main') != self.run.target_sha:
            return EffectReceipt(prepared_ref, 'FAILED')
        # Another writer advances main after the sink's last version check.
        if self.advanced_sha is not None:
            self.git('update-ref', 'refs/heads/main', self.advanced_sha, self.run.target_sha)
        args = ('update-ref', 'refs/heads/main', self.run.combined_sha)
        if self.atomic:
            args += (self.run.target_sha,)
        self.git(*args)
        return EffectReceipt(prepared_ref, 'SUCCEEDED')


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='p6-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.email', 'p6@example.invalid')
        self.git('config', 'user.name', 'P6 synthetic')
        self.write('src/a', '0')
        self.write('src/b', '0')
        self.base = self.commit('base')
        self.script = self.root / 'check.py'
        self.script.write_text("from pathlib import Path\n"
            "assert not (Path('src/a').read_text() == '1' and Path('src/b').read_text() == '1'), 'interaction failure'\n"
            "print('checked combined tree')\n")
        self.checks = (
            CheckSpec(command_ref='unit', argv=(sys.executable, str(self.script)), assertion_digest='unit-v1'),
            CheckSpec(command_ref='counterpart', argv=(sys.executable, str(self.script)),
                      assertion_digest='smoke-v1', kind='smoke'),
        )
        self.impact = ImpactSpec(write_set=('src/',), checks=self.checks,
                                 environment_ref='synthetic-python', dependency_digest='deps', fixture_digest='fixture')
        self.ctx = HostContext(principal_ref='c0', role='C0', controller_epoch=1,
                               grant_ref='integrate', repo_id='synthetic')
        self.manager = self.make_manager()

    def make_manager(self):
        manager = Integration(self.repo, repo_id='synthetic', controller_epoch=1)
        self.addCleanup(manager.close)
        return manager

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.repo), *args],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def write(self, path, text):
        dest = self.repo / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)

    def commit(self, message):
        self.git('add', '.')
        self.git('commit', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def candidate(self, branch, changes):
        self.git('checkout', '-b', branch, self.base)
        for path, text in changes.items():
            self.write(path, text)
        sha = self.commit(branch)
        self.git('checkout', 'main')
        return sha

    def test_main_moves_after_verify(self):
        candidate = self.candidate('feature', {'src/a': '1'})
        run = self.manager.prepare_candidate(self.base, candidate, self.impact)
        records = self.manager.verify_candidate(run)
        self.assertEqual([e.outcome for e in records], ['PASS', 'PASS'])
        self.assertTrue(all(e.candidate_sha == run.combined_sha and e.target_sha == self.base for e in records))
        self.write('docs/new', 'main advanced')
        target = self.commit('main advanced')
        receipt = self.manager.finalize_candidate(run.run_id, self.ctx)
        self.assertEqual(receipt.reason, 'STALE_CANDIDATE')
        self.assertEqual(receipt.status, 'stale')
        self.assertEqual(self.git('rev-parse', 'main'), target)
        rebuilt = self.manager.prepare_candidate(self.base, candidate, self.impact)
        self.assertEqual(rebuilt.target_sha, target)
        self.assertNotEqual(rebuilt.combined_sha, run.combined_sha)
        self.assertTrue((rebuilt.worktree / 'docs/new').exists())
        self.assertEqual([e.outcome for e in self.manager.verify_candidate(rebuilt)], ['PASS', 'PASS'])
        self.assertEqual(records[0].target_sha, self.base)

    def test_scope_and_interfaces(self):
        cases = (
            ({'private/out': 'unauthorized'}, self.impact),
            ({'schema/api': 'v2'}, replace(self.impact, write_set=('schema/',), shared_paths=('schema/',))),
            ({'config/api': 'v2'}, replace(self.impact, write_set=('config/',), shared_paths=('config/',))),
            ({'src/api': 'v2'}, replace(self.impact, interface_paths=('src/api',),
                                       counterpart_smoke_refs=('missing-peer-smoke',))),
            ({'src/api': 'v2'}, replace(self.impact, interface_paths=('src/api',))),
        )
        for index, (changes, impact) in enumerate(cases):
            with self.subTest(index=index):
                manager = self.make_manager()
                sha = self.candidate('scope-' + str(index), changes)
                run = manager.prepare_candidate(self.base, sha, impact)
                self.assertEqual(run.status, 'denied')
                self.assertEqual(manager.verify_candidate(run), [])
                self.assertNotEqual(manager.finalize_candidate(run.run_id, self.ctx).status, 'ok')
        sha = self.candidate('registered', {'schema/api': 'v2'})
        impact = replace(self.impact, write_set=('schema/',), shared_paths=('schema/',),
                         registered_shared_paths=('schema/',), interface_paths=('schema/',),
                         counterpart_smoke_refs=('counterpart',))
        run = self.manager.prepare_candidate(self.base, sha, impact)
        self.assertEqual(run.status, 'ok')
        self.assertEqual([e.outcome for e in self.manager.verify_candidate(run)], ['PASS', 'PASS'])

    def test_interaction_failure(self):
        first = self.candidate('first', {'src/a': '1'})
        second = self.candidate('second', {'src/b': '1'})
        for sha in (first, second):
            manager = self.make_manager()
            run = manager.prepare_candidate(self.base, sha, self.impact)
            self.assertEqual([e.outcome for e in manager.verify_candidate(run)], ['PASS', 'PASS'])
        # Simulate the first candidate having landed in this synthetic main.
        self.git('update-ref', 'refs/heads/main', first, self.base)
        run = self.manager.prepare_candidate(self.base, second, self.impact)
        records = self.manager.verify_candidate(run)
        self.assertEqual([e.outcome for e in records], ['FAIL', 'FAIL'])
        self.assertEqual(records[0].target_sha, first)
        self.assertIn('interaction failure', Path(records[0].output_refs[0]).read_text())
        receipt = self.manager.finalize_candidate(run.run_id, self.ctx)
        self.assertEqual(receipt.status, 'blocked')
        self.assertEqual(set(receipt.evidence_refs), {e.evidence_id for e in records})
        self.assertEqual(self.git('rev-parse', 'main'), first)

    def test_single_candidate_and_fixed_run_binding(self):
        first = self.candidate('first', {'src/a': '1'})
        second = self.candidate('second', {'src/b': '1'})
        run = self.manager.prepare_candidate(self.base, first, self.impact)
        other = self.manager.prepare_candidate(self.base, second, self.impact)
        self.assertEqual(other.status, 'blocked')
        with self.assertRaises(ValueError):
            self.manager.verify_candidate(replace(run, candidate_sha=second))
        self.assertEqual(self.git('rev-parse', 'main'), self.base)

    def test_missing_checks_effect_binding_and_old_epoch(self):
        sha = self.candidate('first', {'src/a': '1'})
        empty = self.make_manager().prepare_candidate(self.base, sha, replace(self.impact, checks=()))
        self.assertEqual(empty.status, 'denied')
        only_smoke = self.make_manager().prepare_candidate(self.base, sha,
            replace(self.impact, checks=(self.checks[1],)))
        self.assertEqual(only_smoke.status, 'denied')
        run = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.assertEqual(self.manager.finalize_candidate(run.run_id, self.ctx).status, 'blocked')
        self.manager.verify_candidate(run)
        self.assertEqual(self.manager.finalize_candidate(run.run_id, replace(self.ctx, controller_epoch=0)).status, 'denied')
        self.assertEqual(self.manager.finalize_candidate(run.run_id, self.ctx).status, 'blocked')
        self.assertEqual(self.git('rev-parse', 'main'), self.base)

    def test_expired_evidence_and_changed_combination(self):
        sha = self.candidate('first', {'src/a': '1'})
        manager = self.make_manager()
        impact = replace(self.impact, checks=tuple(replace(c, valid_until=0.) for c in self.checks))
        expired = manager.prepare_candidate(self.base, sha, impact)
        manager.verify_candidate(expired)
        self.assertEqual(manager.finalize_candidate(expired.run_id, self.ctx).reason, 'STALE_CANDIDATE')
        run = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.manager.verify_candidate(run)
        (run.worktree / 'src/a').write_text('untested')
        self.assertEqual(self.manager.finalize_candidate(run.run_id, self.ctx).reason, 'STALE_CANDIDATE')
        with self.assertRaises(ValueError):
            self.manager.verify_candidate(run)
        self.assertEqual(self.git('rev-parse', 'main'), self.base)

    def test_failed_run_cannot_reenter_active_queue(self):
        sha = self.candidate('first', {'src/a': '1'})
        self.script.write_text("raise AssertionError('failed assertion')\n")
        failed = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.assertEqual([e.outcome for e in self.manager.verify_candidate(failed)], ['FAIL', 'FAIL'])
        next_run = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.assertEqual(next_run.status, 'ok')
        with self.assertRaises(ValueError):
            self.manager.verify_candidate(failed)

    def test_merge_conflict_preserves_output(self):
        sha = self.candidate('first', {'src/a': 'candidate'})
        self.write('src/a', 'target')
        target = self.commit('target')
        run = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.assertEqual(run.status, 'failed')
        self.assertTrue(run.output_refs)
        self.assertIn('CONFLICT', Path(run.output_refs[0]).read_text())
        self.assertEqual(self.manager.finalize_candidate(run.run_id, self.ctx).status, 'blocked')
        self.assertEqual(self.git('rev-parse', 'main'), target)

    def test_undeclared_non_cas_finalizer_requires_manual_confirmation(self):
        self.assert_manual_final_confirmation()

    def test_non_atomic_finalizer_requires_manual_confirmation(self):
        self.assert_manual_final_confirmation(atomic_compare_and_swap=False)

    def assert_manual_final_confirmation(self, **binding_options):
        sha = self.candidate('first', {'src/a': '1'})
        advanced = self.candidate('advanced', {'docs/new': 'target advanced'})
        for advance_before_finalize in (False, True):
            with self.subTest(advance_before_finalize=advance_before_finalize):
                self.git('update-ref', 'refs/heads/main', self.base)
                manager = self.make_manager()
                run = manager.prepare_candidate(self.base, sha, self.impact)
                self.assertEqual([e.outcome for e in manager.verify_candidate(run)], ['PASS', 'PASS'])
                port = SyntheticGitFinalizer(self.git, run, advanced, atomic=False)
                manager.bind_finalizer(port, self.finalizer_operation, **binding_options)
                if advance_before_finalize:
                    self.git('update-ref', 'refs/heads/main', advanced, run.target_sha)
                receipt = manager.finalize_candidate(run.run_id, self.ctx)
                self.assertEqual(receipt.status, 'blocked')
                self.assertEqual(receipt.reason, 'manual final confirmation required')
                self.assertEqual(port.calls, [])
                self.assertEqual(self.git('rev-parse', 'main'), advanced if advance_before_finalize else self.base)

    @staticmethod
    def finalizer_operation(selected, host):
        return Operation(
            op_id=selected.run_id, kind='synthetic-finalize', target_ref='git:synthetic:main',
            payload_digest='synthetic', expected_target_version=selected.target_sha,
            grant_ref=host.grant_ref, executor_ref='sink')

    def test_declared_atomic_finalizer_succeeds(self):
        sha = self.candidate('first', {'src/a': '1'})
        run = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.assertEqual([e.outcome for e in self.manager.verify_candidate(run)], ['PASS', 'PASS'])
        port = SyntheticGitFinalizer(self.git, run, None, atomic=True)
        self.manager.bind_finalizer(port, self.finalizer_operation, atomic_compare_and_swap=True)
        receipt = self.manager.finalize_candidate(run.run_id, self.ctx)
        self.assertEqual(receipt.status, 'ok', receipt.reason)
        self.assertEqual(port.calls, ['prepare', 'execute'])
        self.assertEqual(self.git('rev-parse', 'main'), run.combined_sha)
        self.assertEqual(self.manager.finalize_candidate(run.run_id, self.ctx), receipt)
        self.assertEqual(port.calls, ['prepare', 'execute'])

    def test_p3_unique_effect_smoke(self):
        from engineering.parallel_control.authority import Authority, Grant, PrincipalBinding, RepoBinding
        from engineering.parallel_control.store import Store
        from engineering.parallel_control.service import ControlService, ControlClient
        from engineering.parallel_control.effects import ActionBinding, EffectPort, P1EffectAdapter

        sha = self.candidate('first', {'src/a': '1'})
        run = self.manager.prepare_candidate(self.base, sha, self.impact)
        self.manager.verify_candidate(run)
        resource = ResourceClaim(resource_id='git:synthetic:main', mode='exclusive', scope='repo:synthetic')
        auth = Authority(
            repos=(RepoBinding(repo_id='synthetic', root=self.repo, resources=(resource,)),),
            principals=(PrincipalBinding(principal_ref='c0', role='C0', repo_id='synthetic', grant_ref='integrate'),
                        PrincipalBinding(principal_ref='sink', role='EXECUTOR', repo_id='synthetic', grant_ref='sink-grant')),
            grants=(Grant(grant_ref='integrate', principal_ref='c0', repo_id='synthetic',
                          actions=('accept_operation',), operation_ids=(run.run_id,), resource_ids=(resource.resource_id,)),
                    Grant(grant_ref='sink-grant', principal_ref='sink', repo_id='synthetic',
                          actions=('settle_operation', 'release_resources', 'append_observation'),
                          operation_ids=(run.run_id,), resource_ids=(resource.resource_id,))))
        ctx = auth.bootstrap('c0', controller_epoch=1)
        store = Store(self.root / 'state', auth)
        self.addCleanup(store.close)
        service = ControlService(store, store.root / 'control.sock', auth).start()
        self.addCleanup(service.close)
        adapter = P1EffectAdapter(auth, ControlClient(service.socket_path, auth.bind_channel('sink')), 'synthetic', 'sink')
        output = self.root / 'finalizer-result'
        script = self.root / 'finalize.py'
        git = shutil.which('git')
        script.write_text("import pathlib, subprocess, sys\n"
            "p = subprocess.run(sys.argv[1:6], stdin=subprocess.DEVNULL, capture_output=True)\n"
            "pathlib.Path(sys.argv[6]).write_text(str(p.returncode))\n")
        action = ActionBinding(name='finalize-synthetic', target_ref=resource.resource_id,
            argv=(sys.executable, str(script), git, 'update-ref', 'refs/heads/main',
                  run.combined_sha, run.target_sha, str(output)), cwd=self.repo,
            target_version=lambda: self.git('rev-parse', 'main'),
            readback=lambda op: ('SUCCEEDED' if output.read_text() == '0' else 'FAILED', (str(output),)) if output.exists() else None)
        port = EffectPort(adapter, (action,), self.root / 'receipts', self.root / 'locks')
        self.addCleanup(port.close)
        self.manager.bind_finalizer(port, lambda selected, host: Operation(
            op_id=selected.run_id, kind=action.name, target_ref=action.target_ref,
            payload_digest=action.payload_digest, expected_target_version=selected.target_sha,
            grant_ref=host.grant_ref, executor_ref='sink'), atomic_compare_and_swap=True)
        receipt = self.manager.finalize_candidate(run.run_id, ctx)
        self.assertEqual(receipt.status, 'ok', receipt.reason)
        self.assertEqual(self.git('rev-parse', 'main'), run.combined_sha)
        self.assertEqual(adapter.operation(run.run_id).state, 'SUCCEEDED')
        self.assertFalse(adapter.client.snapshot('synthetic').claims)
        self.assertEqual(self.manager.finalize_candidate(run.run_id, ctx), receipt)


if __name__ == '__main__':
    unittest.main()
