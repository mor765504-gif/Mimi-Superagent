"""Host-stamped ResultCapsule lifecycle & independent verification (MGRS G13 / mgrs-result/1).

Workers produce raw outputs; ONLY the host stamps authority_generation,
requirement_revision, rendering_digest, and evidence_level. Promotion to
ACCEPTED requires stepping sequentially DURABLE -> ROUTED -> CONSUMED -> ACCEPTED
with a named independent verifier.
"""
from __future__ import annotations

import secrets
from typing import Any, Callable, Mapping, Optional

from .contracts import AuthorityContext, CapsuleStage, EvidenceLevel, ResultCapsule


class CapsuleBuilder:
    """Host-owned factory that prevents workers from forging verified/accepted capsules."""

    @staticmethod
    def create_durable(
        *,
        task_id: str,
        requirement_revision: int,
        authority: AuthorityContext,
        summary: str,
        payload: Mapping[str, Any],
        evidence_level: EvidenceLevel = EvidenceLevel.CONTROLLED_CANDIDATE,
        rendering_digest: Optional[str] = None,
        artifacts: tuple[str, ...] = (),
    ) -> ResultCapsule:
        if evidence_level == EvidenceLevel.PRODUCTION and not artifacts:
            raise ValueError("production_evidence_requires_verifiable_artifacts")
        return ResultCapsule(
            capsule_id="cap_" + secrets.token_hex(8),
            task_id=task_id,
            requirement_revision=requirement_revision,
            authority_generation=authority.authority_generation,
            summary=summary,
            payload=dict(payload),
            evidence_level=evidence_level,
            stage=CapsuleStage.DURABLE,
            verifier_id=None,
            rendering_digest=rendering_digest,
            artifacts=tuple(artifacts),
        )


def route_capsule(capsule: ResultCapsule) -> ResultCapsule:
    return capsule.advance_stage(CapsuleStage.ROUTED)


def consume_capsule(capsule: ResultCapsule) -> ResultCapsule:
    return capsule.advance_stage(CapsuleStage.CONSUMED)


def verify_and_accept_capsule(
    capsule: ResultCapsule,
    *,
    verifier_id: str,
    verifier_fn: Callable[[ResultCapsule], bool],
    expected_requirement_revision: Optional[int] = None,
    expected_authority_generation: Optional[int] = None,
) -> ResultCapsule:
    """Independently verify a CONSUMED capsule before advancing it to ACCEPTED."""
    if capsule.stage != CapsuleStage.CONSUMED:
        raise ValueError(
            f"capsule_must_be_consumed_before_acceptance: got {capsule.stage.value}"
        )
    if expected_requirement_revision is not None and capsule.requirement_revision != expected_requirement_revision:
        raise ValueError(
            f"stale_capsule_requirement_revision: {capsule.requirement_revision} != {expected_requirement_revision}"
        )
    if expected_authority_generation is not None and capsule.authority_generation != expected_authority_generation:
        raise ValueError(
            f"stale_capsule_authority_generation: {capsule.authority_generation} != {expected_authority_generation}"
        )
    if not verifier_fn(capsule):
        raise ValueError(f"capsule_verification_failed: verifier={verifier_id}")
    return capsule.advance_stage(CapsuleStage.ACCEPTED, verifier_id=verifier_id)
