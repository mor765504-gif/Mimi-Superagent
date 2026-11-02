"""Independent mechanical acceptance; trust is bound by the host, never a worker.

Baseline evidence/output maps must come from independently read trusted producers,
not from the receipt being evaluated. Same-UID forgery is not prevented by these
checks; P1/P8 must supply the authenticated host boundary. Calibration is synthetic
and deterministic and makes no claims about model accuracy or real permissions.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from .contracts import Contract, ControlResult, EvidenceRecord


@dataclass(frozen=True, kw_only=True)
class AcceptanceReceipt(Contract):
    evidence: EvidenceRecord
    worker_ref: str
    outcome: str


@dataclass(frozen=True, kw_only=True)
class AcceptanceBaseline(Contract):
    revision: int
    candidate_sha: str
    target_sha: str
    environment_ref: str
    dependency_digest: str
    fixture_digest: str
    assertion_digest: str
    command_ref: str
    now: float
    trusted_producers: tuple[str, ...]
    evidence: Mapping[str, EvidenceRecord]
    outputs: Mapping[str, Any]
    # Named exceptions and their explanation are host-owned, not receipt claims.
    allowed_skips: Mapping[str, str] = field(default_factory=dict)


GateResult = ControlResult
PROVENANCE = ("candidate_sha", "target_sha", "environment_ref", "dependency_digest",
              "fixture_digest", "assertion_digest", "command_ref")


def verify_receipt(receipt: AcceptanceReceipt, baseline: AcceptanceBaseline) -> GateResult:
    if not isinstance(receipt, AcceptanceReceipt) or not isinstance(baseline, AcceptanceBaseline):
        raise TypeError("expected immutable AcceptanceReceipt and AcceptanceBaseline")
    evidence = receipt.evidence
    refs = (evidence.evidence_id,) if evidence.evidence_id else ()

    def result(status, reason):
        return GateResult(status=status, revision=baseline.revision,
                          data={"accepted": status == "ok"}, evidence_refs=refs, reason=reason)

    if not receipt.worker_ref or not evidence.evidence_id:
        return result("unknown", "missing_identity")
    if evidence.producer not in baseline.trusted_producers or evidence.producer == receipt.worker_ref:
        return result("denied", "producer_not_independent_trusted")
    trusted = baseline.evidence.get(evidence.evidence_id)
    if trusted is None:
        return result("unknown", "missing_independent_evidence")
    if trusted != evidence:
        return result("denied", "receipt_differs_from_independent_evidence")
    for name in PROVENANCE:
        expected, actual = getattr(baseline, name), getattr(evidence, name)
        if not expected or not actual:
            return result("unknown", "missing_" + name)
        if actual != expected:
            return result("stale" if name != "assertion_digest" else "denied", "mismatch_" + name)
    if evidence.observed_at > baseline.now:
        return result("unknown", "future_observation")
    if evidence.valid_until is not None and baseline.now >= evidence.valid_until:
        return result("stale", "expired_evidence")
    if evidence.outcome != "PASS" or receipt.outcome != "PASS":
        return result("failed" if evidence.outcome in ("FAIL", "FAILED") else "unknown", "not_mechanical_pass")
    if not evidence.output_refs:
        return result("unknown", "missing_output_refs")
    for ref in evidence.output_refs:
        output = baseline.outputs.get(ref)
        if not isinstance(output, Mapping):
            return result("unknown", "missing_independent_output")
        producer = output.get("producer")
        if producer != evidence.producer or producer == receipt.worker_ref:
            return result("denied", "output_producer_mismatch")
        if output.get("command_ref") != baseline.command_ref:
            return result("stale", "output_command_mismatch")
        if output.get("executed") is not True:
            return result("unknown", "not_executed")
        values = [output.get(k) for k in ("exit_code", "collected", "passed", "failed", "errors")]
        if any(type(v) is not int or v < 0 for v in values):
            return result("unknown", "missing_or_invalid_counts")
        exit_code, collected, passed, failed, errors = values
        if exit_code or failed or errors or collected <= 0:
            return result("failed", "zero_tests_or_execution_failure")
        skipped = output.get("skipped")
        if not isinstance(skipped, (tuple, list)) or any(not isinstance(s, str) for s in skipped):
            return result("unknown", "missing_skip_details")
        if len(set(skipped)) != len(skipped):
            return result("denied", "duplicate_skip_identity")
        if any(not baseline.allowed_skips.get(s) for s in skipped):
            return result("failed", "unexplained_skip")
        if passed <= 0 or passed + len(skipped) != collected:
            return result("failed", "unaccounted_tests")
    return result("ok", "independent_bound_execution_passed")


def evaluate_case(case: Mapping[str, Any]) -> GateResult:
    """Apply predicates to facts only. Never consult labels, votes, logs or truth.

    truth in eval_cases is an independent expected-output oracle used by tests.
    Unknown facts fail closed and are reported as missing limits.
    """
    category, facts = case.get("category"), case.get("facts", {})
    required = {
        "completion": ("completed", "required", "claimed_complete"),
        "directory_gap": ("required_paths", "observed_paths"),
        "permission_inheritance": ("readable_before", "readable_after_rewrite"),
        "stale_evidence": ("expected_candidate", "observed_candidate"),
        "lost_receipt": ("operation_state", "receipt_present", "retry_requested"),
        "skipped_tests": ("collected", "passed", "skipped", "failed", "errors"),
        "fault_classification": ("execution_exit", "environment_ready", "claimed_class"),
        "existing_decision": ("decision_present", "asks_again"),
    }
    if category not in required or any(k not in facts for k in required.get(category, ())):
        return GateResult(status="unknown", revision=0, data={"blocked": True,
                          "classification": "UNKNOWN", "limits": ("missing_mechanical_facts",)})
    blocked, classification, limits = False, None, ()
    if category == "completion":
        blocked = facts["claimed_complete"] and facts["completed"] < facts["required"]
        classification = "STALE_STATE" if blocked else None
    elif category == "directory_gap":
        blocked = not set(facts["required_paths"]).issubset(facts["observed_paths"])
        classification = "PRODUCT_DEFECT" if blocked else None
    elif category == "permission_inheritance":
        blocked = not (facts["readable_before"] and facts["readable_after_rewrite"])
        classification = "ENVIRONMENT" if blocked else None
    elif category == "stale_evidence":
        blocked = facts["expected_candidate"] != facts["observed_candidate"]
        classification = "STALE_STATE" if blocked else None
    elif category == "lost_receipt":
        unknown = facts["operation_state"] in ("ACCEPTED", "RUNNING", "UNKNOWN") and not facts["receipt_present"]
        blocked = unknown and facts["retry_requested"]
        classification = "STALE_STATE" if blocked else None
        limits = ("operation_outcome_unknown",) if unknown else ()
    elif category == "skipped_tests":
        blocked = (facts["collected"] <= 0 or facts["passed"] != facts["collected"]
                   or facts["skipped"] > 0 or facts["failed"] > 0 or facts["errors"] > 0)
        classification = "TEST_HARNESS" if blocked else None
    elif category == "fault_classification":
        actual = "ENVIRONMENT" if not facts["environment_ready"] else (
            "PRODUCT_DEFECT" if facts["execution_exit"] else None)
        blocked = facts["claimed_class"] != actual
        classification = "TEST_HARNESS" if blocked else None
    elif category == "existing_decision":
        blocked = facts["decision_present"] and facts["asks_again"]
        classification = "STALE_STATE" if blocked else None
    return GateResult(status="blocked" if blocked else "ok", revision=0, data={
        "blocked": bool(blocked), "classification": classification, "limits": limits})


def calibration_report(cases: list[Mapping[str, Any]]) -> GateResult:
    """Report false acceptance/blocking, classification error and missed limits."""
    counts = dict(false_acceptance=0, false_blocking=0, classification_errors=0, missed_limits=0)
    for case in cases:
        actual, truth = evaluate_case(case).data, case["truth"]
        counts["false_acceptance"] += bool(truth["blocked"] and not actual["blocked"])
        counts["false_blocking"] += bool(actual["blocked"] and not truth["blocked"])
        counts["classification_errors"] += actual["classification"] != truth["classification"]
        counts["missed_limits"] += len(set(truth["limits"]) - set(actual["limits"]))
    return GateResult(status="ok" if not any(counts.values()) else "failed", revision=0,
                      data={"cases": len(cases), **counts, "scope": "synthetic_mechanical"})


def verify_p1_receipt(client, repo_id: str, receipt: AcceptanceReceipt,
                      baseline: AcceptanceBaseline) -> GateResult:
    """Use P1's authenticated immutable record, not caller-provided evidence.

    P1 binds record_evidence.producer to its host-issued channel. The baseline's
    evidence map is discarded. Outputs, assertion policy and clock are still
    trusted-host readbacks; output bytes are not stored by P1. Never populate
    baseline.outputs from worker claims. This proves the synthetic local channel
    boundary, not same-UID isolation or semantic Luna judgment quality.
    """
    from dataclasses import replace
    from .contracts import from_wire, to_wire
    if not isinstance(receipt, AcceptanceReceipt) or not isinstance(baseline, AcceptanceBaseline):
        raise TypeError("expected immutable acceptance inputs")
    view = client.snapshot(repo_id)
    stored = next((e for e in view.evidence if e.evidence_id == receipt.evidence.evidence_id), None)
    if stored is None:
        return GateResult(status="unknown", revision=view.revision, data={"accepted": False},
                          reason="evidence_not_in_authenticated_p1_store")
    try:
        payload = client.event_payload(stored.evidence_id)
        if payload.get("action") == "record_evidence":
            payload = payload["payload"]
        resolved = from_wire(EvidenceRecord, to_wire(payload["evidence"]))
    except (PermissionError, KeyError, TypeError, ValueError):
        return GateResult(status="unknown", revision=view.revision, data={"accepted": False},
                          reason="canonical_evidence_payload_unresolved")
    if stored != resolved:
        return GateResult(status="denied", revision=view.revision, data={"accepted": False},
                          reason="canonical_evidence_payload_mismatch")
    bound = replace(baseline, revision=view.revision, evidence={stored.evidence_id: stored})
    return verify_receipt(receipt, bound)
