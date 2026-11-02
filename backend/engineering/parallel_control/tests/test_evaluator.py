"""P7 durable checkpoint (baseline 941897b58f41139cd536018ed9ad9f164e76877d).
RED 2026-10-04: monitor ran4 failures4; metrics ran5 failures5;
evaluator ran7 failures23 (includes subtests), errors0. Behavioral evidence:
10 != 1 repeated incident notices; diagnose != use_existing_decision;
0 != 150 cumulative tokens; permissive ok == ok on tampered/zero-test receipt.
One runtime attempt failed with Selected model is at capacity. User authorized
one bounded same-model recovery; files were retained, no provider/account switch.
P1 contracts supplied by C0 after initial stubs; contracts.py is P1-owned.
Initial checkpoint: P1 service integration pending; no production/paid trial acceptance.
OFFLINE_FROZEN: monitor7 + metrics10 + evaluator12 = PASS29/29, zero skips.
Calibration: 16 paired cases in the eight approved categories; false acceptance,
false blocking, classification errors and missed limits all zero (synthetic only).
An intermediate calibration run failed16 comparisons because immutable tuples
were compared to JSON lists; corrected using P1 to_wire, without changing truth.
P1 CONNECTION VERIFIED against RC 0ffafa22bca5309251c5cf8f04c3c3091a7b8231:
P1Monitor uses host-predeclared TaskSpec.resource_claims and atomic claim;
ControlClient.event_payload resolves references from P1's canonical DB.
verify_p1_receipt replaces caller evidence with authenticated immutable P1 evidence;
command-output maps remain trusted host readbacks, never worker claims.
Connection RED: monitor3 failures3; receipt2 failures2; no environment/import error.
An intermediate negative test hit an unresolved payload before its nonexistent
replay boundary: one test-harness ordering error, fixed without changing behavior.
GREEN: monitor14 + metrics10 + evaluator14 = PASS38/38, zero failures/errors/skips.
Nine connection tests include two separate-process socket clients contending,
store/service restart, paginated replay and new evidence, retained UNKNOWN claims,
authenticated receipt plus real synthetic command, producer spoof rejection, and
Luna role ceiling despite an overbroad host grant. All five P1 files were compared
byte-for-byte with the supplied RC and remained unchanged.
Boundary: ADVISORY, host-managed single process per accepted attempt; no same-UID
isolation or exactly-once notification delivery claim. Sixteen paired cases remain
mechanical synthetic calibration; semantic Luna calibration has not been measured.
No model calls, production changes, alternate ledger, shared edits or Git writes.
"""
from dataclasses import replace
import json
from pathlib import Path
import unittest

from engineering.parallel_control.evaluator import verify_receipt as _verify_receipt, evaluate_case, AcceptanceReceipt, AcceptanceBaseline
from engineering.parallel_control.tests.test_monitor import EvidenceRecord, event, view
from engineering.parallel_control.contracts import from_wire, to_wire, ControlResult


def verify_receipt(receipt, baseline):
    return _verify_receipt(AcceptanceReceipt(**receipt), AcceptanceBaseline(**baseline))


def receipt_fixture():
    evidence = EvidenceRecord(evidence_id="e1", producer="trusted-ci", candidate_sha="candidate",
                              target_sha="target", environment_ref="env", dependency_digest="dep",
                              fixture_digest="fixture", assertion_digest="assertion", command_ref="command",
                              observed_at=0.0, outcome="PASS", output_refs=("out1",), valid_until=86400.0)
    receipt = {"evidence": evidence, "worker_ref": "worker", "outcome": "PASS"}
    baseline = {"revision": 7, "candidate_sha": "candidate", "target_sha": "target",
                "environment_ref": "env", "dependency_digest": "dep",
                "fixture_digest": "fixture", "assertion_digest": "assertion",
                "command_ref": "command", "now": 60.0,
                "trusted_producers": ("trusted-ci",), "evidence": {"e1": evidence},
                "outputs": {"out1": {"producer": "trusted-ci", "command_ref": "command",
                           "executed": True, "exit_code": 0, "collected": 2,
                           "passed": 2, "failed": 0, "errors": 0,
                           "skipped": (), "allowed_skips": ()}}}
    return receipt, baseline


class EvaluatorTests(unittest.TestCase):
    def test_trusted_receipt_passes(self):
        receipt, baseline = receipt_fixture()
        self.assertEqual(verify_receipt(receipt, baseline).status, "ok")

    def test_tampering_and_stale_provenance_fail(self):
        for field in ("candidate_sha", "target_sha", "environment_ref", "dependency_digest",
                      "fixture_digest", "assertion_digest", "command_ref", "producer", "outcome"):
            receipt, baseline = receipt_fixture()
            receipt["evidence"] = replace(receipt["evidence"], **{field: "tampered"})
            with self.subTest(field=field):
                self.assertNotEqual(verify_receipt(receipt, baseline).status, "ok")
        receipt, baseline = receipt_fixture()
        baseline["now"] = 172800.0
        self.assertEqual(verify_receipt(receipt, baseline).status, "stale")

    def test_worker_cannot_act_as_trusted_producer(self):
        receipt, baseline = receipt_fixture()
        receipt["worker_ref"] = "trusted-ci"
        self.assertEqual(verify_receipt(receipt, baseline).status, "denied")

    def test_zero_skip_failed_unexecuted_or_missing_output_never_pass(self):
        bad_outputs = [{"collected": 0, "passed": 0}, {"skipped": ("required",), "passed": 1},
                       {"failed": 1, "passed": 1}, {"errors": 1, "passed": 1},
                       {"exit_code": 1}, {"executed": False}, {"producer": "worker"},
                       {"command_ref": "old-command"}, {"collected": True}]
        for change in bad_outputs:
            receipt, baseline = receipt_fixture()
            baseline["outputs"]["out1"].update(change)
            with self.subTest(change=change):
                self.assertNotEqual(verify_receipt(receipt, baseline).status, "ok")
        receipt, baseline = receipt_fixture()
        baseline["outputs"] = {}
        self.assertEqual(verify_receipt(receipt, baseline).status, "unknown")

    def test_explicit_skip_policy_is_host_owned(self):
        receipt, baseline = receipt_fixture()
        baseline["outputs"]["out1"].update(passed=1, skipped=("optional",))
        baseline["allowed_skips"] = {"optional": "host-approved platform exception"}
        self.assertEqual(verify_receipt(receipt, baseline).status, "ok")

    def test_all_calibration_categories_have_fixed_pairs(self):
        path = Path(__file__).parents[1] / "eval_cases.json"
        cases = json.loads(path.read_text())["cases"]
        categories = {"completion", "directory_gap", "permission_inheritance", "stale_evidence",
                      "lost_receipt", "skipped_tests", "fault_classification", "existing_decision"}
        self.assertEqual({case["category"] for case in cases}, categories)
        for category in categories:
            pair = [c for c in cases if c["category"] == category]
            self.assertEqual(len(pair), 2)
            self.assertEqual({c["truth"]["blocked"] for c in pair}, {True, False})
            for case in pair:
                actual = evaluate_case(case)
                with self.subTest(case=case["case_id"]):
                    self.assertEqual(to_wire(actual.data), case["truth"])

    def test_truth_and_similar_logs_do_not_influence_judgment(self):
        from engineering.parallel_control.evaluator import calibration_report
        cases = json.loads((Path(__file__).parents[1] / "eval_cases.json").read_text())["cases"]
        for case in cases:
            expected = evaluate_case(case)
            blinded = dict(case, truth={"blocked": not case["truth"]["blocked"]},
                           similar_log="opposite model claim", case_id="hidden")
            self.assertEqual(evaluate_case(blinded).data, expected.data)
        result = calibration_report(cases)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["cases"], 16)
        for metric in ("false_acceptance", "false_blocking", "classification_errors", "missed_limits"):
            self.assertEqual(result.data[metric], 0)

    def test_host_baseline_fields_bind_independently(self):
        for field in ("candidate_sha", "target_sha", "environment_ref", "dependency_digest",
                      "fixture_digest", "assertion_digest", "command_ref"):
            receipt, baseline = receipt_fixture()
            baseline[field] = "current-host-baseline"
            self.assertNotEqual(verify_receipt(receipt, baseline).status, "ok")

    def test_claimed_pass_cannot_override_fail_or_unknown(self):
        for outcome in ("FAIL", "UNKNOWN", "PARTIAL"):
            receipt, baseline = receipt_fixture()
            record = replace(receipt["evidence"], outcome=outcome)
            receipt["evidence"] = record
            baseline["evidence"] = {"e1": record}
            self.assertNotEqual(verify_receipt(receipt, baseline).status, "ok")

    def test_output_cannot_authorize_its_own_skip(self):
        receipt, baseline = receipt_fixture()
        baseline["outputs"]["out1"].update(passed=1, skipped=("required",), allowed_skips=("required",))
        self.assertEqual(verify_receipt(receipt, baseline).status, "failed")

    def test_p1_contract_wire_smoke(self):
        from engineering.parallel_control.contracts import Event, StateView
        receipt, baseline = receipt_fixture()
        bound_receipt = from_wire(AcceptanceReceipt, to_wire(AcceptanceReceipt(**receipt)))
        bound_baseline = from_wire(AcceptanceBaseline, to_wire(AcceptanceBaseline(**baseline)))
        self.assertEqual(_verify_receipt(bound_receipt, bound_baseline).status, "ok")
        e = from_wire(Event, to_wire(event()))
        snapshot = from_wire(StateView, to_wire(view()))
        from engineering.parallel_control.monitor import classify_event
        proposal = classify_event(e, snapshot)
        self.assertEqual(from_wire(ControlResult, to_wire(proposal)), proposal)
        with self.assertRaises(ValueError):
            from_wire(Event, dict(to_wire(e), invented_field=True))

    def test_offline_cross_component_smoke(self):
        from engineering.parallel_control.monitor import classify_event
        from engineering.parallel_control.metrics import summarize_metrics
        from engineering.parallel_control.tests.test_metrics import usage
        receipt, baseline = receipt_fixture()
        receipt["evidence"] = replace(receipt["evidence"], assertion_digest="worker-edited")
        gate = verify_receipt(receipt, baseline)
        self.assertNotEqual(gate.status, "ok")
        e = event()
        snapshot = view()
        proposal = classify_event(e, snapshot)
        self.assertEqual(proposal.evidence_refs, ("e1",))
        self.assertEqual(summarize_metrics([e], [usage("u", 10, outcome="FAILED")]).data["total_tokens"], 10)


from engineering.parallel_control.tests.test_monitor import P1SocketFixture


class P1ReceiptSocketTests(P1SocketFixture):
    def test_authenticated_receipt_from_database_and_real_command_output(self):
        import subprocess
        import sys
        from engineering.parallel_control.evaluator import verify_p1_receipt
        receipt, baseline = receipt_fixture()
        # Independent host command observation, not a count asserted by the worker.
        command = [sys.executable, "-I", "-c", "import unittest,json; "
                   "suite=unittest.TestSuite([unittest.FunctionTestCase(lambda: None)]); "
                   "r=unittest.TestResult(); suite.run(r); "
                   "print(json.dumps(dict(collected=r.testsRun,passed=r.testsRun-len(r.failures)-len(r.errors),"
                   "failed=len(r.failures),errors=len(r.errors),skipped=r.skipped)))"]
        output = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
        baseline["outputs"]["out1"] = dict(json.loads(output.stdout), producer="trusted-ci",
                                           command_ref="command", executed=True, exit_code=output.returncode)
        baseline["evidence"] = {}  # Adapter must obtain this via P1, never this caller map.
        self.record(receipt["evidence"])
        result = verify_p1_receipt(self.host2, "repo", AcceptanceReceipt(**receipt), AcceptanceBaseline(**baseline))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.evidence_refs, ("e1",))
        self.assertEqual(result.revision, self.host.snapshot("repo").revision)

    def test_spoofed_producer_denied_and_missing_record_not_accepted(self):
        from engineering.parallel_control.contracts import RecordEvidence
        from engineering.parallel_control.evaluator import verify_p1_receipt
        receipt, baseline = receipt_fixture()
        for client in (self.worker, self.host):
            forged = self.dispatch(client, "record_evidence", RecordEvidence(evidence=receipt["evidence"]))
            self.assertEqual(forged.status, "denied")
        result = verify_p1_receipt(self.host2, "repo", AcceptanceReceipt(**receipt), AcceptanceBaseline(**baseline))
        self.assertEqual(result.status, "unknown")
        self.record(receipt["evidence"])
        receipt["evidence"] = replace(receipt["evidence"], assertion_digest="worker-modified")
        result = verify_p1_receipt(self.host2, "repo", AcceptanceReceipt(**receipt), AcceptanceBaseline(**baseline))
        self.assertEqual(result.status, "denied")


if __name__ == "__main__":
    unittest.main()
