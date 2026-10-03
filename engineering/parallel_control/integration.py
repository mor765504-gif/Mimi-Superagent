"""Single-candidate, host-bound integration; final writes belong exclusively to P3.

Construct this object with a trusted repository binding, fixed checks and impact
coverage. It never fetches/pushes or updates main itself. The finalizer binding
must use a sink CAS on target_sha (or retain manual final confirmation); a local
preflight alone is not an atomic GitHub PR merge gate. P8 owns the public wrapper
and P1 evidence persistence; this object holds only short-lived candidate runs.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Callable
import uuid
from .contracts import Contract, EvidenceRecord, HostContext, Operation, relative_path
from .effects import EffectPort, EffectRejected
from .evidence import _overlap
from .target_guard import TargetBusy


@dataclass(frozen=True, kw_only=True)
class CheckSpec(Contract):
    command_ref: str
    argv: tuple[str, ...]
    assertion_digest: str
    kind: str = 'test'
    valid_until: float | None = None

    def __post_init__(self):
        super().__post_init__()
        if (not self.command_ref or not self.assertion_digest or not self.argv
                or self.kind not in ('test', 'smoke') or not Path(self.argv[0]).is_absolute()):
            raise ValueError('fixed host argv, assertion and check kind required')


@dataclass(frozen=True, kw_only=True)
class ImpactSpec(Contract):
    write_set: tuple[str, ...]
    checks: tuple[CheckSpec, ...]
    environment_ref: str
    dependency_digest: str
    fixture_digest: str
    shared_paths: tuple[str, ...] = ()
    registered_shared_paths: tuple[str, ...] = ()
    interface_paths: tuple[str, ...] = ()
    counterpart_smoke_refs: tuple[str, ...] = ()

    def __post_init__(self):
        super().__post_init__()
        for name in ('write_set', 'shared_paths', 'registered_shared_paths', 'interface_paths'):
            object.__setattr__(self, name, tuple(relative_path(p) for p in getattr(self, name)))


@dataclass(frozen=True, kw_only=True)
class CandidateRun:
    run_id: str
    base_sha: str
    candidate_sha: str
    target_sha: str
    combined_sha: str | None
    worktree: Path | None
    impact: ImpactSpec
    status: str
    reason: str | None = None
    output_refs: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class IntegrationReceipt:
    status: str
    run_id: str
    candidate_sha: str | None
    target_sha: str
    evidence_refs: tuple[str, ...] = ()
    reason: str | None = None
    result_refs: tuple[str, ...] = ()


class Integration:
    def __init__(self, repo: Path, *, repo_id: str, controller_epoch: int,
                 clock: Callable[[], float] = time.time):
        self.repo, self.repo_id, self.controller_epoch = repo.resolve(), repo_id, controller_epoch
        self._clock = clock
        self._runs: dict[str, CandidateRun] = {}
        self._records: dict[str, tuple[EvidenceRecord, ...]] = {}
        self._receipts: dict[str, IntegrationReceipt] = {}
        self._pending: set[str] = set()
        self._active: str | None = None
        self._temp = tempfile.TemporaryDirectory(prefix='p6-integration-')
        self._root = Path(self._temp.name)
        self._port: EffectPort | None = None
        self._atomic_compare_and_swap = False
        self._operation_for: Callable[[CandidateRun, HostContext], Operation] | None = None

    def _git(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(['git', '-C', str(cwd or self.repo),
                               '-c', 'core.hooksPath=/dev/null',
                               '-c', 'user.name=P6 integration',
                               '-c', 'user.email=p6@example.invalid', *args],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def _head(self) -> str:
        result = self._git('rev-parse', '--verify', 'refs/heads/main^{commit}')
        if result.returncode:
            raise ValueError(result.stderr.strip())
        return result.stdout.strip()

    @staticmethod
    def _covered(path: str, scopes: tuple[str, ...]) -> bool:
        return any(path == scope or path.startswith(scope.rstrip('/') + '/') or scope == '.' for scope in scopes)

    def _scope_reason(self, paths: tuple[str, ...], impact: ImpactSpec) -> str | None:
        if any(not self._covered(p, impact.write_set) for p in paths):
            return 'changed path outside authorized write_set'
        if any(any(_overlap(p, shared) for shared in impact.shared_paths)
               and not self._covered(p, impact.registered_shared_paths) for p in paths):
            return 'shared schema/configuration change unregistered'
        smoke_refs = {c.command_ref for c in impact.checks if c.kind == 'smoke'}
        if (not smoke_refs or not any(c.kind == 'test' for c in impact.checks)
                or len({c.command_ref for c in impact.checks}) != len(impact.checks)):
            return 'affected tests and critical smoke checks required with unique command refs'
        if any(_overlap(p, interface) for p in paths for interface in impact.interface_paths):
            if not impact.counterpart_smoke_refs or not set(impact.counterpart_smoke_refs) <= smoke_refs:
                return 'interface counterpart smoke missing'
        return None

    def prepare_candidate(self, base_sha: str, candidate_sha: str, impact: ImpactSpec) -> CandidateRun:
        identity = uuid.uuid4().hex
        target = self._head()
        combined, worktree, refs = None, None, ()
        status, reason = 'ok', None
        if self._active is not None:
            status, reason = 'blocked', 'single candidate already active'
        else:
            for sha in (base_sha, candidate_sha):
                resolved = self._git('rev-parse', '--verify', sha + '^{commit}')
                if resolved.returncode or resolved.stdout.strip() != sha:
                    status, reason = 'denied', 'full immutable commit SHA required'
                    break
            if status == 'ok' and any(self._git('merge-base', '--is-ancestor', base_sha, sha).returncode
                                      for sha in (candidate_sha, target)):
                status, reason = 'denied', 'base must be ancestor of candidate and target'
            if status == 'ok':
                delta = self._git('diff', '--name-only', '--no-renames', '-z', base_sha, candidate_sha)
                paths = tuple(delta.stdout.rstrip('\0').split('\0')) if delta.stdout else ()
                reason = self._scope_reason(paths, impact)
                if reason:
                    status = 'denied'
            if status == 'ok':
                directory = self._root / identity
                directory.mkdir()
                worktree = directory / 'tree'
                added = self._git('worktree', 'add', '--detach', str(worktree), target)
                merged = (self._git('merge', '--no-ff', '--no-edit', candidate_sha, cwd=worktree)
                          if added.returncode == 0 else added)
                output = directory / 'prepare.txt'
                output.write_text(added.stdout + added.stderr + merged.stdout + merged.stderr)
                refs = (str(output),)
                if merged.returncode:
                    status, reason = 'failed', 'candidate combination failed; preserve conflict evidence'
                else:
                    combined = self._git('rev-parse', 'HEAD', cwd=worktree).stdout.strip()
                    # Also check the actual combination's delta, including merge resolutions.
                    delta = self._git('diff', '--name-only', '--no-renames', '-z', target, combined)
                    paths = tuple(delta.stdout.rstrip('\0').split('\0')) if delta.stdout else ()
                    reason = self._scope_reason(paths, impact)
                    if reason:
                        status = 'denied'
        run = CandidateRun(run_id=identity, base_sha=base_sha, candidate_sha=candidate_sha,
                           target_sha=target, combined_sha=combined, worktree=worktree,
                           impact=impact, status=status, reason=reason, output_refs=refs)
        self._runs[identity] = run
        if status == 'ok':
            self._active = identity
        return run

    def _tree_matches(self, run: CandidateRun) -> bool:
        if run.worktree is None or run.combined_sha is None:
            return False
        head = self._git('rev-parse', 'HEAD', cwd=run.worktree)
        dirty = self._git('status', '--porcelain', cwd=run.worktree)
        return (head.returncode == dirty.returncode == 0
                and head.stdout.strip() == run.combined_sha and not dirty.stdout)

    def verify_candidate(self, run: CandidateRun) -> list[EvidenceRecord]:
        if self._runs.get(run.run_id) != run:
            raise ValueError('candidate run binding changed or unissued')
        if run.status != 'ok':
            return []
        if self._active != run.run_id:
            raise ValueError('candidate no longer owns the active queue slot')
        if run.run_id in self._pending or run.run_id in self._receipts:
            raise ValueError('finalization already started')
        if not self._tree_matches(run):
            raise ValueError('worktree no longer matches prepared combination')
        records = []
        for check in run.impact.checks:
            evidence_id = uuid.uuid4().hex
            output = run.worktree.parent / (evidence_id + '.txt')
            with output.open('w') as stream:
                try:
                    result = subprocess.run(check.argv, cwd=run.worktree, stdin=subprocess.DEVNULL,
                                            stdout=stream, stderr=subprocess.STDOUT,
                                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
                    outcome = 'PASS' if result.returncode == 0 and self._tree_matches(run) else 'FAIL'
                except OSError as exc:
                    stream.write(str(exc))
                    outcome = 'FAIL'
            records.append(EvidenceRecord(
                evidence_id=evidence_id, producer='p6.verify', candidate_sha=run.combined_sha,
                target_sha=run.target_sha, environment_ref=run.impact.environment_ref,
                dependency_digest=run.impact.dependency_digest, fixture_digest=run.impact.fixture_digest,
                assertion_digest=check.assertion_digest, command_ref=check.command_ref,
                observed_at=self._clock(), outcome=outcome, output_refs=(str(output),),
                valid_until=check.valid_until))
        self._records[run.run_id] = tuple(records)
        if any(e.outcome != 'PASS' for e in records):
            self._active = None
        return records

    def _evidence_matches(self, run: CandidateRun) -> bool:
        records = self._records.get(run.run_id, ())
        if len(records) != len(run.impact.checks) or not records:
            return False
        return all(
            e.candidate_sha == run.combined_sha and e.target_sha == run.target_sha
            and e.environment_ref == run.impact.environment_ref
            and e.dependency_digest == run.impact.dependency_digest
            and e.fixture_digest == run.impact.fixture_digest
            and e.assertion_digest == check.assertion_digest and e.command_ref == check.command_ref
            and e.valid_until == check.valid_until and e.producer == 'p6.verify'
            and e.observed_at <= self._clock()
            and (e.valid_until is None or self._clock() < e.valid_until)
            for e, check in zip(records, run.impact.checks))

    def finalize_candidate(self, run_id: str, ctx: HostContext) -> IntegrationReceipt:
        run = self._runs[run_id]
        records = self._records.get(run_id, ())
        def receipt(status, reason=None, result_refs=()):
            return IntegrationReceipt(status=status, run_id=run_id, candidate_sha=run.combined_sha,
                                      target_sha=run.target_sha, evidence_refs=tuple(e.evidence_id for e in records),
                                      reason=reason, result_refs=result_refs)
        if ctx.repo_id != self.repo_id or ctx.controller_epoch != self.controller_epoch:
            return receipt('denied', 'controller epoch or repository mismatch')
        if run_id in self._receipts:
            return self._receipts[run_id]
        if run_id in self._pending:
            # Same operation only: an accepted/uncertain sink is never blindly relaunched.
            try:
                effect = self._port.reconcile(run_id)
            except (EffectRejected, TargetBusy, OSError) as exc:
                return receipt('unknown', str(exc))
        else:
            if run.status != 'ok':
                return receipt('blocked', run.reason)
            if self._port is not None and not self._atomic_compare_and_swap:
                return receipt('blocked', 'manual final confirmation required')
            if self._head() != run.target_sha or not self._tree_matches(run):
                if self._active == run_id:
                    self._active = None
                return receipt('stale', 'STALE_CANDIDATE')
            if not records or any(e.outcome != 'PASS' for e in records):
                return receipt('blocked', 'verification missing or failed; no unique bad candidate inferred')
            if not self._evidence_matches(run):
                if self._active == run_id:
                    self._active = None
                return receipt('stale', 'STALE_CANDIDATE')
            if self._active != run_id:
                return receipt('blocked', 'candidate no longer owns the active queue slot')
            if self._port is None:
                return receipt('blocked', 'host P3 finalizer binding required')
            op = self._operation_for(run, ctx)
            if (op.op_id != run_id or op.expected_target_version != run.target_sha
                    or op.grant_ref != ctx.grant_ref):
                return receipt('denied', 'finalizer operation binding mismatch')
            try:
                prepared = self._port.prepare(op, ctx)
                self._pending.add(run_id)
                effect = self._port.execute(prepared.prepared_ref)
            except (EffectRejected, TargetBusy) as exc:
                if self._head() != run.target_sha:
                    if run_id not in self._pending and self._active == run_id:
                        self._active = None
                    return receipt('stale', 'STALE_CANDIDATE')
                return receipt('denied', str(exc))
            except OSError as exc:
                self._pending.add(run_id)
                return receipt('unknown', str(exc))
        status = {'SUCCEEDED': 'ok', 'FAILED': 'failed'}.get(effect.state, 'unknown')
        if status == 'ok' and self._head() != run.combined_sha:
            return receipt('unknown', 'sink success does not match verified combination', effect.result_refs)
        if status == 'failed' and self._head() != run.target_sha:
            status = 'stale'
        result = receipt(status, effect.reason, effect.result_refs)
        if status == 'stale':
            result = receipt(status, 'STALE_CANDIDATE', effect.result_refs)
        if status in ('ok', 'failed', 'stale'):
            self._receipts[run_id] = result
            if self._active == run_id:
                self._active = None
        return result

    def bind_finalizer(self, port: EffectPort, operation_for: Callable[[CandidateRun, HostContext], Operation],
                       *, atomic_compare_and_swap: bool = False):
        """Host declares expected old SHA is checked atomically with the sink write."""
        if not isinstance(port, EffectPort) or not callable(operation_for) or self._pending:
            raise ValueError('trusted P3 binding required; cannot replace an accepted finalizer')
        self._port, self._operation_for = port, operation_for
        self._atomic_compare_and_swap = atomic_compare_and_swap is True

    def close(self):
        for run in self._runs.values():
            if run.worktree is not None:
                self._git('worktree', 'remove', '--force', str(run.worktree))
        self._temp.cleanup()
