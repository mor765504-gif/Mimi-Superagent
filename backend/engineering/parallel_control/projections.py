"""Read-only evidence and bootstrap projections from canonical state."""
from dataclasses import dataclass
from .contracts import Contract, StateView, EvidenceRecord

@dataclass(frozen=True, kw_only=True)
class Projection(Contract):
    revision: int
    completion: str
    decision_refs: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    exceptions: tuple[str, ...] = ()
    evidence: tuple[EvidenceRecord, ...] = ()
    interpretation: str = ''

def project_state(view: StateView, *, now: float, summary: str = '', exceptions=(), index_budget_tokens: int = 30000) -> Projection:
    # Summary is annotation only. The index budget never truncates decisions or exceptions.
    notes=list(exceptions)
    expired=[e.evidence_id for e in view.evidence if e.valid_until is not None and e.valid_until<=now]
    notes.extend(f'evidence {ref} expired' for ref in expired)
    complete=bool(view.tasks) and all(t.state=='ACCEPTED' for t in view.tasks) and not expired and not view.blockers
    for task in view.tasks:
        valid=any(e.candidate_sha==task.spec.base_sha and e.outcome=='PASS' and e.output_refs
            and e.observed_at<=now and (e.valid_until is None or e.valid_until>now) for e in view.evidence)
        if not valid:
            complete=False
            notes.append(f'task {task.spec.task_id}: current candidate evidence missing')
    if any(op.state in ('ACCEPTED','RUNNING','UNKNOWN') for op in view.operations): complete=False
    decisions=tuple(dict.fromkeys((*view.decision_refs,*view.decisions,*(ref for task in view.tasks for ref in task.spec.decision_refs))))
    return Projection(revision=view.revision,completion='complete' if complete else 'partial',
        decision_refs=decisions,evidence_refs=tuple(e.evidence_id for e in view.evidence),exceptions=tuple(notes),
        evidence=view.evidence,interpretation=summary)
