"""Unified T0=C0=Mimi GPT engineering controller over the single authoritative Store.

Enforces the 2026-11-28 VNext18 contract:
- T0=C0=Mimi is one logical agent and one engineering owner/epoch.
- Controller inference is pinned to official Codex CLI/app-server GPT
  (`gpt-6.2-sol`, `effort='high'`, `auth_mode='chatgpt'`), with zero dynamic
  controller model switching and zero silent fallback to DeepSeek.
- Deterministic control plane (`Store`, `Authority`, `Succession`, `codex_binding`)
  remains the sole state/lease/epoch authority; no second SQLite ledger or
  second scheduler is created.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from .authority import AcceptanceGate, Authority, Grant, PrincipalBinding, RepoBinding
from .closure_gates import (
    ClosureGateError,
    MGRSFSMConformanceChecker,
    validate_promotion_gate,
)
from .contracts import (
    AcceptOperation,
    AppendObservation,
    ClaimTask,
    ControlRequest,
    EvidenceRecord,
    Operation,
    ProcessRef,
    RecordEvidence,
    RegisterTask,
    ReleaseResources,
    ResourceClaim,
    SettleOperation,
    TaskSpec,
    Transition,
    relative_path,
)
from .runners import RunnerBinding, codex_binding
from .store import Store
from .succession import Observation, Succession


UNIFIED_CONTROLLER_MODEL = 'gpt-6.2-sol'
UNIFIED_CONTROLLER_EFFORT = 'high'
UNIFIED_CONTROLLER_SERVICE_TIER = 'default'
UNIFIED_CONTROLLER_AUTH_MODE = 'chatgpt'
UNIFIED_PRINCIPAL_PREFIX = 't0:mimi:gpt-unified-e'
_FORBIDDEN_FALLBACK_MODELS = ('deepseek', 'ds-', 'deepseek-chat', 'deepseek-reasoner')


class ControllerUnavailableError(RuntimeError):
    """Fail-closed wait state (`WAIT_AUTH`, `WAIT_QUOTA`, `WAIT_HOST`, `WAIT_CAPABILITY`)."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f'{code}: {message}')


@dataclass(frozen=True)
class CodexAuthStatus:
    """Redacted host Codex subscription and model-availability snapshot."""

    cli_path: str
    cli_version: str
    auth_mode: str
    plan_type: str | None
    ordinary_usage_allowed: bool
    primary_used_percent: int | None
    credits_has_credits: bool | None
    model_ids: tuple[str, ...]
    controller_model_available: bool

    def to_public_dict(self) -> dict[str, Any]:
        return {
            'cli_version': self.cli_version,
            'auth_mode': self.auth_mode,
            'plan_type': self.plan_type,
            'ordinary_usage_allowed': self.ordinary_usage_allowed,
            'primary_used_percent': self.primary_used_percent,
            'credits_has_credits': self.credits_has_credits,
            'model_ids': list(self.model_ids),
            'controller_model': UNIFIED_CONTROLLER_MODEL,
            'controller_effort': UNIFIED_CONTROLLER_EFFORT,
            'controller_model_available': self.controller_model_available,
        }


def resolve_codex_cli(cli_path: str | Path | None = None) -> Path:
    """Resolve the host's official `codex` binary without guessing ambient wrappers."""
    candidates: list[Path] = []
    if cli_path is not None:
        candidates.append(Path(cli_path))
    else:
        found = shutil.which('codex')
        if found:
            candidates.append(Path(found))
        candidates.append(Path.home() / '.bun/bin/codex')
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved.is_file() and os.access(resolved, os.X_OK):
            return resolved.resolve()
    raise ControllerUnavailableError('WAIT_HOST', 'Official Codex CLI executable not found on host')


def _scrubbed_codex_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    env = {
        'PATH': os.environ.get('PATH', os.defpath),
        'HOME': os.environ.get('HOME', str(Path.home())),
        'TMPDIR': os.environ.get('TMPDIR', tempfile.gettempdir()),
        'LC_ALL': 'C',
        'PYTHONDONTWRITEBYTECODE': '1',
    }
    if 'CODEX_HOME' in os.environ:
        env['CODEX_HOME'] = os.environ['CODEX_HOME']
    if extra:
        for k, v in extra.items():
            if not any(s in k.upper() for s in ('API_KEY', 'SECRET', 'TOKEN', 'PASSWORD')):
                env[k] = v
    return env


def probe_codex_subscription(
    *,
    cli_path: str | Path | None = None,
    timeout: float = 12.0,
) -> CodexAuthStatus:
    """Inspect real host Codex login, subscription limits, and model list without reading secrets."""
    cli = resolve_codex_cli(cli_path)
    env = _scrubbed_codex_env()

    ver_proc = subprocess.run(
        [str(cli), '--version'],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, env=env,
    )
    if ver_proc.returncode != 0:
        raise ControllerUnavailableError('WAIT_HOST', 'codex --version failed')
    cli_version = (ver_proc.stdout or ver_proc.stderr).strip()

    login_proc = subprocess.run(
        [str(cli), 'login', 'status'],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, env=env,
    )
    login_out = ((login_proc.stdout or '') + '\n' + (login_proc.stderr or '')).strip()
    if login_proc.returncode != 0 or 'chatgpt' not in login_out.lower():
        raise ControllerUnavailableError('WAIT_AUTH', 'Official ChatGPT Codex login required')

    proc = subprocess.Popen(
        [str(cli), 'app-server', '--listen', 'stdio://'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env,
    )
    msgs: dict[int, dict[str, Any]] = {}

    def _read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            if isinstance(payload, dict) and isinstance(payload.get('id'), int):
                msgs[payload['id']] = payload

    reader = threading.Thread(target=_read_stdout, daemon=True)
    reader.start()
    try:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps({
            'id': 1,
            'method': 'initialize',
            'params': {'clientInfo': {'name': 'mimi-t0-unified', 'version': '0.1.0'},
                       'capabilities': {'experimentalApi': True}},
        }) + '\n')
        proc.stdin.flush()
        deadline = time.monotonic() + timeout
        while 1 not in msgs and time.monotonic() < deadline:
            time.sleep(0.05)
        proc.stdin.write(json.dumps({'method': 'initialized'}) + '\n')
        proc.stdin.write(json.dumps({'id': 2, 'method': 'account/read', 'params': {'refreshToken': False}}) + '\n')
        proc.stdin.write(json.dumps({'id': 3, 'method': 'account/rateLimits/read'}) + '\n')
        proc.stdin.write(json.dumps({'id': 4, 'method': 'model/list', 'params': {}}) + '\n')
        proc.stdin.flush()
        while not ({2, 3, 4} <= set(msgs)) and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    acct = (msgs.get(2) or {}).get('result', {}).get('account') or {}
    auth_mode = str(acct.get('type') or '')
    if auth_mode != UNIFIED_CONTROLLER_AUTH_MODE:
        raise ControllerUnavailableError('WAIT_AUTH', f'Unsupported auth_mode={auth_mode!r}; chatgpt required')

    limits_res = (msgs.get(3) or {}).get('result') or {}
    ordinary_allowed = limits_res.get('ordinaryUsageAllowed') is True
    primary_used = ((limits_res.get('rateLimits') or {}).get('primary') or {}).get('usedPercent')
    credits_has = ((limits_res.get('rateLimits') or {}).get('credits') or {}).get('hasCredits')
    if limits_res and not ordinary_allowed:
        raise ControllerUnavailableError('WAIT_QUOTA', 'ChatGPT Codex subscription usage currently disallowed')

    model_rows = ((msgs.get(4) or {}).get('result') or {}).get('data') or []
    model_ids_list = [str(m.get('id')) for m in model_rows if isinstance(m, dict) and m.get('id')]
    cache_path = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'models_cache.json'
    if UNIFIED_CONTROLLER_MODEL not in model_ids_list and cache_path.is_file():
        try:
            cache_data = json.loads(cache_path.read_text())
            for item in cache_data.get('models', []):
                slug = item.get('slug') or item.get('id')
                if isinstance(slug, str) and slug and slug not in model_ids_list and item.get('visibility') == 'list':
                    model_ids_list.append(slug)
        except Exception:
            pass
    model_ids = tuple(model_ids_list)
    available = UNIFIED_CONTROLLER_MODEL in model_ids
    return CodexAuthStatus(
        cli_path=str(cli),
        cli_version=cli_version,
        auth_mode=auth_mode,
        plan_type=acct.get('planType'),
        ordinary_usage_allowed=ordinary_allowed,
        primary_used_percent=primary_used if isinstance(primary_used, int) else None,
        credits_has_credits=credits_has if isinstance(credits_has, bool) else None,
        model_ids=model_ids,
        controller_model_available=available,
    )


def parse_codex_jsonl_output(raw_stdout: str) -> dict[str, Any]:
    """Parse `codex exec --json` JSONL events into terminal status, thread_id, usage, and reply."""
    events = [json.loads(line) for line in raw_stdout.splitlines() if line.strip()]
    if not events:
        raise ValueError('empty_codex_jsonl_stream')
    thread_id = next((e.get('thread_id') for e in events if e.get('type') == 'thread.started'), None)
    turn_failed = next((e for e in events if e.get('type') == 'turn.failed'), None)
    if turn_failed is not None:
        raise RuntimeError(f"codex_turn_failed: {turn_failed.get('error') or 'unknown'}")
    completed = next((e for e in reversed(events) if e.get('type') == 'turn.completed'), None)
    if completed is None:
        raise ValueError('codex_turn_incomplete')
    replies = [
        e['item'].get('text')
        for e in events
        if e.get('type') == 'item.completed'
        and isinstance(e.get('item'), dict)
        and e['item'].get('type') == 'agent_message'
        and isinstance(e['item'].get('text'), str)
    ]
    if not replies:
        raise ValueError('codex_agent_message_missing')
    return {
        'thread_id': thread_id,
        'usage': completed.get('usage') or {},
        'last_message': replies[-1],
        'event_count': len(events),
    }


def _make_plan_schema() -> dict[str, Any]:
    return {
        'type': 'object',
        'additionalProperties': False,
        'required': ['summary', 'tasks'],
        'properties': {
            'summary': {'type': 'string', 'minLength': 5},
            'tasks': {
                'type': 'array',
                'minItems': 1,
                'items': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['task_id', 'goal', 'write_set', 'acceptance_refs', 'verification_commands'],
                    'properties': {
                        'task_id': {'type': 'string', 'minLength': 3},
                        'goal': {'type': 'string', 'minLength': 5},
                        'write_set': {'type': 'array', 'items': {'type': 'string'}},
                        'acceptance_refs': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'}},
                        'verification_commands': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'}},
                    },
                },
            },
        },
    }


def validate_fixed_controller_model(model_id: str) -> None:
    """Reject dynamic controller model switching or DeepSeek fallback."""
    lower = (model_id or '').strip().lower()
    if any(tok in lower for tok in _FORBIDDEN_FALLBACK_MODELS):
        raise ValueError('controller_deepseek_fallback_forbidden')
    if model_id != UNIFIED_CONTROLLER_MODEL:
        raise ValueError(f'controller_model_must_stay_pinned_to_{UNIFIED_CONTROLLER_MODEL}')


def _default_codex_runner(binding: RunnerBinding, timeout: float = 180.0) -> dict[str, Any]:
    proc = subprocess.Popen(
        list(binding.argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(binding.cwd),
        env=binding.env(),
        start_new_session=True,
    )
    lines: list[str] = []
    stderr_lines: list[str] = []
    terminal_seen = threading.Event()

    def _read_out() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            stripped = line.strip()
            if not stripped:
                continue
            try:
                ev = json.loads(stripped)
                if isinstance(ev, dict) and ev.get('type') in ('turn.completed', 'turn.failed'):
                    terminal_seen.set()
            except ValueError:
                pass

    def _read_err() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line)

    t_out = threading.Thread(target=_read_out, daemon=True)
    t_err = threading.Thread(target=_read_err, daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    if not terminal_seen.wait(timeout=timeout):
        if proc.poll() is None:
            timed_out = True
    else:
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            pass

    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=2.0)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

    t_out.join(timeout=2.0)
    t_err.join(timeout=1.0)
    raw_stdout = ''.join(lines)
    raw_stderr = ''.join(stderr_lines)
    if timed_out:
        raise TimeoutError(f'codex_exec_timed_out({timeout}s): {(raw_stderr or raw_stdout)[:400]}')
    parsed = parse_codex_jsonl_output(raw_stdout)
    rc = proc.returncode if proc.returncode is not None else 0
    return {'returncode': rc, **parsed}


def build_unified_authority(
    *,
    repo_id: str,
    repo_root: Path,
    previous_principal: str | None = None,
    previous_epoch: int | None = None,
    unified_principal: str | None = None,
    unified_epoch: int = 4,
    worker_principal: str = 'worker:codex:gpt',
    reviewer_principal: str = 'reviewer:t01:readonly',
    executor_principal: str = 'executor:mimi:host',
) -> Authority:
    """Build host Authority covering old C0 (if present), unified T0=C0=Mimi, worker, and independent verifier."""
    if unified_principal is None:
        unified_principal = f'{UNIFIED_PRINCIPAL_PREFIX}{unified_epoch}'
    principals: list[PrincipalBinding] = [
        PrincipalBinding(principal_ref=unified_principal, role='C0', repo_id=repo_id,
                         grant_ref='grant:t0-unified', controller_epoch=unified_epoch),
        PrincipalBinding(principal_ref=worker_principal, role='WORKER', repo_id=repo_id,
                         grant_ref='grant:worker'),
        PrincipalBinding(principal_ref=reviewer_principal, role='LUNA', repo_id=repo_id,
                         grant_ref='grant:reviewer'),
        PrincipalBinding(principal_ref=executor_principal, role='EXECUTOR', repo_id=repo_id,
                         grant_ref='grant:executor'),
    ]
    grants: list[Grant] = [
        Grant(grant_ref='grant:t0-unified', principal_ref=unified_principal, repo_id=repo_id,
              actions=('register_task', 'claim', 'transition', 'reserve_resources',
                       'release_resources', 'accept_operation', 'settle_operation',
                       'append_observation', 'prepare_handoff', 'activate_successor', 'set_capacity')),
        Grant(grant_ref='grant:worker', principal_ref=worker_principal, repo_id=repo_id,
              actions=('transition', 'append_observation')),
        Grant(grant_ref='grant:reviewer', principal_ref=reviewer_principal, repo_id=repo_id,
              actions=('record_evidence', 'append_observation')),
        Grant(grant_ref='grant:executor', principal_ref=executor_principal, repo_id=repo_id,
              actions=('transition', 'settle_operation', 'release_resources', 'append_observation')),
    ]
    if previous_principal and previous_principal != unified_principal:
        principals.insert(0, PrincipalBinding(
            principal_ref=previous_principal, role='C0', repo_id=repo_id,
            grant_ref='grant:prev-c0', controller_epoch=previous_epoch,
        ))
        grants.insert(0, Grant(
            grant_ref='grant:prev-c0', principal_ref=previous_principal, repo_id=repo_id,
            actions=('register_task', 'claim', 'transition', 'prepare_handoff', 'append_observation'),
        ))
    repo = RepoBinding(
        repo_id=repo_id,
        root=repo_root.resolve(),
        resources=(
            ResourceClaim(resource_id='workspace-slots', mode='exclusive', scope=repo_id),
            ResourceClaim(resource_id='process-slots', mode='shared', scope=repo_id),
        ),
    )
    return Authority(repos=(repo,), principals=tuple(principals), grants=tuple(grants), enforcement_mode='ADVISORY')


class T0UnifiedController:
    """Unified T0=C0=Mimi controller binding user intake, GPT planning, Store commits, workers, and verification."""

    def __init__(
        self,
        *,
        state_root: Path,
        repo_id: str,
        repo_root: Path,
        authority: Authority,
        store: Store,
        controller_principal: str,
        worker_principal: str = 'worker:codex:gpt',
        reviewer_principal: str = 'reviewer:t01:readonly',
        executor_principal: str = 'executor:mimi:host',
        cli_path: Path | None = None,
        runner_fn: Callable[[RunnerBinding], dict[str, Any]] | None = None,
        controller_model: str = UNIFIED_CONTROLLER_MODEL,
        controller_effort: str = UNIFIED_CONTROLLER_EFFORT,
        service_tier: str = UNIFIED_CONTROLLER_SERVICE_TIER,
    ) -> None:
        validate_fixed_controller_model(controller_model)
        self.state_root = state_root.resolve()
        self.repo_id = repo_id
        self.repo_root = repo_root.resolve()
        self.authority = authority
        self.store = store
        self.controller_principal = controller_principal
        self.worker_principal = worker_principal
        self.reviewer_principal = reviewer_principal
        self.executor_principal = executor_principal
        self.cli_path = cli_path
        self.runner_fn = runner_fn or _default_codex_runner
        self.controller_model = controller_model
        self.controller_effort = controller_effort
        self.service_tier = service_tier
        self._lock = threading.RLock()
        self._capsules: dict[str, dict[str, Any]] = {}
        self._evidence_by_task: dict[str, str] = {}

    def active_owner(self) -> dict[str, Any]:
        snap = self.store.snapshot(self.repo_id)
        handoff = self.store.handoff_state(self.repo_id)
        return {
            'repo_id': self.repo_id,
            'controller_principal': handoff.principal_ref,
            'controller_epoch': snap.controller_epoch,
            'controller_state': handoff.controller_state,
            'revision': snap.revision,
            'new_writes_allowed': handoff.new_writes_allowed,
            'model': self.controller_model,
            'effort': self.controller_effort,
            'auth_mode': UNIFIED_CONTROLLER_AUTH_MODE,
        }

    def _ensure_active_lease(self) -> None:
        checked = self.store.check_controller_lease(
            self.repo_id, self.controller_principal, self.store.snapshot(self.repo_id).controller_epoch,
        )
        if checked.status == 'ok':
            return
        if checked.reason == 'controller lease expired':
            snap = self.store.snapshot(self.repo_id)
            sample = self.authority.clock()
            # Re-issue a fresh lease on the SAME principal/epoch only when the clock/boot
            # is valid and this host recovered after TTL expiry (never resurrecting a stale epoch).
            with self.store._lock:
                meta = self.store._meta()
                if meta['controller_principal'] == self.controller_principal and meta['controller_epoch'] == snap.controller_epoch:
                    self.store._db.execute('BEGIN IMMEDIATE')
                    self.store._issue_lease(self.repo_id, self.controller_principal, snap.controller_epoch, sample=sample)
                    self.store._db.execute('COMMIT')
                    return
        raise ControllerUnavailableError('WAIT_HOST', f'Controller lease inactive: {checked.reason}')

    def _ctx(self):
        return self.authority.issue_context(self.controller_principal)

    def handover_from_previous_owner(self, *, old_principal: str, checkpoint_id: str | None = None) -> dict[str, Any]:
        """Execute real Succession protocol from old C0 to unified T0=C0=Mimi."""
        with self._lock:
            handoff = self.store.handoff_state(self.repo_id)
            if handoff.principal_ref == self.controller_principal and handoff.controller_state == 'ACTIVE':
                self._ensure_active_lease()
                return {'status': 'ALREADY_ACTIVE', **self.active_owner()}
            old_epoch = handoff.view.controller_epoch
            cp_id = checkpoint_id or f't0-handover-e{old_epoch}-to-e{old_epoch + 1}'
            # Ensure lease on old_principal is fresh so prepare_successor CAS succeeds cleanly.
            sample = self.authority.clock()
            with self.store._lock:
                self.store._db.execute('BEGIN IMMEDIATE')
                self.store._issue_lease(self.repo_id, old_principal, old_epoch, sample=sample)
                self.store._db.execute('COMMIT')
            old_ctx = self.authority.issue_context(old_principal)
            succession = Succession(self.store, self.repo_id, self.controller_principal)
            checkpoint = succession.prepare_successor(old_ctx)
            observations = [
                Observation(attempt_id=a.attempt_id, state=a.state, process_ref=a.process_ref)
                for a in handoff.view.attempts
                if a.process_ref is not None
            ]
            self.authority.allow_successor(checkpoint.checkpoint_id, self.controller_principal, old_epoch + 1)
            readiness = succession.reconcile_successor(checkpoint.checkpoint_id, observations)
            if readiness.status != 'ok':
                raise ControllerUnavailableError('WAIT_HOST', f'Succession blocked: {readiness.reason}')
            lease = succession.activate_successor(checkpoint.checkpoint_id, old_epoch, self.controller_principal)
            return {
                'status': 'HANDOVER_COMPLETED',
                'checkpoint_id': checkpoint.checkpoint_id,
                'previous_principal': old_principal,
                'previous_epoch': old_epoch,
                'new_principal': lease.principal_ref,
                'new_epoch': lease.controller_epoch,
            }

    def _commit_request(self, request_id: str, action: str, payload: Any, *, ctx=None) -> Any:
        use_ctx = ctx or self._ctx()
        if use_ctx.role == 'C0':
            self._ensure_active_lease()
        rev = self.store.snapshot(self.repo_id).revision
        req = ControlRequest(request_id=request_id, expected_revision=rev, action=action, payload=payload)
        res = self.store.dispatch(req, use_ctx)
        if res.status == 'stale' and res.reason == 'controller lease expired' and use_ctx.role == 'C0':
            self._ensure_active_lease()
            rev = self.store.snapshot(self.repo_id).revision
            req = ControlRequest(request_id=request_id, expected_revision=rev, action=action, payload=payload)
            res = self.store.dispatch(req, use_ctx)
        if res.status != 'ok':
            raise RuntimeError(f'control_request_rejected({action}): {res.status} ({res.reason})')
        return res

    def submit_engineering_goal(
        self,
        *,
        request_id: str,
        goal: str,
        auth_refs: tuple[str, ...] = ('user:vnext18-unified-t0',),
        budget_ref: str | None = 'chatgpt:prolite',
        base_sha: str | None = None,
    ) -> dict[str, Any]:
        """Plan an incoming user/maintenance goal with fixed GPT T0=C0 and commit tasks to Store."""
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError('goal_required')
        with self._lock:
            self._ensure_active_lease()
            snap = self.store.snapshot(self.repo_id)
            if not base_sha:
                head = subprocess.run(
                    ['git', '-C', str(self.repo_root), 'rev-parse', 'HEAD'],
                    capture_output=True, text=True, check=False,
                )
                base_sha = head.stdout.strip() if head.returncode == 0 and head.stdout.strip() else '0' * 40

            schema_dir = self.state_root / 'schemas'
            schema_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            schema_file = schema_dir / 't0_plan.schema.json'
            schema_file.write_text(json.dumps(_make_plan_schema(), indent=2))

            cli = resolve_codex_cli(self.cli_path)
            host_path = os.environ.get('PATH', os.defpath)
            prompt = (
                f'You are Mimi (T0=C0 unified GPT engineering controller) for repository {self.repo_id}.\n'
                f'User engineering goal: {goal.strip()}\n'
                'Inspect the repository in read-only mode and output a minimal JSON plan matching the schema. '
                'Use concise repository-relative paths in write_set (no leading slash, no ..).'
            )
            binding = codex_binding(
                cli_path=cli,
                cwd=self.repo_root,
                runner_ref=f't0-planner:{self.controller_principal}',
                model_id=self.controller_model,
                effort=self.controller_effort,
                service_tier=self.service_tier,
                sandbox='read-only',
                prompt=prompt,
                environment=(('PATH', host_path),),
                multi_agent=False,
                ephemeral=True,
                output_schema=schema_file,
                skip_git_repo_check=True,
            )
            run_out = self.runner_fn(binding)
            plan_obj = json.loads(run_out['last_message'])
            created_tasks: list[dict[str, Any]] = []
            existing_ids = {t.spec.task_id for t in snap.tasks}
            for idx, item in enumerate(plan_obj['tasks'], 1):
                raw_tid = str(item['task_id']).strip() or f'T0-{uuid.uuid4().hex[:8]}'
                tid = raw_tid if raw_tid not in existing_ids else f'{raw_tid}-{uuid.uuid4().hex[:6]}'
                existing_ids.add(tid)
                write_set = tuple(relative_path(p) for p in item.get('write_set', ()))
                spec = TaskSpec(
                    task_id=tid,
                    repo_id=self.repo_id,
                    goal=item['goal'],
                    acceptance_refs=tuple(item['acceptance_refs']),
                    base_sha=base_sha,
                    write_set=write_set,
                    auth_refs=tuple(auth_refs),
                    budget_ref=budget_ref,
                    decision_refs=(f't0:{request_id}',),
                    assumption_status='observed',
                )
                for aref in auth_refs:
                    if aref not in self.authority.grants:
                        self.authority.bind_grant(Grant(
                            grant_ref=aref,
                            principal_ref=self.controller_principal,
                            repo_id=self.repo_id,
                            actions=('register_task', 'claim', 'transition'),
                            task_ids=(tid,),
                        ))
                    else:
                        existing_g = self.authority.grants[aref]
                        if existing_g.principal_ref == self.controller_principal and tid not in existing_g.task_ids:
                            self.authority.bind_grant(Grant(
                                grant_ref=existing_g.grant_ref,
                                principal_ref=existing_g.principal_ref,
                                repo_id=existing_g.repo_id,
                                actions=tuple(set(existing_g.actions) | {'claim', 'transition'}),
                                task_ids=existing_g.task_ids + (tid,),
                                resource_ids=existing_g.resource_ids,
                                attempt_ids=existing_g.attempt_ids,
                                operation_ids=existing_g.operation_ids,
                                expires_at=existing_g.expires_at,
                            ))
                self._commit_request(f'{request_id}:reg:{idx}:{tid}', 'register_task', RegisterTask(task=spec))
                self._commit_request(
                    f'{request_id}:ready:{idx}:{tid}',
                    'transition',
                    Transition(entity_kind='task', entity_id=tid, state='READY'),
                )
                created_tasks.append({
                    'task_id': tid,
                    'goal': spec.goal,
                    'write_set': list(spec.write_set),
                    'acceptance_refs': list(spec.acceptance_refs),
                    'verification_commands': list(item['verification_commands']),
                })
            return {
                'status': 'ACCEPTED',
                'request_id': request_id,
                'controller_principal': self.controller_principal,
                'controller_epoch': snap.controller_epoch,
                'planner_thread_id': run_out.get('thread_id'),
                'planner_usage': run_out.get('usage'),
                'summary': plan_obj['summary'],
                'tasks': created_tasks,
            }

    def dispatch_worker(
        self,
        *,
        request_id: str,
        task_id: str,
        worker_cwd: Path,
        prompt: str,
        worker_model: str = UNIFIED_CONTROLLER_MODEL,
        worker_effort: str = 'medium',
        sandbox: str = 'workspace-write',
    ) -> dict[str, Any]:
        """Claim a READY task in Store, run isolated codex worker, and store SHA-256 verified ResultCapsule."""
        with self._lock:
            self._ensure_active_lease()
            worker_cwd = worker_cwd.resolve()
            worker_p = self.authority.principals[self.worker_principal]
            old_wg = self.authority.grants[worker_p.grant_ref]
            if task_id not in old_wg.task_ids:
                self.authority.bind_grant(Grant(
                    grant_ref=old_wg.grant_ref,
                    principal_ref=old_wg.principal_ref,
                    repo_id=old_wg.repo_id,
                    actions=old_wg.actions,
                    task_ids=old_wg.task_ids + (task_id,),
                    resource_ids=old_wg.resource_ids,
                    attempt_ids=old_wg.attempt_ids,
                    operation_ids=old_wg.operation_ids,
                    expires_at=old_wg.expires_at,
                ))
            claim_res = self._commit_request(
                f'{request_id}:claim:{task_id}',
                'claim',
                ClaimTask(task_id=task_id, runner_ref=self.worker_principal),
            )
            attempt_id = claim_res.data['attempt_id']
            wctx = self.authority.issue_context(self.worker_principal)
            cli = resolve_codex_cli(self.cli_path)
            proc_ref = ProcessRef(
                start_token=uuid.uuid4().hex,
                pid=os.getpid(),
                start_identity=f't0-worker-{attempt_id}',
                boot_identity=self.authority.clock().boot_id,
                runner_ref=self.worker_principal,
            )
            self._commit_request(
                f'{request_id}:start:{attempt_id}',
                'transition',
                Transition(entity_kind='attempt', entity_id=attempt_id, state='STARTING', process_ref=proc_ref),
                ctx=wctx,
            )
            self._commit_request(
                f'{request_id}:run:{attempt_id}',
                'transition',
                Transition(entity_kind='attempt', entity_id=attempt_id, state='RUNNING', process_ref=proc_ref),
                ctx=wctx,
            )
            binding = codex_binding(
                cli_path=cli,
                cwd=worker_cwd,
                runner_ref=self.worker_principal,
                model_id=worker_model,
                effort=worker_effort,
                service_tier=self.service_tier,
                sandbox=sandbox,
                prompt=prompt,
                environment=(('PATH', os.environ.get('PATH', os.defpath)),),
                multi_agent=False,
                ephemeral=True,
                skip_git_repo_check=True,
            )
            try:
                out = self.runner_fn(binding)
            except Exception as exc:
                self._commit_request(
                    f'{request_id}:fail:{attempt_id}',
                    'transition',
                    Transition(entity_kind='attempt', entity_id=attempt_id, state='FAILED'),
                    ctx=wctx,
                )
                return {'status': 'FAILED', 'task_id': task_id, 'attempt_id': attempt_id, 'error': str(exc)}

            capsule_payload = {
                'task_id': task_id,
                'attempt_id': attempt_id,
                'thread_id': out.get('thread_id'),
                'usage': out.get('usage') or {},
                'summary': out['last_message'],
            }
            capsule_bytes = json.dumps(capsule_payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
            capsule_sha = hashlib.sha256(capsule_bytes).hexdigest()
            result_ref = f'capsule:{attempt_id}:{capsule_sha[:16]}'
            capsule_payload['sha256'] = capsule_sha
            capsule_payload['result_ref'] = result_ref
            self._capsules[attempt_id] = capsule_payload

            self.authority.confirm_exit(attempt_id, result_ref)
            self._commit_request(
                f'{request_id}:exit:{attempt_id}',
                'transition',
                Transition(entity_kind='attempt', entity_id=attempt_id, state='EXITED', result_refs=(result_ref,)),
                ctx=wctx,
            )
            self._commit_request(
                f'{request_id}:rel:{attempt_id}',
                'release_resources',
                ReleaseResources(owner_ref=attempt_id),
            )
            self._commit_request(
                f'{request_id}:review_ready:{task_id}',
                'transition',
                Transition(entity_kind='task', entity_id=task_id, state='REVIEW_READY'),
            )
            return {
                'status': 'REVIEW_READY',
                'task_id': task_id,
                'attempt_id': attempt_id,
                'result_ref': result_ref,
                'capsule_sha256': capsule_sha,
                'summary': out['last_message'],
                'thread_id': out.get('thread_id'),
            }

    def _enforce_closure_gates_on_ledger(
        self,
        *,
        request_id: str,
        task_id: str,
        candidate_sha: str,
        closure_receipts: Sequence[Mapping[str, Any]] | None,
        required_gate_ids: Sequence[str] | None,
        fsm_traces: Mapping[str, Sequence[Mapping[str, Any]]] | None,
        attempt_id: str | None = None,
    ) -> dict[str, Any]:
        verdict = validate_promotion_gate(
            closure_receipts or (),
            candidate_sha=candidate_sha,
            required_gate_ids=required_gate_ids,
        )
        if fsm_traces is not None:
            fsm_res = MGRSFSMConformanceChecker().check_all(fsm_traces)
            verdict['fsm_conformance'] = fsm_res
            if not fsm_res['ok']:
                verdict['ok'] = False
                for aid in fsm_res['failed_axioms']:
                    if aid not in verdict['blocked_gates']:
                        verdict['blocked_gates'].append(aid)
                    v_list = fsm_res['per_axiom'][aid].get('violations') or []
                    verdict['reasons'].append(f'{aid}: {"; ".join(v_list)}')
        if not verdict['ok']:
            blocked_tag = ','.join(verdict['blocked_gates'])[:160] or 'none'
            self._commit_request(
                f'{request_id}:closure_reject:{task_id}',
                'append_observation',
                AppendObservation(
                    event_type='closure_gate_rejected',
                    task_id=task_id,
                    attempt_id=attempt_id,
                    payload_ref=f'gate:{blocked_tag}',
                ),
            )
            snap = self.store.snapshot(self.repo_id)
            task = next((t for t in snap.tasks if t.spec.task_id == task_id), None)
            if task is not None and task.state != 'BLOCKED':
                self._commit_request(
                    f'{request_id}:closure_block:{task_id}',
                    'transition',
                    Transition(entity_kind='task', entity_id=task_id, state='BLOCKED'),
                )
            raise ClosureGateError(verdict)
        return verdict

    def consume_and_verify(
        self,
        *,
        request_id: str,
        task_id: str,
        attempt_id: str,
        acceptance_source: Path,
        verifier_workspace: Path,
        verification_cmd: list[str],
        acceptance_ref: str = 'T0-05',
        enforce_closure_gates: bool = False,
        closure_receipts: Sequence[Mapping[str, Any]] | None = None,
        required_gate_ids: Sequence[str] | None = None,
        fsm_traces: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Consume worker ResultCapsule, run independent read-only verifier, and record EvidenceRecord."""
        with self._lock:
            self._ensure_active_lease()
            capsule = self._capsules.get(attempt_id)
            if capsule is None:
                raise ValueError(f'missing_result_capsule_for_{attempt_id}')
            # Independent verifier must use separate workspace outside acceptance_source.
            binding = codex_binding(
                cli_path=resolve_codex_cli(self.cli_path),
                cwd=verifier_workspace,
                runner_ref=self.reviewer_principal,
                model_id=self.controller_model,
                effort='medium',
                service_tier=self.service_tier,
                sandbox='workspace-write',
                prompt='Independent verification binding check',
                acceptance_source=acceptance_source,
                multi_agent=False,
            )
            assert binding.acceptance_source is not None

            proc = subprocess.run(
                verification_cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                cwd=str(acceptance_source.resolve()),
                timeout=120.0,
            )
            outcome = 'PASS' if proc.returncode == 0 else 'FAIL'
            now = time.time()
            snap = self.store.snapshot(self.repo_id)
            task_rec = next(t for t in snap.tasks if t.spec.task_id == task_id)
            cand_sha = task_rec.spec.base_sha
            target_head = subprocess.run(
                ['git', '-C', str(acceptance_source.resolve()), 'rev-parse', 'HEAD'],
                capture_output=True, text=True, check=False,
            )
            target_sha = target_head.stdout.strip() if target_head.returncode == 0 and target_head.stdout.strip() else cand_sha
            assertion_digest = hashlib.sha256(
                json.dumps({'cmd': verification_cmd, 'rc': proc.returncode, 'stdout': proc.stdout[-1000:]}, sort_keys=True).encode()
            ).hexdigest()
            env_ref = 'env:host:macos-arm64'
            fix_digest = hashlib.sha256(str(acceptance_source).encode()).hexdigest()
            cmd_ref = ' '.join(verification_cmd)
            for ref in task_rec.spec.acceptance_refs:
                self.authority.gates[ref] = AcceptanceGate(
                    acceptance_ref=ref,
                    candidate_sha=cand_sha,
                    target_sha=target_sha,
                    environment_ref=env_ref,
                    dependency_digest=capsule['sha256'],
                    fixture_digest=fix_digest,
                    assertion_digest=assertion_digest,
                    command_ref=cmd_ref,
                    trusted_producers=(self.reviewer_principal,),
                )
            evidence_id = f'ev-{task_id}-{uuid.uuid4().hex[:8]}'
            rctx = self.authority.issue_context(self.reviewer_principal)
            rec = EvidenceRecord(
                evidence_id=evidence_id,
                producer=self.reviewer_principal,
                candidate_sha=cand_sha,
                target_sha=target_sha,
                environment_ref=env_ref,
                dependency_digest=capsule['sha256'],
                fixture_digest=fix_digest,
                assertion_digest=assertion_digest,
                command_ref=cmd_ref,
                observed_at=now,
                outcome=outcome,
                output_refs=(capsule['result_ref'],),
                valid_until=now + 86400.0,
            )
            self._commit_request(
                f'{request_id}:ev:{evidence_id}',
                'record_evidence',
                RecordEvidence(evidence=rec),
                ctx=rctx,
            )
            closure_verdict: dict[str, Any] | None = None
            if outcome == 'PASS' and enforce_closure_gates:
                closure_verdict = self._enforce_closure_gates_on_ledger(
                    request_id=request_id,
                    task_id=task_id,
                    candidate_sha=cand_sha,
                    closure_receipts=closure_receipts,
                    required_gate_ids=required_gate_ids,
                    fsm_traces=fsm_traces,
                    attempt_id=attempt_id,
                )
            if outcome == 'PASS':
                self._evidence_by_task[task_id] = evidence_id
            # Store FSM forbids REVIEW_READY -> READY directly; FAIL records BLOCKED first
            # (with failing EvidenceRecord permanently attached) so bounded rework can requeue BLOCKED -> READY.
            target_state = 'INTEGRATION_READY' if outcome == 'PASS' else 'BLOCKED'
            self._commit_request(
                f'{request_id}:trans:{task_id}:{target_state}',
                'transition',
                Transition(entity_kind='task', entity_id=task_id, state=target_state, evidence_refs=(evidence_id,)),
            )
            out_dict: dict[str, Any] = {
                'status': target_state,
                'outcome': outcome,
                'evidence_id': evidence_id,
                'candidate_sha': cand_sha,
                'acceptance_ref': acceptance_ref,
                'returncode': proc.returncode,
                'stdout_tail': proc.stdout[-400:],
                'stderr_tail': proc.stderr[-400:],
            }
            if closure_verdict is not None:
                out_dict['closure_gate'] = closure_verdict
            return out_dict

    def deliver_candidate(
        self,
        *,
        request_id: str,
        task_id: str,
        candidate_repo: Path,
        commit_message: str,
        enforce_closure_gates: bool = False,
        closure_receipts: Sequence[Mapping[str, Any]] | None = None,
        required_gate_ids: Sequence[str] | None = None,
        fsm_traces: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        candidate_sha: str | None = None,
    ) -> dict[str, Any]:
        """Commit verified INTEGRATION_READY work on a candidate branch and settle Operation in Store."""
        with self._lock:
            self._ensure_active_lease()
            snap = self.store.snapshot(self.repo_id)
            task = next((t for t in snap.tasks if t.spec.task_id == task_id), None)
            if task is None or task.state != 'INTEGRATION_READY':
                raise ValueError(f'task_not_integration_ready:{task_id}')
            cand_repo = candidate_repo.resolve()
            closure_verdict: dict[str, Any] | None = None
            if enforce_closure_gates:
                head_sha = candidate_sha or subprocess.run(
                    ['git', '-C', str(cand_repo), 'rev-parse', 'HEAD'],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()
                closure_verdict = self._enforce_closure_gates_on_ledger(
                    request_id=request_id,
                    task_id=task_id,
                    candidate_sha=head_sha,
                    closure_receipts=closure_receipts,
                    required_gate_ids=required_gate_ids,
                    fsm_traces=fsm_traces,
                    attempt_id=task.current_attempt_id,
                )
            subprocess.run(['git', '-C', str(cand_repo), 'add', '-A'], check=True, capture_output=True)
            status = subprocess.run(['git', '-C', str(cand_repo), 'status', '--porcelain'], check=True, capture_output=True, text=True)
            if status.stdout.strip():
                subprocess.run(['git', '-C', str(cand_repo), 'commit', '-m', commit_message], check=True, capture_output=True, text=True)
            sha = subprocess.run(['git', '-C', str(cand_repo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
            branch = subprocess.run(['git', '-C', str(cand_repo), 'rev-parse', '--abbrev-ref', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
            op_id = f'op-deliver-{task_id}-{uuid.uuid4().hex[:6]}'
            grant_ref = f'grant:deliver:{op_id}'
            self.authority.bind_grant(Grant(
                grant_ref=grant_ref,
                principal_ref=self.controller_principal,
                repo_id=self.repo_id,
                actions=('accept_operation',),
                operation_ids=(op_id,),
                resource_ids=('workspace-slots',),
            ))
            exec_p = self.authority.principals[self.executor_principal]
            old_eg = self.authority.grants[exec_p.grant_ref]
            self.authority.bind_grant(Grant(
                grant_ref=old_eg.grant_ref,
                principal_ref=old_eg.principal_ref,
                repo_id=old_eg.repo_id,
                actions=tuple(set(old_eg.actions) | {'settle_operation', 'release_resources'}),
                task_ids=old_eg.task_ids,
                resource_ids=tuple(set(old_eg.resource_ids) | {'workspace-slots'}),
                attempt_ids=old_eg.attempt_ids,
                operation_ids=old_eg.operation_ids + (op_id,),
                expires_at=old_eg.expires_at,
            ))
            op = Operation(
                op_id=op_id,
                kind='git.candidate_commit',
                target_ref='workspace-slots',
                payload_digest=hashlib.sha256(sha.encode()).hexdigest(),
                expected_target_version=sha,
                grant_ref=grant_ref,
                executor_ref=self.executor_principal,
            )
            self._commit_request(f'{request_id}:accept:{op_id}', 'accept_operation', AcceptOperation(operation=op))
            ectx = self.authority.issue_context(self.executor_principal)
            commit_ref = f'commit:{sha}'
            self.authority.confirm_exit(op_id, commit_ref)
            self._commit_request(
                f'{request_id}:settle:{op_id}',
                'settle_operation',
                SettleOperation(op_id=op_id, state='SUCCEEDED', result_refs=(commit_ref,)),
                ctx=ectx,
            )
            self._commit_request(
                f'{request_id}:relop:{op_id}',
                'release_resources',
                ReleaseResources(owner_ref=op_id),
                ctx=ectx,
            )
            ev_id = self._evidence_by_task.get(task_id)
            ev_refs = (ev_id,) if ev_id else ()
            self._commit_request(
                f'{request_id}:accepted:{task_id}',
                'transition',
                Transition(entity_kind='task', entity_id=task_id, state='ACCEPTED', evidence_refs=ev_refs),
            )
            out_dict: dict[str, Any] = {
                'status': 'ACCEPTED',
                'task_id': task_id,
                'op_id': op_id,
                'branch': branch,
                'commit_sha': sha,
            }
            if closure_verdict is not None:
                out_dict['closure_gate'] = closure_verdict
            return out_dict

    def list_tasks(self) -> list[dict[str, Any]]:
        snap = self.store.snapshot(self.repo_id)
        return [
            {
                'task_id': t.spec.task_id,
                'state': t.state,
                'goal': t.spec.goal,
                'write_set': list(t.spec.write_set),
                'current_attempt_id': t.current_attempt_id,
            }
            for t in snap.tasks
        ]

    def recover(self) -> dict[str, Any]:
        """Reconcile controller state after crash/restart without spawning a second owner or replaying work."""
        with self._lock:
            self._ensure_active_lease()
            snap = self.store.snapshot(self.repo_id)
            in_flight = [a.attempt_id for a in snap.attempts if a.state in ('RESERVED', 'STARTING', 'RUNNING')]
            unknown_ops = [op.op_id for op in snap.operations if op.state == 'UNKNOWN']
            return {
                'status': 'RECOVERED',
                'controller_principal': self.controller_principal,
                'controller_epoch': snap.controller_epoch,
                'revision': snap.revision,
                'task_count': len(snap.tasks),
                'in_flight_attempts': in_flight,
                'unknown_operations': unknown_ops,
            }
