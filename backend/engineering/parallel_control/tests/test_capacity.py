"""P5 capacity bounds and full-cycle hysteresis with synthetic quota observations."""
from dataclasses import replace
import unittest

from engineering.parallel_control.capacity import adjust_capacity
from engineering.parallel_control.scheduler import CapacityPolicy


class CapacityTests(unittest.TestCase):
    def sample(self, policy, cycle, **kwargs):
        values = dict(completed_cycle=cycle, integration_backlog=0, quota_headroom=True,
                      resource_headroom=True, critical_ready=True)
        values.update(kwargs)
        return adjust_capacity(policy, **values)

    def test_capacity_hysteresis(self):
        initial = CapacityPolicy(controller_epoch=2)
        self.assertEqual((initial.workers, initial.integration_slots), (3, 1))
        self.assertEqual(self.sample(initial, None), initial)
        first = self.sample(initial, 1)
        self.assertEqual(first.workers, 3, 'first clear cycle establishes sustained headroom')
        second = self.sample(first, 2)
        self.assertEqual(second.workers, 4)
        self.assertEqual(self.sample(second, 2), second, 'one change per completed cycle')
        self.assertEqual(self.sample(second, 1), second, 'old observations cannot adjust capacity')
        for cycle in range(3, 10):
            updated = self.sample(second, cycle)
            self.assertLessEqual(abs(updated.workers - second.workers), 1)
            second = updated
        self.assertEqual((second.workers, second.integration_slots), (6, 1))
        with self.assertRaises(ValueError):
            replace(initial, workers=7)
        with self.assertRaises(ValueError):
            replace(initial, integration_slots=2)

    def test_unknown_quota_and_missing_growth_conditions(self):
        initial = CapacityPolicy(controller_epoch=2)
        for condition in ({'quota_headroom': None}, {'quota_headroom': False},
                          {'resource_headroom': False}, {'critical_ready': False},
                          {'integration_backlog': 1}):
            with self.subTest(condition=condition):
                policy = initial
                for cycle in (1, 2, 3):
                    policy = self.sample(policy, cycle, **condition)
                self.assertLessEqual(policy.workers, initial.workers)
                self.assertEqual(policy.integration_slots, 1)
        policy = self.sample(initial, 1)
        policy = self.sample(policy, 2, quota_headroom=None)
        self.assertEqual(self.sample(policy, 3).workers, 3, 'unknown observation resets clean streak')
        self.assertEqual(self.sample(self.sample(policy, 3), 4).workers, 4)

    def test_backlog_reduction_is_one_per_cycle_and_preserves_i0(self):
        policy = CapacityPolicy(controller_epoch=2, workers=6)
        for cycle in range(1, 8):
            updated = self.sample(policy, cycle, integration_backlog=3)
            self.assertEqual(updated.workers, max(1, policy.workers - 1))
            self.assertEqual(updated.integration_slots, 1)
            self.assertEqual(self.sample(updated, cycle, integration_backlog=3), updated)
            policy = updated
        self.assertEqual(policy.workers, 1)

    def test_quota_limit_does_not_change_authority_or_provider(self):
        policy = CapacityPolicy(controller_epoch=2, authorized_task_ids=('fix',),
                                ready_since=(('fix', 0.),), clear_cycles=2)
        limited = self.sample(policy, 1, quota_headroom=False)
        self.assertEqual(limited.workers, 2)
        self.assertEqual((limited.controller_epoch, limited.authorized_task_ids, limited.ready_since),
                         (policy.controller_epoch, policy.authorized_task_ids, policy.ready_since))
        self.assertEqual(policy.workers, 3, 'capacity adjustment is a proposal, not mutation')


if __name__ == '__main__':
    unittest.main()
