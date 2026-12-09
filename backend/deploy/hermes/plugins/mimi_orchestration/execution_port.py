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
from types import MappingProxyType
from typing import Mapping, Protocol, runtime_checkable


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
    _revision: str = field(init=False, repr=False)
    _binary_digest: str = field(init=False, repr=False)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name or len(self.name) > 128:
            raise ValueError('executor_name_required')
        if self.kind not in ('tool_exec', 'agent_task'):
            raise ValueError('process_execution_kind_invalid')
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
        if self.codec not in ('text', 'json', 'codex_jsonl', 'claude_json', 'gemini_json'):
            raise ValueError('executor_codec_invalid')
        if self.kind == 'agent_task' and self.codec == 'text':
            raise ValueError('agent_requires_structured_terminal_result')
        if self.input_mode not in ('goal', 'json') or not isinstance(self.resource_key, str) or not self.resource_key:
            raise ValueError('executor_input_or_resource_invalid')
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
        cwd = str(cwd.resolve())
        digest = _digest(binary)
        revision = hashlib.sha256(json.dumps([self.name, self.kind, argv, cwd, env,
            self.timeout, self.output_limit, self.codec, self.resource_key, self.input_mode, digest],
            sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        object.__setattr__(self, 'argv', argv)
        object.__setattr__(self, 'cwd', cwd)
        object.__setattr__(self, 'env', MappingProxyType(env))
        object.__setattr__(self, '_binary_digest', digest)
        object.__setattr__(self, '_revision', revision)

    def descriptor(self):
        # Only public, nonsecret metadata crosses into the attempt journal/UI.
        return dict(backend_kind='process', executor_ref=self.name,
                    executor_revision=self._revision, execution_kind=self.kind)

    def capabilities(self):
        return dict(kind=self.kind, structured_output=self.codec != 'text',
                    live_input=False, resume=False, cancel_receipt=True,
                    boundary='host-configured-process', sandbox_verified=False)

    def available(self):
        try:
            return Path(self.cwd).is_dir() and _digest(self.argv[0]) == self._binary_digest
        except OSError:
            return False

    def input_bytes(self, binding):
        goal = binding.get('goal')
        if not isinstance(goal, str) or len(goal.encode('utf-8')) > 1048576:
            raise ValueError('bounded_goal_required')
        recovery = binding.get('recovery_context') or {}
        # No adapter may claim amended inputs consumed without request/step evidence.
        if not isinstance(recovery, dict) or recovery.get('inputs'):
            raise ValueError('live_or_recovered_input_unsupported')
        if self.input_mode == 'goal':
            if binding.get('context_refs'):
                raise ValueError('context_references_require_json_input')
            return goal.encode('utf-8')
        value = {k: binding.get(k) for k in ('goal', 'context_refs', 'task_id')}
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(raw) > 1048576:
            raise ValueError('bounded_input_required')
        return raw


def parse_result(codec, data):
    """Interpret a terminal result, not a transcript's claim that work succeeded."""
    text = data.decode('utf-8', 'strict').strip()
    if codec == 'text':
        return text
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
        return replies[-1]
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError('structured_result_required')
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
    return summary
