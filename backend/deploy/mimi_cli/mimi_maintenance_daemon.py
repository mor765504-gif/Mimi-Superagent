"""Deterministic 7x24 maintenance trigger, deduplication, and circuit-breaker daemon.

Integrates with existing RoutineFeatures / Store / T0UnifiedController contracts:
- Zero second SQLite ledger (optional KB lookup opens maintenance.sqlite3 read-only).
- Zero second scheduler (processes explicit cycles / routine callbacks synchronously).
- Idle zero-token guard: healthy/empty/deduplicated/blocked cycles make zero LLM calls.
- Fingerprint deduplication: prevents duplicate task creation for the same defect.
- 2-round same-cause circuit breaker: blocks a lane (`BLOCKED`) after 2 rounds with
  the same cause and no new evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable, Iterable, Mapping, Sequence


TRIGGER_KINDS = frozenset(('health_probe', 'upstream_delta', 'regression_check'))
DEFAULT_CADENCE_SECONDS: dict[str, int] = {
    'health_probe': 600,       # 10 minutes (within 5-15 min policy)
    'upstream_delta': 3600,    # 1 hour
    'regression_check': 86400, # 24 hours (nightly)
}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@dataclass(frozen=True, kw_only=True)
class MaintenanceSignal:
    """Single deterministic observation from a probe, upstream check, or regression run."""

    trigger_kind: str
    source_id: str
    component: str
    ok: bool
    defect_code: str = ''
    summary: str = ''
    evidence_hash: str = ''
    lane: str = 'maintenance'
    observed_at: float = field(default_factory=time.time)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.trigger_kind not in TRIGGER_KINDS:
            raise ValueError(f'unsupported trigger_kind: {self.trigger_kind!r}')
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError('source_id_required')
        if not isinstance(self.component, str) or not self.component.strip():
            raise ValueError('component_required')
        if not isinstance(self.ok, bool):
            raise ValueError('ok_must_be_bool')
        if not self.ok and not (self.defect_code.strip() or self.summary.strip()):
            raise ValueError('failing_signal_requires_defect_code_or_summary')


def compute_defect_fingerprint(signal: MaintenanceSignal) -> str:
    """Stable SHA-256 fingerprint across trigger kind, component, and defect code."""
    payload = {
        'trigger_kind': signal.trigger_kind,
        'component': signal.component.strip(),
        'defect_code': signal.defect_code.strip() or signal.summary.strip(),
    }
    return _sha256_text(_canonical_json(payload))


def compute_evidence_hash(signal: MaintenanceSignal) -> str:
    """Digest of observed failure evidence to detect same-cause rounds without new evidence."""
    if signal.evidence_hash.strip():
        return signal.evidence_hash.strip()
    return _sha256_text(_canonical_json({
        'defect_code': signal.defect_code.strip(),
        'summary': signal.summary.strip(),
        'metadata': dict(signal.metadata),
    }))


@dataclass
class DefectRecord:
    """In-memory projection of an active or circuit-broken defect fingerprint."""

    fingerprint: str
    lane: str
    component: str
    defect_code: str
    rounds: int = 0
    last_evidence_hash: str = ''
    last_cycle_id: str | None = None
    status: str = 'OPEN'  # OPEN | DISPATCHED | BLOCKED | RESOLVED
    task_id: str | None = None
    last_observed_at: float = 0.0
    blocked_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            'fingerprint': self.fingerprint,
            'lane': self.lane,
            'component': self.component,
            'defect_code': self.defect_code,
            'rounds': self.rounds,
            'last_evidence_hash': self.last_evidence_hash,
            'last_cycle_id': self.last_cycle_id,
            'status': self.status,
            'task_id': self.task_id,
            'last_observed_at': self.last_observed_at,
            'blocked_reason': self.blocked_reason,
        }


def query_kb_readonly(kb_path: Path, *, component: str | None = None, limit: int = 10) -> dict[str, Any]:
    """Read-only lookup of maintenance KB metadata and matching risk/evidence rows."""
    resolved = Path(kb_path).expanduser().resolve(strict=True)
    conn = sqlite3.connect(resolved.as_uri() + '?mode=ro', uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        meta = {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM metadata').fetchall()}
        risks: list[dict[str, Any]] = []
        if component:
            rows = conn.execute(
                'SELECT risk_id, mechanism, priority, title, source_ref, initial_status '
                'FROM risk_observation WHERE source_ref LIKE ? OR title LIKE ? LIMIT ?',
                (f'%{component}%', f'%{component}%', max(1, int(limit))),
            ).fetchall()
            risks = [dict(r) for r in rows]
        return {'metadata': meta, 'matching_risks': risks}
    finally:
        conn.close()


class MaintenanceDaemon:
    """Deterministic 7x24 maintenance evaluator wired to existing control/routine ports.

    Never creates a second SQLite database and never starts a second scheduler loop.
    """

    def __init__(
        self,
        *,
        kb_path: Path | None = None,
        max_same_cause_rounds: int = 2,
        cadence_seconds: Mapping[str, int] | None = None,
        dispatch_fn: Callable[[MaintenanceSignal, str, dict[str, Any]], str | None] | None = None,
        llm_triage_fn: Callable[[MaintenanceSignal, dict[str, Any]], dict[str, Any]] | None = None,
        on_block_fn: Callable[[DefectRecord], None] | None = None,
        existing_task_fingerprints: Mapping[str, str] | None = None,
    ) -> None:
        if max_same_cause_rounds < 2:
            raise ValueError('max_same_cause_rounds_must_be_at_least_2')
        self.kb_path = Path(kb_path).resolve() if kb_path is not None else None
        self.max_same_cause_rounds = int(max_same_cause_rounds)
        self.cadence_seconds = dict(DEFAULT_CADENCE_SECONDS)
        if cadence_seconds:
            for k, v in cadence_seconds.items():
                if k not in TRIGGER_KINDS or int(v) < 1:
                    raise ValueError(f'invalid cadence for {k!r}')
                self.cadence_seconds[k] = int(v)
        self._dispatch_fn = dispatch_fn
        self._llm_triage_fn = llm_triage_fn
        self._on_block_fn = on_block_fn
        self._defects: dict[str, DefectRecord] = {}
        self._last_trigger_run: dict[str, float] = {}
        self._cycle_seq: int = 0
        self.llm_invocation_count: int = 0
        self.total_tokens_used: int = 0
        if existing_task_fingerprints:
            for fp, task_id in existing_task_fingerprints.items():
                self._defects[fp] = DefectRecord(
                    fingerprint=fp,
                    lane='maintenance',
                    component='hydrated',
                    defect_code='hydrated',
                    rounds=1,
                    status='DISPATCHED',
                    task_id=task_id,
                )

    def hydrate_from_store(self, store: Any, repo_id: str) -> int:
        """Seed deduplication index from open tasks in the existing single Store."""
        snap = store.snapshot(repo_id)
        hydrated = 0
        for task in snap.tasks:
            if task.state in ('ACCEPTED', 'CANCELLED'):
                continue
            for ref in task.spec.decision_refs:
                if isinstance(ref, str) and ref.startswith('maint-fp:'):
                    fp = ref.split(':', 1)[1]
                    if fp and fp not in self._defects:
                        self._defects[fp] = DefectRecord(
                            fingerprint=fp,
                            lane=task.spec.lane,
                            component=task.spec.goal[:64],
                            defect_code=fp[:12],
                            rounds=1,
                            status='BLOCKED' if task.state == 'BLOCKED' else 'DISPATCHED',
                            task_id=task.spec.task_id,
                        )
                        hydrated += 1
        return hydrated

    def due_triggers(self, *, now: float | None = None) -> list[str]:
        """Return deterministic trigger kinds due at `now` according to configured cadence."""
        ts = time.time() if now is None else float(now)
        due: list[str] = []
        for kind in ('health_probe', 'upstream_delta', 'regression_check'):
            last = self._last_trigger_run.get(kind)
            if last is None or (ts - last) >= self.cadence_seconds[kind]:
                due.append(kind)
        return due

    def record_trigger_run(self, trigger_kind: str, *, now: float | None = None) -> None:
        if trigger_kind not in TRIGGER_KINDS:
            raise ValueError(f'unsupported trigger_kind: {trigger_kind!r}')
        self._last_trigger_run[trigger_kind] = time.time() if now is None else float(now)

    def get_defect(self, fingerprint: str) -> DefectRecord | None:
        return self._defects.get(fingerprint)

    def blocked_lanes(self) -> list[dict[str, Any]]:
        return [d.to_dict() for d in self._defects.values() if d.status == 'BLOCKED']

    def _kb_context(self, component: str) -> dict[str, Any]:
        if self.kb_path is None or not self.kb_path.is_file():
            return {'metadata': {}, 'matching_risks': []}
        return query_kb_readonly(self.kb_path, component=component)

    def evaluate_signal(
        self,
        signal: MaintenanceSignal,
        *,
        cycle_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate one maintenance signal deterministically with idle zero-token guard."""
        self.record_trigger_run(signal.trigger_kind, now=signal.observed_at)
        fp = compute_defect_fingerprint(signal)

        if signal.ok:
            existing = self._defects.get(fp)
            if existing is not None and existing.status not in ('BLOCKED', 'RESOLVED'):
                existing.status = 'RESOLVED'
                existing.last_observed_at = signal.observed_at
            return {
                'action': 'IDLE_OK',
                'fingerprint': fp,
                'trigger_kind': signal.trigger_kind,
                'invoked_llm': False,
                'tokens_used': 0,
                'dispatched': False,
                'status': 'IDLE',
            }

        ev_hash = compute_evidence_hash(signal)
        eff_cycle = cycle_id or f'cycle-{self._cycle_seq + 1}'
        rec = self._defects.get(fp)

        if rec is not None:
            if rec.status == 'BLOCKED':
                rec.last_observed_at = signal.observed_at
                return {
                    'action': 'SKIPPED_BLOCKED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': 'BLOCKED',
                    'reason': rec.blocked_reason or 'circuit_breaker_open',
                }

            # Duplicate observation inside the exact same cycle: deduplicate without advancing rounds.
            if rec.last_cycle_id == eff_cycle:
                rec.last_observed_at = signal.observed_at
                return {
                    'action': 'DEDUPLICATED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': rec.status,
                }

            # New cycle observation for an existing defect:
            # 2-round same-cause circuit breaker when no new evidence is produced.
            same_cause_no_new_evidence = (
                bool(rec.last_evidence_hash) and ev_hash == rec.last_evidence_hash
            ) or (not rec.last_evidence_hash and rec.rounds >= 1)
            rec.rounds += 1
            rec.last_cycle_id = eff_cycle
            rec.last_observed_at = signal.observed_at
            if same_cause_no_new_evidence and rec.rounds >= self.max_same_cause_rounds:
                rec.status = 'BLOCKED'
                rec.blocked_reason = 'two_rounds_same_cause_no_new_evidence'
                if self._on_block_fn is not None:
                    self._on_block_fn(rec)
                return {
                    'action': 'CIRCUIT_BREAKER_BLOCKED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': 'BLOCKED',
                    'reason': rec.blocked_reason,
                }

            # New evidence arrived, but a task is already open -> deduplicate onto existing task.
            rec.last_evidence_hash = ev_hash
            if rec.status == 'DISPATCHED' and rec.task_id is not None:
                return {
                    'action': 'DEDUPLICATED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': 'DISPATCHED',
                }

        # First confirmed occurrence of this defect fingerprint.
        if rec is None:
            rec = DefectRecord(
                fingerprint=fp,
                lane=signal.lane,
                component=signal.component,
                defect_code=signal.defect_code or signal.summary[:64],
                rounds=1,
                last_evidence_hash=ev_hash,
                last_cycle_id=eff_cycle,
                status='OPEN',
                last_observed_at=signal.observed_at,
            )
            self._defects[fp] = rec

        kb_ctx = self._kb_context(signal.component)
        invoked_llm = False
        tokens_used = 0
        triage_result: dict[str, Any] = {'kb_context': kb_ctx}
        if self._llm_triage_fn is not None:
            triage_out = self._llm_triage_fn(signal, kb_ctx) or {}
            invoked_llm = True
            tokens_used = int(triage_out.get('tokens_used') or 0)
            self.llm_invocation_count += 1
            self.total_tokens_used += tokens_used
            triage_result['llm_triage'] = triage_out

        task_id = None
        if self._dispatch_fn is not None:
            task_id = self._dispatch_fn(signal, fp, triage_result)
        rec.task_id = task_id or f'maint-{fp[:12]}'
        rec.status = 'DISPATCHED'
        return {
            'action': 'DISPATCHED',
            'fingerprint': fp,
            'lane': rec.lane,
            'rounds': rec.rounds,
            'task_id': rec.task_id,
            'invoked_llm': invoked_llm,
            'tokens_used': tokens_used,
            'dispatched': True,
            'status': 'DISPATCHED',
        }

    def run_cycle(
        self,
        signals: Sequence[MaintenanceSignal] = (),
        *,
        probes: Sequence[Callable[[], MaintenanceSignal | Iterable[MaintenanceSignal]]] = (),
        cycle_id: str | None = None,
    ) -> dict[str, Any]:
        """Run one deterministic maintenance cycle across probes and explicit signals.

        Idle cycles (no probes/signals or all signals healthy) guarantee zero LLM calls.
        """
        self._cycle_seq += 1
        eff_cycle = cycle_id or f'cycle-{self._cycle_seq}'
        collected: list[MaintenanceSignal] = list(signals)
        for probe in probes:
            out = probe()
            if isinstance(out, MaintenanceSignal):
                collected.append(out)
            else:
                collected.extend(out)

        if not collected:
            return {
                'cycle_id': eff_cycle,
                'status': 'IDLE',
                'signals_evaluated': 0,
                'dispatched_count': 0,
                'deduplicated_count': 0,
                'blocked_count': 0,
                'invoked_llm': False,
                'tokens_used': 0,
                'results': [],
            }

        results = [self.evaluate_signal(sig, cycle_id=eff_cycle) for sig in collected]
        dispatched_count = sum(1 for r in results if r['action'] == 'DISPATCHED')
        dedup_count = sum(1 for r in results if r['action'] == 'DEDUPLICATED')
        blocked_count = sum(1 for r in results if r['action'] in ('CIRCUIT_BREAKER_BLOCKED', 'SKIPPED_BLOCKED'))
        tokens_used = sum(int(r['tokens_used']) for r in results)
        invoked_llm = any(r['invoked_llm'] for r in results)
        status = 'ACTIVE' if (dispatched_count or blocked_count or dedup_count) else 'IDLE'
        return {
            'cycle_id': eff_cycle,
            'status': status,
            'signals_evaluated': len(results),
            'dispatched_count': dispatched_count,
            'deduplicated_count': dedup_count,
            'blocked_count': blocked_count,
            'invoked_llm': invoked_llm,
            'tokens_used': tokens_used,
            'results': results,
        }

    def handle_routine_evidence(
        self,
        routine_features: Any,
        ref: Any,
        *,
        trigger_kind: str = 'health_probe',
        component: str = 'mimi-routine',
        services: Mapping[str, Any] | None = None,
        cycle_id: str | None = None,
    ) -> dict[str, Any]:
        """Bridge verified RoutineFeatures evidence into the deterministic maintenance cycle."""
        verified = routine_features.resolve_routine_evidence(ref, services=services)
        result_obj = verified.get('result') if isinstance(verified, Mapping) else {}
        text = str((result_obj or {}).get('text') or '')
        parsed: dict[str, Any] = {}
        if text.strip().startswith('{'):
            try:
                candidate = json.loads(text)
                if isinstance(candidate, dict):
                    parsed = candidate
            except ValueError:
                parsed = {}
        ok = bool(parsed.get('ok', True)) if parsed else ('DEFECT' not in text and 'FAIL' not in text)
        signal = MaintenanceSignal(
            trigger_kind=trigger_kind,
            source_id=f"routine:{verified.get('job_id', 'unknown')}:{verified.get('run_id', 'unknown')}",
            component=str(parsed.get('component') or component),
            ok=ok,
            defect_code=str(parsed.get('defect_code') or ('' if ok else 'ROUTINE_DEFECT')),
            summary=str(parsed.get('summary') or text[:240]),
            evidence_hash=str(parsed.get('evidence_hash') or verified.get('sha256') or ''),
            metadata={'job_id': verified.get('job_id'), 'run_id': verified.get('run_id')},
        )
        return self.run_cycle([signal], cycle_id=cycle_id)


def make_store_maintenance_callbacks(
    store: Any,
    authority: Any,
    *,
    controller_principal: str,
    repo_id: str,
    base_sha: str,
) -> tuple[Callable[[MaintenanceSignal, str, dict[str, Any]], str], Callable[[DefectRecord], None]]:
    """Wire MaintenanceDaemon dispatch/block transitions directly onto the single Store."""
    from engineering.parallel_control.contracts import (
        ControlRequest,
        RegisterTask,
        TaskSpec,
        Transition,
    )
    from engineering.parallel_control.authority import Grant

    def _dispatch(signal: MaintenanceSignal, fp: str, _triage: dict[str, Any]) -> str:
        task_id = f'MAINT-{fp[:12]}'
        snap = store.snapshot(repo_id)
        if any(t.spec.task_id == task_id for t in snap.tasks):
            return task_id
        auth_ref = f'maint:{task_id}'
        authority.bind_grant(Grant(
            grant_ref=auth_ref,
            principal_ref=controller_principal,
            repo_id=repo_id,
            actions=('register_task', 'transition'),
            task_ids=(task_id,),
        ))
        spec = TaskSpec(
            task_id=task_id,
            repo_id=repo_id,
            goal=f'[{signal.trigger_kind}] {signal.component}: {signal.defect_code or signal.summary}',
            acceptance_refs=('T0-04', 'T0-07'),
            base_sha=base_sha,
            auth_refs=(auth_ref,),
            lane=signal.lane,
            decision_refs=(f'maint-fp:{fp}',),
            assumption_status='observed',
        )
        ctx = authority.issue_context(controller_principal)
        res = store.dispatch(
            ControlRequest(
                request_id=f'maint-reg-{fp[:16]}',
                expected_revision=snap.revision,
                action='register_task',
                payload=RegisterTask(task=spec),
            ),
            ctx,
        )
        if res.status != 'ok':
            raise RuntimeError(f'maintenance_register_rejected: {res.status} ({res.reason})')
        snap2 = store.snapshot(repo_id)
        res2 = store.dispatch(
            ControlRequest(
                request_id=f'maint-ready-{fp[:16]}',
                expected_revision=snap2.revision,
                action='transition',
                payload=Transition(entity_kind='task', entity_id=task_id, state='READY'),
            ),
            ctx,
        )
        if res2.status != 'ok':
            raise RuntimeError(f'maintenance_ready_rejected: {res2.status} ({res2.reason})')
        return task_id

    def _on_block(rec: DefectRecord) -> None:
        if not rec.task_id:
            return
        snap = store.snapshot(repo_id)
        task = next((t for t in snap.tasks if t.spec.task_id == rec.task_id), None)
        if task is None or task.state in ('BLOCKED', 'ACCEPTED', 'CANCELLED'):
            return
        ctx = authority.issue_context(controller_principal)
        res = store.dispatch(
            ControlRequest(
                request_id=f'maint-block-{rec.fingerprint[:16]}-r{rec.rounds}',
                expected_revision=snap.revision,
                action='transition',
                payload=Transition(entity_kind='task', entity_id=rec.task_id, state='BLOCKED'),
            ),
            ctx,
        )
        if res.status != 'ok':
            raise RuntimeError(f'maintenance_block_rejected: {res.status} ({res.reason})')

    return _dispatch, _on_block
