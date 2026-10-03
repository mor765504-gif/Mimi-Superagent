"""Read-only P1 event projection and a single in-process event consumer.

No database writer, model invocation or diagnostic retries live here.
P1Monitor binds one host-managed consumer to a canonical exclusive P1 claim.
Replay P1 events on restart to derive dedup state.
Offline binding: payload_ref is an evidence_id (or an indexed decision_ref).
The socket adapter resolves request references through P1 event_payload only;
arbitrary payload files are never opened.
"""
from __future__ import annotations

from threading import RLock
from .contracts import ControlResult, Event, StateView

IncidentProposal = ControlResult
CATEGORIES = frozenset(("PRODUCT_DEFECT", "ENVIRONMENT", "TEST_HARNESS",
                        "EXTERNAL_TRANSIENT", "STALE_STATE"))


def classify_event(event: Event, view: StateView) -> IncidentProposal | None:
    """Classify new evidence only; deduplication belongs to EventConsumer.

    An event category is an observation label, not proof of a product defect.
    Evidence references and model explanation remain separate from execution facts.
    Already indexed decisions resolve F14 without asking the user again.
    """
    if not isinstance(event, Event) or not isinstance(view, StateView):
        raise TypeError("expected P1 Event and StateView")
    kind = event.event_type.upper()
    if kind == "DECISION_REQUIRED":
        if event.payload_ref in view.decision_refs or event.payload_ref in view.decisions:
            return IncidentProposal(status="ok", revision=view.revision, data={
                "incident_id": event.incident_id, "action": "use_existing_decision",
                "decision_ref": event.payload_ref, "diagnostic_required": False,
                "category": "EXISTING_DECISION", "evidence_refs": ()})
        # Absence of a resolved decision ref is not a license to re-ask a user.
        return None
    if not event.incident_id or not event.payload_ref:
        return None
    evidence = next((e for e in view.evidence if e.evidence_id == event.payload_ref), None)
    if evidence is None:
        return None
    if kind == "RECORD_EVIDENCE":
        if evidence.outcome.upper() not in ("FAIL", "FAILED", "UNKNOWN", "BLOCKED"):
            return None
        kind = "UNCLASSIFIED"  # process failure is not automatically PRODUCT_DEFECT
    elif kind not in CATEGORIES:
        return None
    return IncidentProposal(status="ok", revision=view.revision,
                            evidence_refs=(evidence.evidence_id,), data={
        "incident_id": event.incident_id, "category": kind,
        "action": "diagnose", "diagnostic_required": True,
        "evidence_refs": (evidence.evidence_id,), "event_id": event.event_id,
        "occurred_at": event.occurred_at, "observed_at": event.observed_at,
        "mechanical_outcome": evidence.outcome})


class EventConsumer:
    """Disposable, serial derived projection. Rebuild from P1, never save as ledger.

    Concurrent submissions to this instance are serialized. New evidence updates
    an existing incident without creating another diagnostic session. Replaying
    history produces no notifications. P1/host owns durable delivery/exclusivity.
    """
    def __init__(self):
        self._lock = RLock()
        self._events: dict[str, Event] = {}
        self._incidents: dict[str, set[str]] = {}
        self._decisions: set[str] = set()

    def consume(self, event: Event, view: StateView) -> IncidentProposal | None:
        with self._lock:
            if event.event_id in self._events:
                if self._events[event.event_id] != event:
                    raise ValueError("conflicting canonical event identity")
                return None
            proposal = classify_event(event, view)
            # Do not mark unresolved refs consumed: a later snapshot can resolve them.
            if proposal is None:
                return None
            self._events[event.event_id] = event
            data = dict(proposal.data)
            if data["action"] == "use_existing_decision":
                ref = data["decision_ref"]
                if ref in self._decisions:
                    return None
                self._decisions.add(ref)
                return proposal
            incident = data["incident_id"]
            seen = self._incidents.setdefault(incident, set())
            fresh = tuple(ref for ref in proposal.evidence_refs if ref not in seen)
            if not fresh:
                return None
            if seen:
                data.update(action="update_incident", diagnostic_required=False)
            seen.update(fresh)
            data["evidence_refs"] = fresh
            return IncidentProposal(status=proposal.status, revision=proposal.revision,
                                    data=data, evidence_refs=fresh)

    def replay(self, events: list[Event], view: StateView) -> None:
        """Fold historical events in canonical seq order, without notifying."""
        with self._lock:
            for event in sorted(events, key=lambda e: e.seq):
                self.consume(event, view)


class P1Monitor:
    """Host-owned socket adapter; P1 atomically grants the consumer's attempt.

    Host provisioning registers a read-only task with the named exclusive resource
    and a distinct EXECUTOR runner for each managed consumer. Only a C0/C1 channel
    can acquire it; Luna receives neither that channel nor this adapter. P1's
    resource lifetime is an attempt lifetime, not a TTL. Host-confirmed stop must
    precede release/reassignment. This remains ADVISORY against same-UID bypass.
    Cursor/dedup sets are disposable: replay a canonical event sequence boundary
    on restart. No second ledger, durable notification guarantee or model calls.
    """
    def __init__(self, client, repo_id, task_id, runner_ref, resource):
        from .contracts import ResourceClaim
        if not isinstance(resource, ResourceClaim) or resource.mode != "exclusive":
            raise ValueError("host-bound exclusive monitor resource required")
        if not all(isinstance(v, str) and v for v in (repo_id, task_id, runner_ref)):
            raise ValueError("host-bound monitor identity required")
        self.client, self.repo_id, self.task_id = client, repo_id, task_id
        self.runner_ref, self.resource = runner_ref, resource
        self.attempt_id = None
        self.through_seq = 0
        self._consumer = EventConsumer()
        self._adapter_lock = RLock()

    def acquire(self, request_id, expected_revision):
        """Claim the predeclared task and exclusive resource in one P1 transaction.

        A stale revision is returned unchanged, not silently retried. Request IDs
        belong to the host launcher; replaying an accepted request must never be
        used to launch a second consumer for an already running attempt.
        """
        from .contracts import ClaimTask, ControlRequest
        with self._adapter_lock:
            view = self.client.snapshot(self.repo_id)
            task = next((t for t in view.tasks if t.spec.task_id == self.task_id), None)
            if (self.attempt_id is not None or task is None or task.spec.write_set
                    or self.resource not in task.spec.resource_claims):
                return ControlResult(status="denied", revision=view.revision, data={},
                                     reason="monitor needs an unclaimed read-only task with its exclusive resource")
            result = self.client.dispatch(ControlRequest(request_id=request_id,
                expected_revision=expected_revision, action="claim",
                payload=ClaimTask(task_id=self.task_id, runner_ref=self.runner_ref)))
            if result.status == "ok":
                self.attempt_id = result.data["attempt_id"]
                self._view_with_lease()
            return result

    def _view_with_lease(self):
        view = self.client.snapshot(self.repo_id)
        attempt = next((a for a in view.attempts if a.attempt_id == self.attempt_id), None)
        if (attempt is None or attempt.task_id != self.task_id or attempt.runner_ref != self.runner_ref
                or attempt.state not in ("RESERVED", "STARTING", "RUNNING")
                or not any(c.owner_ref == self.attempt_id and c.claim == self.resource for c in view.claims)):
            raise PermissionError("monitor does not own an active P1 exclusive consumer claim")
        return view

    def _resolve_event(self, event, view):
        from dataclasses import replace
        from .contracts import EvidenceRecord, from_wire, to_wire
        if event.event_type.upper() == "DECISION_REQUIRED":
            return event  # StateView contains the canonical indexed decision references.
        if (not event.incident_id or not event.payload_ref
                or event.event_type.upper() not in CATEGORIES | {"RECORD_EVIDENCE"}):
            return event
        ref, visited = event.payload_ref, set()
        while ref not in visited and len(visited) < 8:
            visited.add(ref)
            payload = self.client.event_payload(ref)
            if payload.get("action") in ("record_evidence", "append_observation"):
                payload = payload["payload"]
            if "evidence" in payload:
                record = from_wire(EvidenceRecord, to_wire(payload["evidence"]))
                if record not in view.evidence:
                    raise ValueError("resolved event evidence not in canonical snapshot")
                # Projection only: the original event stored by P1 is unchanged.
                return replace(event, payload_ref=record.evidence_id)
            ref = payload.get("payload_ref")
            if not isinstance(ref, str) or not ref:
                break
        raise ValueError("unresolved or cyclic canonical event payload")

    def poll(self, limit=100):
        """Consume one bounded page. Empty means no newly actionable evidence."""
        with self._adapter_lock:
            self._view_with_lease()
            events = self.client.events(self.through_seq, limit)
            view = self._view_with_lease()
            resolved = [self._resolve_event(e, view) for e in events]
            # Do not advance or partially fold a page with unresolved payloads.
            self._view_with_lease()
            proposals = []
            for event in resolved:
                result = self._consumer.consume(event, view)
                if result is not None:
                    proposals.append(result)
                self.through_seq = event.seq
            return tuple(proposals)

    def replay(self, through_seq, limit=100):
        """Rebuild without notifications through a known canonical event boundary."""
        if type(through_seq) is not int or through_seq < 0:
            raise ValueError("canonical sequence boundary required")
        with self._adapter_lock:
            projection, cursor = EventConsumer(), 0
            self._view_with_lease()
            while cursor < through_seq:
                page = self.client.events(cursor, limit)
                page = [e for e in page if e.seq <= through_seq]
                if not page:
                    raise ValueError("replay boundary is not present in canonical stream")
                view = self._view_with_lease()
                projection.replay([self._resolve_event(e, view) for e in page], view)
                cursor = page[-1].seq
            self._view_with_lease()
            self._consumer, self.through_seq = projection, cursor
