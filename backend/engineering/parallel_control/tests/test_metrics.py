from dataclasses import replace
import unittest

from engineering.parallel_control.metrics import summarize_metrics, UsageRecord
from engineering.parallel_control.tests.test_monitor import event


def usage(record_id, tokens, **changes):
    result = {"record_id": record_id, "session_id": "s1", "attempt_id": "a1",
              "task_id": "task", "observed_at": 0.0,
              "counter_scope": "session", "role": "Sol", "tokens": tokens,
              "calls": 1, "extra_cost": None, "subscription_usage": None,
              "opportunity_cost": None, "currency": "USD", "billing_mode": "subscription",
              "current_context_tokens": None}
    result.update(changes)
    return UsageRecord(**result)


class MetricsTests(unittest.TestCase):
    def test_cumulative_delta_dedup_across_failed_attempts(self):
        first = usage("u1", 100, outcome="FAILED")
        second = usage("u2", 150, attempt_id="a2", outcome="PASSED",
                       observed_at=60.0, calls=2)
        report = summarize_metrics([], [second, first, first, replace(second, record_id="mirror")])
        self.assertEqual(report.data["total_tokens"], 150)
        self.assertEqual(report.data["tokens_by_attempt"], {"a1": 100, "a2": 50})
        self.assertEqual(report.data["total_calls"], 2)
        self.assertIsNone(report.data["extra_cost"])

    def test_failed_review_and_handoff_usage_are_included(self):
        records = [usage("u1", 40, session_id="worker", outcome="FAILED"),
                   usage("u2", 20, session_id="review", role="Luna"),
                   usage("u3", 10, session_id="handoff", role="handoff")]
        report = summarize_metrics([], records)
        self.assertEqual(report.data["total_tokens"], 70)
        self.assertEqual(report.data["control_tokens"], 30)
        self.assertIsNone(report.data["cost_per_successful_task"])

    def test_missing_counter_and_regression_stay_unknown(self):
        for records in ([usage("u1", None)],
                        [usage("u1", 100), usage("u2", 90, observed_at=60.0)],
                        [usage("u1", 100), usage("u1", 101)]):
            report = summarize_metrics([], records)
            self.assertIsNone(report.data["total_tokens"])
            self.assertTrue(report.data["limitations"])

    def test_latency_uses_occurrence_and_preserves_missing_times(self):
        events = [event(1, event_type="task_ready", occurred_at=0.0),
                  event(2, event_type="task_started", occurred_at=10.0),
                  event(3, event_type="task_finished", occurred_at=30.0),
                  event(4, event_type="task_accepted", occurred_at=60.0)]
        report = summarize_metrics(list(reversed(events)), [])
        self.assertEqual(report.data["task_times"]["task"]["delivery_seconds"], 60)
        self.assertEqual(report.data["task_times"]["task"]["queue_seconds"], 10)
        self.assertEqual(report.data["task_times"]["task"]["processing_seconds"], 20)
        events[0] = replace(events[0], occurred_at=None)
        self.assertIsNone(summarize_metrics(events, []).data["task_times"]["task"]["delivery_seconds"])

    def test_context_is_not_cumulative_usage(self):
        report = summarize_metrics([], [usage("u", 2_000_000, current_context_tokens=100_000)])
        self.assertEqual(report.data["current_context_by_session"], {"s1": 100_000})
        self.assertIsNone(summarize_metrics([], [usage("u", 2_000_000)]).data["current_context_by_session"]["s1"])

    def test_attempt_scoped_counters_and_currency_are_separate(self):
        records = [usage("u1", 100, counter_scope="attempt", extra_cost=2.0,
                         subscription_usage=1.0, opportunity_cost=3.0),
                   usage("u2", 50, attempt_id="a2", counter_scope="attempt", extra_cost=1.0,
                         subscription_usage=1.0, opportunity_cost=2.0)]
        report = summarize_metrics([], records)
        self.assertEqual(report.data["total_tokens"], 150)
        self.assertEqual(report.data["extra_cost"], 3)
        self.assertEqual(report.data["subscription_usage"], 2)
        self.assertEqual(report.data["opportunity_cost"], 5)
        mixed = summarize_metrics([], [records[0], replace(records[1], currency="EUR")])
        self.assertIsNone(mixed.data["extra_cost"])
        self.assertEqual(mixed.data["total_tokens"], 150)

    def test_mixed_counter_scopes_do_not_double_count(self):
        report = summarize_metrics([], [usage("u1", 100),
                    usage("u2", 100, attempt_id="a2", counter_scope="attempt")])
        self.assertIsNone(report.data["total_tokens"])
        self.assertFalse(report.data["tokens_by_attempt_complete"])

    def test_cost_includes_failed_attempt_before_acceptance(self):
        records = [usage("u1", 100, extra_cost=2.0, outcome="FAILED"),
                   usage("u2", 150, attempt_id="a2", extra_cost=3.0, observed_at=60.0)]
        accepted = event(1, event_type="task_accepted", occurred_at=60.0)
        report = summarize_metrics([accepted], records)
        self.assertEqual(report.data["cost_per_successful_task"], 3.0)

    def test_late_observation_and_failure_times_are_preserved(self):
        events = [event(1, event_type="task_ready", occurred_at=0.0),
                  event(2, event_type="attempt_failed", occurred_at=30.0),
                  event(3, event_type="task_started", occurred_at=10.0)]
        report = summarize_metrics(events, [])
        self.assertEqual(report.data["task_times"]["task"]["processing_seconds"], 20.0)
        self.assertIsNone(report.data["task_times"]["task"]["delivery_seconds"])

    def test_pause_environment_wait_and_first_integration(self):
        events = [event(1, event_type="task_ready", occurred_at=0.0),
                  event(2, event_type="user_pause_started", occurred_at=1.0),
                  event(3, event_type="user_pause_ended", occurred_at=11.0),
                  event(4, event_type="environment_wait_started", occurred_at=12.0),
                  event(5, event_type="environment_wait_ended", occurred_at=22.0),
                  event(6, event_type="integration_fail", occurred_at=30.0),
                  event(7, event_type="integration_pass", occurred_at=40.0),
                  event(8, event_type="task_accepted", occurred_at=60.0)]
        report = summarize_metrics(events, [])
        self.assertEqual(report.data["task_times"]["task"]["user_pause_seconds"], 10.0)
        self.assertEqual(report.data["task_times"]["task"]["environment_wait_seconds"], 10.0)
        self.assertEqual(report.data["task_times"]["task"]["delivery_seconds"], 60.0)
        self.assertEqual(report.data["first_integration_pass_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
