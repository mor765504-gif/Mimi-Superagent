"""Typed host-owned execution profiles; no model-provided commands or defaults.

The process supervisor is not an OS sandbox. A trusted host may supply an argv
that enters its separately validated sandbox; this module does not claim one.
"""
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import threading
from types import MappingProxyType
from typing import Any, Mapping, Protocol, runtime_checkable

from .contracts import (
    ContractError,
    sanitize_seat_id,
    validate_mcp_tool_scopes,
    validate_session_id,
)

_FORBIDDEN_OAR_RUNTIMES = frozenset({'agy', 'antigravity'})
_SECRET_RESULT_KEYS = frozenset({
    'api_key', 'token', 'access_token', 'refresh_token', 'secret', 'password',
    'credential', 'credentials', 'authorization', 'cookie', 'cookies',
})


@runtime_checkable
class ExecutionPort(Protocol):
    async def ensure_started(self, attempt_id, basis, execution_binding): ...
    async def observe(self, attempt_id): ...
    async def deliver(self, delivery_id, native_ref, input, basis): ...
    async def request_stop(self, attempt_id, native_ref, stop_id): ...
    async def recovery_snapshot(self, attempt_id): ...


def _digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


class WorkdirLeaseRegistry:
    """Exclusive in-process working directory leases so concurrent agents never corrupt a shared repo cwd."""

    def __init__(self):
        self._lock = threading.RLock()
        self._by_cwd: dict[str, str] = {}
        self._by_attempt: dict[str, str] = {}

    def acquire(self, attempt_id: str, cwd: str | Path) -> bool:
        if not isinstance(attempt_id, str) or not attempt_id:
            return False
        resolved = str(Path(cwd).resolve())
        with self._lock:
            current_cwd = self._by_attempt.get(attempt_id)
            if current_cwd == resolved:
                return True
            holder = self._by_cwd.get(resolved)
            if holder is not None and holder != attempt_id:
                return False
            if current_cwd is not None and self._by_cwd.get(current_cwd) == attempt_id:
                self._by_cwd.pop(current_cwd, None)
            self._by_cwd[resolved] = attempt_id
            self._by_attempt[attempt_id] = resolved
            return True

    def release(self, attempt_id: str) -> None:
        with self._lock:
            cwd = self._by_attempt.pop(attempt_id, None)
            if cwd is not None and self._by_cwd.get(cwd) == attempt_id:
                self._by_cwd.pop(cwd, None)

    def holder(self, cwd: str | Path) -> str | None:
        resolved = str(Path(cwd).resolve())
        with self._lock:
            return self._by_cwd.get(resolved)

    def active_leases(self) -> dict[str, str]:
        with self._lock:
            return dict(self._by_cwd)


def resolve_seat_workdir(seat_workdir_root: str | Path, seat_id: str, *, create: bool = True) -> str:
    """Resolve and optionally create an isolated per-seat working directory strictly under seat_workdir_root."""
    root = Path(seat_workdir_root)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError('seat_workdir_root_invalid')
    resolved_root = root.resolve(strict=True)
    safe_seat = sanitize_seat_id(seat_id)
    target = resolved_root / safe_seat
    if target.is_symlink():
        raise ValueError('seat_workdir_symlink_forbidden')
    if create:
        target.mkdir(mode=0o700, parents=False, exist_ok=True)
        os.chmod(target, 0o700)
    resolved_target = target.resolve(strict=create)
    if resolved_target == resolved_root or resolved_target.parent != resolved_root:
        raise ValueError('seat_workdir_escape_forbidden')
    return str(resolved_target)


def tool_matches_scope(tool: Mapping[str, Any], scope: str) -> bool:
    """Return True if an S1 callable tool descriptor matches one authorized host scope token."""
    if not isinstance(tool, Mapping) or not isinstance(scope, str) or not scope:
        return False
    tool_key = str(tool.get('tool_key') or '').strip()
    plugin_id = str(tool.get('plugin_id') or '').strip()
    server_id = str(tool.get('raw_server_id') or '').strip()
    tool_name = str(tool.get('raw_tool_name') or '').strip()
    if scope == tool_key and tool_key:
        return True
    if scope.startswith('tool:') and tool_key and scope == f'tool:{tool_key}':
        return True
    if scope.startswith('plugin:') and plugin_id and scope == f'plugin:{plugin_id}':
        return True
    if scope.startswith('server:') and server_id and scope == f'server:{server_id}':
        return True
    if plugin_id and server_id and tool_name and scope == f'{plugin_id}:{server_id}:{tool_name}':
        return True
    if server_id and tool_name and scope == f'{server_id}:{tool_name}':
        return True
    return False


def _sanitize_public_tool(tool: Mapping[str, Any]) -> dict[str, Any]:
    allowed_keys = (
        'tool_key', 'plugin_id', 'raw_provider_id', 'raw_server_id',
        'raw_tool_name', 'description', 'input_schema', 'generation', 'grant_id',
    )
    out = {}
    for k in allowed_keys:
        if k in tool and k not in _SECRET_RESULT_KEYS:
            out[k] = tool[k]
    return out


class ScopedMcpBridge:
    """Fail-closed S1 PluginChatToolBridge consumer restricted to host-pinned mcp_tool_scopes."""

    def __init__(
        self,
        bridge,
        identity,
        allowed_scopes,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
        pinned_generations: Mapping[str, int] | None = None,
        pinned_grant_ids: Mapping[str, str] | None = None,
    ):
        self.bridge = bridge
        self.identity = identity
        self.allowed_scopes = validate_mcp_tool_scopes(allowed_scopes)
        self.session_id = session_id or 'orchestration'
        self.run_id = run_id or 'orchestration-run'
        self._pinned_generations: dict[str, int] = dict(pinned_generations or {})
        self._pinned_grant_ids: dict[str, str] = dict(pinned_grant_ids or {})

    def pin_snapshot(self, *, session_id: str | None = None, run_id: str | None = None) -> dict[str, Any]:
        """Capture current generation/grant_id pins for all scoped tools so later revoke/re-grant fails closed."""
        listed = self.list_scoped_tools(session_id=session_id, run_id=run_id)
        if listed.get('ok'):
            for tool in listed['tools']:
                tkey = tool.get('tool_key')
                if isinstance(tkey, str) and tkey:
                    if tool.get('generation') is not None:
                        self._pinned_generations[tkey] = tool['generation']
                    if tool.get('grant_id') is not None:
                        self._pinned_grant_ids[tkey] = tool['grant_id']
        return listed

    def list_scoped_tools(self, *, session_id: str | None = None, run_id: str | None = None) -> dict[str, Any]:
        if not self.allowed_scopes:
            return {'ok': True, 'scopes': [], 'tools': []}
        if self.bridge is None or self.identity is None:
            return {'ok': False, 'error': 'mcp_bridge_unavailable', 'scopes': list(self.allowed_scopes), 'tools': []}
        list_fn = getattr(self.bridge, 'list_callable_tools', None)
        if not callable(list_fn):
            return {'ok': False, 'error': 'mcp_bridge_invalid', 'scopes': list(self.allowed_scopes), 'tools': []}
        listing = list_fn(
            self.identity,
            session_id=session_id or self.session_id,
            run_id=run_id or self.run_id,
        )
        raw_tools = listing.get('tools', []) if isinstance(listing, Mapping) else []
        scoped = [
            _sanitize_public_tool(tool)
            for tool in raw_tools
            if isinstance(tool, Mapping) and any(tool_matches_scope(tool, scope) for scope in self.allowed_scopes)
        ]
        return {
            'ok': True,
            'contract_version': listing.get('contract_version') if isinstance(listing, Mapping) else None,
            'scopes': list(self.allowed_scopes),
            'tools': scoped,
        }

    def dispatch_scoped_tool(
        self,
        tool_key: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
        request_id: str | None = None,
        expected_generation: int | None = None,
        grant_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(tool_key, str) or not tool_key.strip():
            return {'ok': False, 'error': 'E_SCOPE_DENIED', 'reason': 'tool_key_required'}
        if self.bridge is None or self.identity is None:
            return {'ok': False, 'error': 'E_MCP_BRIDGE_UNAVAILABLE', 'tool_key': tool_key}
        dispatch_fn = getattr(self.bridge, 'dispatch_chat_tool', None)
        if not callable(dispatch_fn):
            return {'ok': False, 'error': 'E_MCP_BRIDGE_INVALID', 'tool_key': tool_key}
        listed = self.list_scoped_tools(session_id=session_id, run_id=run_id)
        if not listed.get('ok'):
            return {'ok': False, 'error': 'E_MCP_BRIDGE_UNAVAILABLE', 'tool_key': tool_key}
        matched = next((t for t in listed['tools'] if t.get('tool_key') == tool_key), None)
        if matched is None:
            return {'ok': False, 'error': 'E_SCOPE_DENIED', 'tool_key': tool_key}
        eff_expected_gen = expected_generation if expected_generation is not None else self._pinned_generations.get(tool_key)
        eff_grant_id = grant_id if grant_id is not None else self._pinned_grant_ids.get(tool_key)
        kwargs: dict[str, Any] = dict(
            tool_key=matched.get('tool_key'),
            plugin_id=matched.get('plugin_id'),
            raw_server_id=matched.get('raw_server_id'),
            raw_tool_name=matched.get('raw_tool_name'),
            arguments=dict(arguments or {}),
            session_id=session_id or self.session_id,
            run_id=run_id or self.run_id,
            grant_id=eff_grant_id if eff_grant_id is not None else matched.get('grant_id'),
            request_id=request_id,
        )
        if eff_expected_gen is not None:
            kwargs['expected_generation'] = eff_expected_gen
        return dispatch_fn(self.identity, **kwargs)


def _extract_resume_session_id(binding: Mapping[str, Any]) -> tuple[bool, str | None]:
    """Return (resume_requested, session_id) without fabricating session IDs."""
    if not isinstance(binding, Mapping):
        return False, None
    explicit_requested = bool(binding.get('resume_required') is True)
    for key in ('resume_session_id', 'external_session_id'):
        if key in binding and binding[key] is not None:
            return True, binding[key]
    recovery = binding.get('recovery_context')
    if isinstance(recovery, Mapping):
        for key in ('resume_session_id', 'external_session_id'):
            if key in recovery and recovery[key] is not None:
                return True, recovery[key]
    return explicit_requested, None


@dataclass(frozen=True)
class ProcessProfile:
    name: str
    kind: str
    argv: tuple[str, ...]
    cwd: str
    env: Mapping[str, str]
    timeout: float
    output_limit: int
    codec: str = 'text'
    resource_key: str = 'process-slots'
    input_mode: str = 'goal'
    resume_args: tuple[str, ...] = ()
    live_input: bool = False
    seat_workdir_root: str | None = None
    mcp_tool_scopes: tuple[str, ...] = ()
    accepts_amended_inputs: bool = False
    authorized_worktree_root: str | None = None
    scoped_worktree_only: bool = False
    _revision: str = field(init=False, repr=False)
    _binary_digest: str = field(init=False, repr=False)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name or len(self.name) > 128:
            raise ValueError('executor_name_required')
        if self.kind not in ('tool_exec', 'agent_task'):
            raise ValueError('process_execution_kind_invalid')
        if type(self.live_input) is not bool or self.live_input is True:
            # ProcessBridge feeds bounded stdin and closes it; never fabricate live mid-run steering.
            raise ValueError('process_live_input_unsupported')
        if type(self.accepts_amended_inputs) is not bool or type(self.scoped_worktree_only) is not bool:
            raise ValueError('executor_boolean_flag_invalid')
        argv = tuple(self.argv)
        if (not argv or any(not isinstance(a, str) or '\0' in a for a in argv)
                or not Path(argv[0]).is_absolute()):
            raise ValueError('fixed_absolute_argv_required')
        binary = Path(argv[0]).resolve(strict=True)
        cwd = Path(self.cwd)
        if not cwd.is_absolute() or not cwd.resolve(strict=True).is_dir():
            raise ValueError('authorized_working_directory_required')
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError('executor_binary_unavailable')
        if (type(self.timeout) not in (int, float) or not math.isfinite(self.timeout)
                or not 0 < self.timeout <= 86400):
            raise ValueError('bounded_timeout_required')
        if type(self.output_limit) is not int or not 1 <= self.output_limit <= 1048576:
            raise ValueError('bounded_output_required')
        if self.codec not in ('text', 'json', 'codex_jsonl', 'claude_json', 'gemini_json', 'agy_stream_json'):
            raise ValueError('executor_codec_invalid')
        if self.kind == 'agent_task' and self.codec == 'text':
            raise ValueError('agent_requires_structured_terminal_result')
        if self.input_mode not in ('goal', 'json', 'agy_stream_json') or not isinstance(self.resource_key, str) or not self.resource_key:
            raise ValueError('executor_input_or_resource_invalid')
        if self.accepts_amended_inputs and self.input_mode != 'agy_stream_json':
            raise ValueError('amended_inputs_require_structured_stream_input')
        if self.scoped_worktree_only and not self.authorized_worktree_root:
            raise ValueError('authorized_worktree_root_required')
        resume_args = tuple(self.resume_args or ())
        if resume_args:
            if (any(not isinstance(a, str) or not a or '\0' in a for a in resume_args)
                    or not any('{session_id}' in a for a in resume_args)):
                raise ValueError('executor_resume_args_invalid')
        seat_root_str: str | None = None
        if self.seat_workdir_root is not None:
            if not isinstance(self.seat_workdir_root, str) or not self.seat_workdir_root:
                raise ValueError('seat_workdir_root_invalid')
            seat_root = Path(self.seat_workdir_root)
            if not seat_root.is_absolute() or not seat_root.resolve(strict=True).is_dir():
                raise ValueError('seat_workdir_root_invalid')
            resolved_seat_root = seat_root.resolve(strict=True)
            if resolved_seat_root == cwd.resolve(strict=True):
                raise ValueError('seat_workdir_root_must_be_isolated_from_cwd')
            seat_root_str = str(resolved_seat_root)
        authorized_wt_str: str | None = None
        if self.authorized_worktree_root is not None:
            if not isinstance(self.authorized_worktree_root, str) or not self.authorized_worktree_root or '\0' in self.authorized_worktree_root:
                raise ValueError('authorized_worktree_root_invalid')
            wt_path = Path(self.authorized_worktree_root)
            if not wt_path.is_absolute() or not wt_path.resolve(strict=True).is_dir():
                raise ValueError('authorized_worktree_root_invalid')
            resolved_wt = wt_path.resolve(strict=True)
            if resolved_wt == resolved_wt.parent or resolved_wt == Path.home().resolve():
                raise ValueError('authorized_worktree_root_too_broad')
            try:
                cwd.resolve(strict=True).relative_to(resolved_wt)
            except ValueError as exc:
                raise ValueError('agy_scoped_worktree_escape_forbidden') from exc
            if seat_root_str is not None:
                try:
                    Path(seat_root_str).relative_to(resolved_wt)
                except ValueError as exc:
                    raise ValueError('agy_scoped_worktree_escape_forbidden') from exc
            authorized_wt_str = str(resolved_wt)
        try:
            mcp_scopes = validate_mcp_tool_scopes(self.mcp_tool_scopes)
        except ContractError as exc:
            raise ValueError(str(exc)) from exc
        if not isinstance(self.env, Mapping):
            raise ValueError('explicit_environment_required')
        env = dict(self.env)
        if any(not isinstance(k, str) or not k or '=' in k or '\0' in k
               or not isinstance(v, str) or '\0' in v for k, v in env.items()):
            raise ValueError('explicit_environment_invalid')
        if any(k.startswith(('ASSISTHUB_', 'HERMES_', 'MIMI_')) for k in env):
            raise ValueError('host_authority_environment_forbidden')
        if self.kind == 'agent_task':
            home = Path(env.get('HOME', ''))
            if not home.is_absolute() or not home.is_dir():
                raise ValueError('agent_private_home_required')
            info = home.stat()
            if (home.resolve() == Path.home().resolve() or info.st_uid != os.getuid()
                    or info.st_mode & 0o077):
                raise ValueError('agent_private_home_required')
            env['HOME'] = str(home.resolve())
        argv = (str(binary), *argv[1:])
        cwd_str = str(cwd.resolve())
        digest = _digest(binary)
        rev_parts: list[Any] = [
            self.name, self.kind, argv, cwd_str, env,
            self.timeout, self.output_limit, self.codec, self.resource_key, self.input_mode, digest,
        ]
        if resume_args or seat_root_str is not None or mcp_scopes:
            rev_parts.extend([resume_args, seat_root_str, mcp_scopes])
        if self.accepts_amended_inputs or authorized_wt_str is not None or self.scoped_worktree_only:
            rev_parts.extend([self.accepts_amended_inputs, authorized_wt_str, self.scoped_worktree_only])
        revision = hashlib.sha256(json.dumps(
            rev_parts, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        object.__setattr__(self, 'argv', argv)
        object.__setattr__(self, 'cwd', cwd_str)
        object.__setattr__(self, 'env', MappingProxyType(env))
        object.__setattr__(self, 'resume_args', resume_args)
        object.__setattr__(self, 'seat_workdir_root', seat_root_str)
        object.__setattr__(self, 'mcp_tool_scopes', mcp_scopes)
        object.__setattr__(self, 'authorized_worktree_root', authorized_wt_str)
        object.__setattr__(self, '_binary_digest', digest)
        object.__setattr__(self, '_revision', revision)

    def descriptor(self):
        # Only public, nonsecret metadata crosses into the attempt journal/UI.
        return dict(backend_kind='process', executor_ref=self.name,
                    executor_revision=self._revision, execution_kind=self.kind)

    def capabilities(self):
        return dict(kind=self.kind, backend_kind='process', structured_output=self.codec != 'text',
                    live_input=False, resume=bool(self.resume_args),
                    native_session_id=self.codec != 'text',
                    cancel_receipt=True, mcp_support=bool(self.mcp_tool_scopes),
                    isolated_seat_workdir=bool(self.seat_workdir_root),
                    amended_input_handoff=bool(self.accepts_amended_inputs),
                    scoped_worktree_only=bool(self.scoped_worktree_only),
                    boundary=('host-configured-scoped-worktree-process' if self.scoped_worktree_only
                              else 'host-configured-process'),
                    sandbox_verified=False)

    def available(self):
        try:
            seat_ok = True if self.seat_workdir_root is None else Path(self.seat_workdir_root).is_dir()
            wt_ok = True if self.authorized_worktree_root is None else Path(self.authorized_worktree_root).is_dir()
            return seat_ok and wt_ok and Path(self.cwd).is_dir() and _digest(self.argv[0]) == self._binary_digest
        except OSError:
            return False

    def build_argv(self, binding: Mapping[str, Any] | None = None) -> tuple[str, ...]:
        """Return pinned argv, appending validated host resume_args only when resume is supported."""
        resume_requested, raw_sid = _extract_resume_session_id(binding or {})
        if not resume_requested:
            return self.argv
        if not self.resume_args:
            raise ValueError('resume_unsupported')
        if raw_sid is None:
            raise ValueError('resume_session_id_missing')
        try:
            session_id = validate_session_id(raw_sid)
        except ContractError as exc:
            raise ValueError('resume_session_id_invalid') from exc
        expanded = tuple(arg.replace('{session_id}', session_id) for arg in self.resume_args)
        return self.argv + expanded

    def resolve_cwd(self, attempt_id: str, binding: Mapping[str, Any] | None = None, *, create: bool = True) -> str:
        """Resolve per-seat isolated working directory when configured, else pinned cwd."""
        if self.seat_workdir_root is None:
            resolved = self.cwd
        else:
            raw_seat = (binding or {}).get('seat_id') or (binding or {}).get('task_id') or attempt_id
            resolved = resolve_seat_workdir(self.seat_workdir_root, str(raw_seat), create=create)
        if self.authorized_worktree_root is not None:
            try:
                Path(resolved).resolve(strict=create).relative_to(Path(self.authorized_worktree_root).resolve(strict=True))
            except ValueError as exc:
                raise ValueError('agy_scoped_worktree_escape_forbidden') from exc
        return resolved

    def input_bytes(self, binding):
        goal = binding.get('goal')
        if not isinstance(goal, str) or len(goal.encode('utf-8')) > 1048576:
            raise ValueError('bounded_goal_required')
        recovery = binding.get('recovery_context') or {}
        if not isinstance(recovery, dict):
            raise ValueError('live_or_recovered_input_unsupported')
        recovery_inputs = recovery.get('inputs') or []
        if not isinstance(recovery_inputs, list):
            raise ValueError('live_or_recovered_input_unsupported')
        if self.input_mode == 'agy_stream_json':
            if recovery_inputs and not self.accepts_amended_inputs:
                raise ValueError('live_or_recovered_input_unsupported')
            parts = [goal]
            if binding.get('context_refs'):
                parts.append(
                    '\n\n### CONTEXT REFS\n'
                    + json.dumps(binding['context_refs'], ensure_ascii=False, allow_nan=False)
                )
            if recovery_inputs:
                sanitized_inputs = []
                for item in recovery_inputs:
                    if not isinstance(item, dict) or not isinstance(item.get('message_id'), str) or not item['message_id']:
                        raise ValueError('recovered_input_invalid')
                    entry = {
                        'message_id': item['message_id'],
                        'kind': item.get('kind'),
                        'revision': item.get('revision'),
                        'seq': item.get('seq'),
                    }
                    if 'amendment' in item:
                        entry['amendment'] = item['amendment']
                    elif 'content_ref' in item:
                        entry['content_ref'] = item['content_ref']
                    sanitized_inputs.append(entry)
                handoff_block: dict[str, Any] = {'amendments': sanitized_inputs}
                if isinstance(recovery.get('input_handoff'), dict):
                    handoff_block['input_handoff'] = recovery['input_handoff']
                parts.append(
                    '\n\n### AUTHORIZED CONTROLLER AMENDMENTS (MANDATORY)\n'
                    'The grand controller injected the following scoped revision update(s). '
                    'You MUST decompose/adjust your sub-tasks strictly inside your authorized worktree lane, '
                    'supersede prior revision outputs as instructed, and return a structured completion summary.\n'
                    + json.dumps(handoff_block, ensure_ascii=False, indent=2, allow_nan=False)
                )
            frame = {'event': 'user', 'message': {'content': ''.join(parts)}}
            raw = (json.dumps(frame, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
            if len(raw) > 1048576:
                raise ValueError('bounded_input_required')
            return raw
        # No adapter may claim amended inputs consumed without request/step evidence.
        if recovery_inputs:
            raise ValueError('live_or_recovered_input_unsupported')
        if self.input_mode == 'goal':
            if binding.get('context_refs'):
                raise ValueError('context_references_require_json_input')
            return goal.encode('utf-8')
        value = {k: binding.get(k) for k in ('goal', 'context_refs', 'task_id')}
        if binding.get('mcp_tool_scopes'):
            value['mcp_tool_scopes'] = list(binding['mcp_tool_scopes'])
        if binding.get('mcp_tools'):
            value['mcp_tools'] = list(binding['mcp_tools'])
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(raw) > 1048576:
            raise ValueError('bounded_input_required')
        return raw


@dataclass(frozen=True)
class OarProfile:
    """Host-owned OAR expert agent profile for SEAM-02 / V17M-W03 routing."""
    name: str
    runtime: str
    cwd: str
    timeout: float = 120.0
    resource_key: str = 'oar-slots'
    live_input: bool = True
    seat_workdir_root: str | None = None
    mcp_tool_scopes: tuple[str, ...] = ()
    oar_bin: str | None = None
    enforce_pin: bool = True
    check_npx: bool = False
    _revision: str = field(init=False, repr=False)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name or len(self.name) > 128:
            raise ValueError('executor_name_required')
        if not isinstance(self.runtime, str) or not self.runtime.strip():
            raise ValueError('oar_runtime_required')
        runtime = self.runtime.strip().lower()
        if runtime in _FORBIDDEN_OAR_RUNTIMES:
            raise ValueError('oar_runtime_inference_only_forbidden')
        try:
            sanitize_seat_id(runtime)
        except ContractError as exc:
            raise ValueError('oar_runtime_invalid') from exc
        cwd = Path(self.cwd)
        if not cwd.is_absolute() or not cwd.resolve(strict=True).is_dir():
            raise ValueError('authorized_working_directory_required')
        if (type(self.timeout) not in (int, float) or not math.isfinite(self.timeout)
                or not 0 < self.timeout <= 86400):
            raise ValueError('bounded_timeout_required')
        if not isinstance(self.resource_key, str) or not self.resource_key:
            raise ValueError('executor_resource_key_invalid')
        if type(self.live_input) is not bool:
            raise ValueError('oar_live_input_flag_invalid')
        if type(self.enforce_pin) is not bool or type(self.check_npx) is not bool:
            raise ValueError('oar_boolean_flag_invalid')
        seat_root_str: str | None = None
        if self.seat_workdir_root is not None:
            if not isinstance(self.seat_workdir_root, str) or not self.seat_workdir_root:
                raise ValueError('seat_workdir_root_invalid')
            seat_root = Path(self.seat_workdir_root)
            if not seat_root.is_absolute() or not seat_root.resolve(strict=True).is_dir():
                raise ValueError('seat_workdir_root_invalid')
            resolved_seat_root = seat_root.resolve(strict=True)
            if resolved_seat_root == cwd.resolve(strict=True):
                raise ValueError('seat_workdir_root_must_be_isolated_from_cwd')
            seat_root_str = str(resolved_seat_root)
        try:
            mcp_scopes = validate_mcp_tool_scopes(self.mcp_tool_scopes)
        except ContractError as exc:
            raise ValueError(str(exc)) from exc
        oar_bin_str: str | None = None
        if self.oar_bin is not None:
            if not isinstance(self.oar_bin, str) or not self.oar_bin or '\0' in self.oar_bin:
                raise ValueError('oar_binary_path_invalid')
            oar_path = Path(self.oar_bin)
            if not oar_path.is_absolute():
                raise ValueError('oar_binary_path_invalid')
            oar_bin_str = str(oar_path)
        cwd_str = str(cwd.resolve())
        revision = hashlib.sha256(json.dumps([
            self.name, 'oar', runtime, cwd_str, self.timeout, self.resource_key,
            self.live_input, seat_root_str, mcp_scopes, oar_bin_str, self.enforce_pin, self.check_npx,
        ], sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        object.__setattr__(self, 'runtime', runtime)
        object.__setattr__(self, 'cwd', cwd_str)
        object.__setattr__(self, 'seat_workdir_root', seat_root_str)
        object.__setattr__(self, 'mcp_tool_scopes', mcp_scopes)
        object.__setattr__(self, 'oar_bin', oar_bin_str)
        object.__setattr__(self, '_revision', revision)

    def descriptor(self):
        return dict(
            backend_kind='oar',
            executor_ref=self.name,
            executor_revision=self._revision,
            execution_kind='agent_task',
            oar_runtime=self.runtime,
        )

    def capabilities(self):
        return dict(
            kind='agent_task',
            backend_kind='oar',
            structured_output=True,
            live_input=bool(self.live_input),
            resume=True,
            native_session_id=True,
            cancel_receipt=True,
            mcp_support=bool(self.mcp_tool_scopes),
            isolated_seat_workdir=bool(self.seat_workdir_root),
            boundary='host-configured-oar',
            sandbox_verified=False,
        )

    def resolve_cwd(self, attempt_id: str, binding: Mapping[str, Any] | None = None, *, create: bool = True) -> str:
        if self.seat_workdir_root is None:
            return self.cwd
        raw_seat = (binding or {}).get('seat_id') or (binding or {}).get('task_id') or attempt_id
        return resolve_seat_workdir(self.seat_workdir_root, str(raw_seat), create=create)


def parse_result_with_metadata(codec, data):
    """Interpret a terminal result and any genuinely emitted native session ID."""
    text = data.decode('utf-8', 'strict').strip()
    if codec == 'text':
        return {'summary': text, 'external_session_id': None}
    if codec == 'codex_jsonl':
        events = [json.loads(line) for line in text.splitlines() if line.strip()]
        if (not events or any(not isinstance(e, dict) for e in events)
                or not any(e.get('type') == 'turn.completed' for e in events)
                or any(e.get('type') in ('error', 'turn.failed') for e in events)):
            raise ValueError('structured_terminal_required')
        replies = [e['item'].get('text') for e in events if e.get('type') == 'item.completed'
                   and isinstance(e.get('item'), dict) and e['item'].get('type') == 'agent_message']
        if not replies or not isinstance(replies[-1], str):
            raise ValueError('assistant_result_required')
        session_id = None
        for ev in events:
            raw_sid = ev.get('thread_id') or ev.get('session_id')
            if isinstance(raw_sid, str) and raw_sid.strip():
                try:
                    session_id = validate_session_id(raw_sid)
                except ContractError:
                    pass
        return {'summary': replies[-1], 'external_session_id': session_id}
    if codec == 'agy_stream_json':
        events = [json.loads(line) for line in text.splitlines() if line.strip()]
        if not events or any(not isinstance(e, dict) for e in events):
            raise ValueError('agy_stream_json_invalid')
        result_events = [
            e for e in events
            if e.get('event') == 'result' and isinstance(e.get('result'), dict)
        ]
        if not result_events:
            raise ValueError('agy_terminal_result_required')
        res = result_events[-1]['result']
        if res.get('status') != 'SUCCESS':
            raise ValueError('agy_result_not_success')
        if res.get('error'):
            raise ValueError('agy_result_error')
        denied = res.get('denied_actions')
        if denied:
            raise ValueError('agy_permission_denied')
        summary = res.get('response')
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError('agy_result_summary_required')
        raw_sid = res.get('conversation_id') or res.get('session_id')
        session_id = None
        if isinstance(raw_sid, str) and raw_sid.strip():
            try:
                session_id = validate_session_id(raw_sid)
            except ContractError:
                pass
        raw_turns = res.get('num_turns')
        num_turns = raw_turns if type(raw_turns) is int and raw_turns >= 0 else None
        return {
            'summary': summary.strip(),
            'external_session_id': session_id,
            'num_turns': num_turns,
        }
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError('structured_result_required')
    raw_sid = value.get('session_id') or value.get('external_session_id') or value.get('thread_id')
    session_id = None
    if isinstance(raw_sid, str) and raw_sid.strip():
        try:
            session_id = validate_session_id(raw_sid)
        except ContractError:
            pass
    if codec == 'claude_json':
        if value.get('type') != 'result' or value.get('is_error') is not False:
            raise ValueError('claude_terminal_required')
        summary = value.get('result')
    elif codec == 'gemini_json':
        if value.get('error'):
            raise ValueError('gemini_result_error')
        summary = value.get('response')
    else:
        if value.get('ok') is not True:
            raise ValueError('successful_json_result_required')
        summary = value.get('summary')
    if not isinstance(summary, str):
        raise ValueError('result_summary_required')
    return {'summary': summary, 'external_session_id': session_id}


def parse_result(codec, data):
    """Interpret a terminal result, not a transcript's claim that work succeeded."""
    return parse_result_with_metadata(codec, data)['summary']
