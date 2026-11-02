import unittest
from engineering.parallel_control.context import ContextSample, ContextPolicy, context_action

class ContextTests(unittest.TestCase):
    def test_context_thresholds(self):
        for current, action, allowed in ((100000,'continue',True),(350000,'find_boundary',True),
                (400000,'prepare',True),(450000,'target',True),(500000,'no_new_writes',False),
                (None,'stage_check',True)):
            with self.subTest(current=current):
                result=context_action(ContextSample(current_tokens=current,cumulative_tokens=2000000),ContextPolicy())
                self.assertEqual(result.action,action)
                self.assertEqual(result.new_writes_allowed,allowed)
                self.assertFalse(result.kill_inflight)
