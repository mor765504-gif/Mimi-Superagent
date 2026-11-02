from dataclasses import replace
import unittest
from unittest.mock import patch

from engineering.parallel_control.experiments import (
    BudgetGrant, ExperimentManifest, TrialRecord, TrialTask, run_experiment,
)


def manifest(**changes):
    kinds = ('independent', 'shared_contract', 'cross_module', 'external_variant',
             'integration_conflict', 'deployment_handoff')
    value = ExperimentManifest(rc_sha='a' * 40, platform='synthetic', tasks=tuple(
        TrialTask(task_id=f't{i}', kind=kind, snapshot_sha='b' * 40,
                  assertion_digest='fixed-assertions') for i, kind in enumerate(kinds)))
    return replace(value, **changes)


class ExperimentTests(unittest.TestCase):
    def report(self, value, grant=None):
        report = run_experiment(value, grant)
        self.assertIsNotNone(report, 'dry-run must produce a reviewable manifest report')
        return report

    def test_trial_manifest(self):
        report = self.report(manifest())
        self.assertEqual(report.status, 'DRY_RUN')
        self.assertEqual(len(report.planned_runs), 24)
        self.assertEqual(report.planned_runs, self.report(manifest()).planned_runs)
        self.assertNotEqual(report.planned_runs, self.report(manifest(seed=10)).planned_runs)
        self.assertEqual(len({r.run_id for r in report.planned_runs}), 24)
        self.assertEqual(len({r.snapshot_ref for r in report.planned_runs}), 24)
        for task in manifest().tasks:
            selected = [r for r in report.planned_runs if r.task_id == task.task_id]
            self.assertEqual(sorted((r.strategy, r.repeat) for r in selected),
                             [('A', 1), ('A', 2), ('B', 1), ('B', 2)])
            self.assertTrue(all(r.snapshot_sha == task.snapshot_sha for r in selected))
            self.assertTrue(all(r.assertion_digest == task.assertion_digest for r in selected))
            self.assertTrue(all(r.answer_refs == () for r in selected))

    def test_budget_and_failures(self):
        live = self.report(manifest(dry_run=False))
        self.assertEqual(live.status, 'DENIED')
        self.assertFalse(live.executed_runs)
        grant = BudgetGrant(grant_ref='synthetic-only', max_cost=1, max_tokens=100)
        records = (TrialRecord(run_id='t0:A:1', outcome='FAIL', cost=.7, tokens=60),
                   TrialRecord(run_id='t0:B:1', outcome='TIMEOUT', cost=.4, tokens=50))
        report = self.report(manifest(replay_records=records), grant)
        self.assertEqual(report.replay_records, records)
        self.assertEqual(report.status, 'BUDGET_BLOCKED')
        self.assertFalse(report.new_tasks_allowed)
        self.assertAlmostEqual(report.replayed_cost, 1.1)
        self.assertEqual(report.replayed_tokens, 110)
        self.assertEqual(report.failure_count, 2)
        self.assertFalse(report.executed_runs)
        self.assertEqual(self.report(manifest(dry_run=False), grant).status, 'BLOCKED')

    def test_report_boundaries(self):
        with patch('subprocess.Popen', side_effect=AssertionError('no execution in dry-run')):
            report = self.report(manifest())
        self.assertEqual(report.accepted_work, ())
        self.assertIsNone(report.elapsed_seconds)
        self.assertIsNone(report.actual_cost)
        self.assertIsNone(report.human_seconds)
        self.assertIsNone(report.speedup)
        self.assertIsNone(report.frontier_rank)
        self.assertFalse(report.executed_runs)
        self.assertIn('PILOT_NOT_RUN', report.limits)
        self.assertIn('SNAPSHOTS_PLANNED_NOT_MATERIALIZED', report.limits)
        self.assertEqual(report.rc_sha, 'a' * 40)
        self.assertEqual(report.platform, 'synthetic')

    def test_manifest_rejects_incomplete_or_duplicate_trials(self):
        tasks = manifest().tasks
        for bad in (manifest(tasks=tasks[:5]), manifest(tasks=tasks[:5] + tasks[:1]),
                    manifest(strategies=('A', 'A')), manifest(repeats=1),
                    manifest(replay_records=(TrialRecord(run_id='unknown', outcome='FAIL'),)),
                    manifest(replay_records=(TrialRecord(run_id='t0:A:1', outcome='PASS', cost=-1),))):
            with self.subTest(manifest=bad), self.assertRaises(ValueError):
                run_experiment(bad)


if __name__ == '__main__':
    unittest.main()
