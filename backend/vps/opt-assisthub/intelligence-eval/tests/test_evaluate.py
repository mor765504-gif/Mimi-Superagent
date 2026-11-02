import unittest

from evaluate import evaluate_labels


class EvaluateLabels(unittest.TestCase):
    def test_latest_counts_and_pass_with_notes(self):
        labels = {
            'assignment_labels': [{
                'scope_key': 'assignment:a',
                'expected_official_due_at': '2026-10-02T13:55:00+00:00',
                'expected_submission_status': 'Submitted for grading',
                'expected_gate': 'eligible_if_evidence_and_confidence_pass',
            }]
        }
        rows = [{
            'scope_key': 'assignment:a',
            'input_payload': {'facts': [{'fact_id': 'assignment:a',
                'due_at': '2026-10-02T13:55:00+00:00',
                'submission_status': 'Submitted for grading'}]},
            'validation': [
                {'kind': 'task', 'status': 'accepted', 'index': 0, 'reasons': []},
                {'kind': 'context', 'status': 'review', 'index': 1, 'reasons': ['low_confidence']},
            ],
        }]
        report = evaluate_labels(rows, labels)
        self.assertEqual(report['llm_quality_verdict'], 'PASS WITH NOTES')
        self.assertEqual(report['latest_counts']['extractions'], 1)
        self.assertEqual(report['latest_counts']['accepted'], 1)
        self.assertEqual(report['latest_counts']['review'], 1)
        self.assertFalse(report['label_mismatches'])
        self.assertFalse(report['unexpected_rejects'])

    def test_rejected_candidate_fails_quality(self):
        labels = {'assignment_labels': [{
            'scope_key': 'assignment:a',
            'expected_official_due_at': None,
            'expected_submission_status': None,
            'expected_gate': 'eligible_if_evidence_and_confidence_pass',
        }]}
        rows = [{'scope_key': 'assignment:a', 'input_payload': {'facts': [{
            'fact_id': 'assignment:a', 'due_at': None, 'submission_status': None,
        }]}, 'validation': [{'kind': 'task', 'status': 'rejected', 'index': 0,
                             'reasons': ['invalid_evidence']}]}]
        report = evaluate_labels(rows, labels)
        self.assertEqual(report['llm_quality_verdict'], 'FAIL')
        self.assertEqual(report['latest_counts']['rejected'], 1)
        self.assertTrue(report['unexpected_rejects'])


if __name__ == '__main__':
    unittest.main()
