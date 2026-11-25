"""Standalone natural-language CLI runtime for Mimi (W01 / SEAM-01).

Launches cleanly outside a source checkout without requiring a frontend server
or second window. Reuses Hermes provider/model conventions (DeepSeek default,
BYOK preserved, explicit missing-credential refusal without inventing keys),
supports natural-language turns with real tool calls and session resume, and
exposes SEAM-01 privacy, mimi-ui/1 event, and UsageObservation hooks.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import urllib.error
import urllib.request
import uuid

from .config import (
    DEFAULT_MODEL,
    DEFAULT_PROVIDER,
    MissingCredentialError,
    PROVIDER_ENV_KEYS,
    resolve_provider_config,
)

UI_CONTRACT = 'mimi-ui/1'
UI_EVENT_TYPES = frozenset({
    'turn.started',
    'text.delta',
    'genui.block',
    'genui.state',
    'tool.status',
    'auth.required',
    'browser.handoff',
    'turn.completed',
    'turn.failed',
})
_SESSION_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')


@dataclass
class RedactionContext:
    """SEAM-01 request/response redaction scope."""
    principal: str
    profile: str
    account: str
    lineage: str
    auth_generation: str
    placeholders: dict = field(default_factory=dict)


class PassthroughPrivacyHook:
    """Default SEAM-01 privacy hook when no external W05 gateway is attached."""

    def redact_request(self, payload: dict, *, scope: dict) -> tuple[dict, RedactionContext]:
        ctx = RedactionContext(
            principal=str(scope.get('principal') or 'owner'),
            profile=str(scope.get('profile') or 'default'),
            account=str(scope.get('account') or 'local'),
            lineage=str(scope.get('lineage') or 'standalone'),
            auth_generation=str(scope.get('auth_generation') or '0'),
        )
        return payload, ctx

    def restore_response(self, chunk_or_message: dict | str, ctx: RedactionContext) -> dict | str:
        return chunk_or_message

    def restore_authorized_tool_args(self, tool_name: str, args: dict,
                                     ctx: RedactionContext, authority_check) -> dict:
        if authority_check is not None and not authority_check(tool_name, args, ctx):
            raise PermissionError(f'tool_authority_denied:{tool_name}')
        return dict(args)


@dataclass
class UsageObservation:
    """SEAM-01 provider and usage telemetry record (W01 -> W10)."""
    attempt_id: str
    request_id: str
    idempotency_key: str
    subsystem: str
    provider: str
    requested_model: str
    observed_model: str | None
    billing_mode: str  # "byok" | "hosted" | "unknown"
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    raw_usage: dict | None
    status: str  # "ok" | "failed" | "unknown"

    def to_dict(self) -> dict:
        return {
            'attempt_id': self.attempt_id,
            'request_id': self.request_id,
            'idempotency_key': self.idempotency_key,
            'subsystem': self.subsystem,
            'provider': self.provider,
            'requested_model': self.requested_model,
            'observed_model': self.observed_model,
            'billing_mode': self.billing_mode,
            'prompt_tokens': self.prompt_tokens,
            'completion_tokens': self.completion_tokens,
            'total_tokens': self.total_tokens,
            'raw_usage': self.raw_usage,
            'status': self.status,
        }


def make_ui_event(event_type: str, *, session_id, message_id, run_id,
                  state_revision, payload: dict | None = None) -> dict:
    """Build a canonical mimi-ui/1 event with string-normalized identities."""
    if event_type not in UI_EVENT_TYPES:
        raise ValueError(f'unsupported_ui_event_type:{event_type}')
    return {
        'contract': UI_CONTRACT,
        'type': event_type,
        'session_id': str(session_id),
        'message_id': str(message_id),
        'run_id': str(run_id),
        'state_revision': str(state_revision),
        'payload': dict(payload or {}),
    }


def format_sse_frame(event: dict) -> str:
    """Format a mimi-ui/1 event dictionary as an SSE frame."""
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


def _ensure_private_dir(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    resolved.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = resolved.stat()
    if info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise ValueError('private_state_dir_required')
    return resolved


def _validate_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
        raise ValueError('invalid_session_id')
    return session_id


class SessionStore:
    """Private on-disk session persistence for clean exit & resume."""

    def __init__(self, state_root: Path):
        self.root = _ensure_private_dir(Path(state_root))
        self.sessions_dir = _ensure_private_dir(self.root / 'sessions')

    def _path(self, session_id: str) -> Path:
        return self.sessions_dir / f'{_validate_session_id(session_id)}.json'

    def latest_session_id(self) -> str | None:
        candidates = [p for p in self.sessions_dir.glob('*.json') if p.is_file() and not p.is_symlink()]
        if not candidates:
            return None
        latest = max(candidates, key=lambda p: p.stat().st_mtime)
        return latest.stem

    def load(self, session_id: str) -> dict:
        if session_id == 'latest':
            latest = self.latest_session_id()
            if latest is None:
                raise FileNotFoundError('no_previous_session')
            session_id = latest
        path = self._path(session_id)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise ValueError('private_session_file_required')
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('session_id') != session_id:
            raise ValueError('corrupt_session_file')
        return data

    def save(self, session: dict) -> Path:
        path = self._path(session['session_id'])
        raw = (json.dumps(session, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        fd, tmp = tempfile.mkstemp(prefix='.session-', dir=self.sessions_dir)
        try:
            with os.fdopen(fd, 'wb') as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return path


def _int_or_none(value) -> int | None:
    if type(value) is int:
        return value
    return None


def _http_model_caller(payload: dict, provider_cfg: dict) -> dict:
    """Call OpenAI-compatible chat/completions endpoint using resolved provider config."""
    url = provider_cfg['base_url'].rstrip('/') + '/chat/completions'
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f"Bearer {provider_cfg['api_key']}",
    }
    req = urllib.request.Request(url, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')[:300]
        raise RuntimeError(f'provider_http_{exc.code}:{detail}') from exc


def _extract_choice(raw_response: dict) -> tuple[str, list[dict], str | None, dict | None]:
    choices = raw_response.get('choices') or []
    message = choices[0].get('message', {}) if choices and isinstance(choices[0], dict) else {}
    content = message.get('content')
    text = content if isinstance(content, str) else ''
    tool_calls = message.get('tool_calls')
    if not isinstance(tool_calls, list):
        tool_calls = []
    observed_model = raw_response.get('model')
    if not isinstance(observed_model, str) or not observed_model.strip():
        observed_model = None
    raw_usage = raw_response.get('usage')
    if not isinstance(raw_usage, dict):
        raw_usage = None
    return text, tool_calls, observed_model, raw_usage


def _parse_tool_call(call: dict) -> tuple[str, str, dict]:
    call_id = str(call.get('id') or f'call_{uuid.uuid4().hex[:8]}')
    fn = call.get('function') if isinstance(call.get('function'), dict) else {}
    name = str(fn.get('name') or call.get('name') or '')
    raw_args = fn.get('arguments') if 'arguments' in fn else call.get('arguments', {})
    if isinstance(raw_args, str):
        args = json.loads(raw_args) if raw_args.strip() else {}
    elif isinstance(raw_args, dict):
        args = dict(raw_args)
    else:
        raise ValueError(f'invalid_tool_arguments:{name}')
    if not isinstance(args, dict):
        raise ValueError(f'tool_arguments_must_be_object:{name}')
    return call_id, name, args


def _core_tool_executor(state_root: Path | None):
    """Build a tool executor backed by existing Core UDS if available."""
    def execute(tool_name: str, args: dict):
        if state_root is None:
            raise RuntimeError('no_tool_executor_configured')
        from . import backend_ops
        client = backend_ops._client(str(state_root))
        allowed = backend_ops._available(client)
        if tool_name not in allowed:
            raise PermissionError(f'operation_not_reviewed_or_currently_authorized:{tool_name}')
        return client.tool(tool_name, args)
    return execute


def _default_privacy_hook(*, privacy_mode: str = 'auto', authority_check=None, env: dict | None = None):
    """Attach the real W05 SEAM-01 gateway when requested or provisioned; never bypass on explicit demand."""
    if privacy_mode == 'passthrough':
        return PassthroughPrivacyHook()
    if privacy_mode not in ('auto', 'required'):
        raise ValueError(f'unsupported_privacy_mode:{privacy_mode}')
    env_map = env if env is not None else os.environ
    raw_flag = str(env_map.get('MIMI_PRIVACY_GATEWAY', '')).strip().lower()
    required = privacy_mode == 'required' or raw_flag in ('1', 'true', 'yes', 'required')
    if not required and raw_flag in ('0', 'false', 'no', 'passthrough'):
        return PassthroughPrivacyHook()
    has_engines = (
        importlib.util.find_spec('piighost') is not None
        and importlib.util.find_spec('presidio_analyzer') is not None
    )
    if required or has_engines:
        from deploy.hermes.privacy_gateway import build_seam01_hook
        return build_seam01_hook(default_authority_check=authority_check)
    return PassthroughPrivacyHook()


class StandaloneChatRuntime:
    """In-process standalone natural-language runtime implementing SEAM-01."""

    def __init__(
        self,
        *,
        state_root: Path | str | None = None,
        config_path: Path | str | None = None,
        provider: str | None = None,
        model: str | None = None,
        credential_file: str | None = None,
        session_id: str | None = None,
        resume: str | bool = False,
        workspace: str | None = None,
        privacy_hook=None,
        privacy_mode: str = 'auto',
        event_emitter=None,
        usage_callback=None,
        metering_service=None,
        invite_code: str | None = None,
        model_caller=None,
        tool_executor=None,
        authority_check=None,
        tools: list[dict] | None = None,
        env: dict | None = None,
        subsystem: str = 'chat_cli',
    ):
        self.state_root = Path(state_root).expanduser() if state_root else None
        self.config_path = Path(config_path).expanduser() if config_path else None
        self.env = env
        self.subsystem = subsystem
        self.authority_check = authority_check
        self.privacy_hook = (
            privacy_hook
            if privacy_hook is not None
            else _default_privacy_hook(privacy_mode=privacy_mode, authority_check=authority_check, env=env)
        )
        self.event_emitter = event_emitter
        self.metering_service = metering_service
        env_map = env if env is not None else os.environ
        self.invite_code = invite_code or env_map.get('MIMI_INVITE_CODE')
        if usage_callback is not None:
            self.usage_callback = usage_callback
        elif metering_service is not None:
            from .hosted_metering import make_usage_callback
            self.usage_callback = make_usage_callback(metering_service, invite_code=self.invite_code)
        else:
            self.usage_callback = None
        self.model_caller = model_caller or _http_model_caller
        self.tool_executor = tool_executor or _core_tool_executor(self.state_root)
        self.tools = list(tools) if tools else []

        self.store = SessionStore(self.state_root) if self.state_root is not None else None
        self.config_data = self._load_product_config()

        if resume:
            if self.store is None:
                raise ValueError('state_root_required_for_resume')
            target_id = resume if isinstance(resume, str) else (session_id or 'latest')
            self.session = self.store.load(target_id)
        else:
            sid = _validate_session_id(session_id) if session_id else f'sess-{uuid.uuid4().hex[:12]}'
            self.session = {
                'version': 1,
                'session_id': sid,
                'state_revision': 0,
                'provider': provider or self.config_data.get('provider') or DEFAULT_PROVIDER,
                'model': model or self.config_data.get('model') or DEFAULT_MODEL,
                'workspace': workspace or self.config_data.get('workspace') or os.getcwd(),
                'messages': [],
            }

        self.provider_cfg = resolve_provider_config(
            self.config_data,
            provider=provider or self.session.get('provider'),
            model=model or self.session.get('model'),
            credential_file=credential_file,
            env=self.env,
        )
        self.session['provider'] = self.provider_cfg['provider']
        self.session['model'] = self.provider_cfg['model']
        self.session['billing_mode'] = self.provider_cfg['billing_mode']
        if self.store is not None:
            self.store.save(self.session)

    def _load_product_config(self) -> dict:
        if self.config_path is None or not self.config_path.exists():
            return {}
        info = self.config_path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise ValueError('private_config_required')
        data = json.loads(self.config_path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError('config_object_required')
        return data

    def _emit_ui(self, event_type: str, *, message_id: str, run_id: str, payload: dict | None = None):
        if self.event_emitter is None:
            return
        event = make_ui_event(
            event_type,
            session_id=self.session['session_id'],
            message_id=message_id,
            run_id=run_id,
            state_revision=self.session['state_revision'],
            payload=payload,
        )
        self.event_emitter(event)

    def _emit_usage(self, *, attempt_id: str, request_id: str, idempotency_key: str,
                    observed_model: str | None, raw_usage: dict | None, status: str):
        if self.usage_callback is None:
            return
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        obs = UsageObservation(
            attempt_id=attempt_id,
            request_id=request_id,
            idempotency_key=idempotency_key,
            subsystem=self.subsystem,
            provider=self.provider_cfg['provider'],
            requested_model=self.provider_cfg['model'],
            observed_model=observed_model,
            billing_mode=self.provider_cfg['billing_mode'],
            prompt_tokens=_int_or_none(usage.get('prompt_tokens')),
            completion_tokens=_int_or_none(usage.get('completion_tokens')),
            total_tokens=_int_or_none(usage.get('total_tokens')),
            raw_usage=raw_usage,
            status=status,
        )
        self.usage_callback(obs)

    def switch_provider(self, provider: str, model: str | None = None,
                        credential_file: str | None = None) -> dict:
        """Switch active Hermes provider/model, preserving BYOK and credential checks."""
        cfg = resolve_provider_config(
            self.config_data,
            provider=provider,
            model=model,
            credential_file=credential_file,
            env=self.env,
        )
        self.provider_cfg = cfg
        self.session['provider'] = cfg['provider']
        self.session['model'] = cfg['model']
        self.session['billing_mode'] = cfg['billing_mode']
        self.session['state_revision'] += 1
        if self.store is not None:
            self.store.save(self.session)
        self._emit_ui(
            'genui.state',
            message_id=f"switch-{self.session['state_revision']}",
            run_id='provider-switch',
            payload={'provider': cfg['provider'], 'model': cfg['model'], 'billing_mode': cfg['billing_mode']},
        )
        return cfg

    def switch_model(self, model: str) -> dict:
        return self.switch_provider(self.provider_cfg['provider'], model=model)

    def save(self):
        if self.store is not None:
            self.store.save(self.session)

    def run_turn(self, user_text: str, *, max_tool_rounds: int = 8) -> dict:
        """Execute one natural-language user turn with SEAM-01 hooks and tool loop."""
        if self.provider_cfg['billing_mode'] == 'hosted' and self.metering_service is not None:
            self.metering_service.preflight('hosted', self.invite_code)
        run_id = f'run-{uuid.uuid4().hex[:12]}'
        user_msg_id = f'msg-{uuid.uuid4().hex[:12]}'
        self.session['state_revision'] += 1
        self.session['messages'].append({'role': 'user', 'content': user_text})
        self._emit_ui('turn.started', message_id=user_msg_id, run_id=run_id,
                      payload={'provider': self.provider_cfg['provider'], 'model': self.provider_cfg['model']})

        scope = {
            'principal': 'owner',
            'profile': 'default',
            'account': self.session['session_id'],
            'lineage': run_id,
            'auth_generation': str(self.session['state_revision']),
        }
        try:
            for _round in range(max_tool_rounds):
                attempt_id = f'att-{uuid.uuid4().hex[:12]}'
                request_id = f'req-{uuid.uuid4().hex[:12]}'
                idempotency_key = f"{self.session['session_id']}:{run_id}:{_round}"
                outbound_payload = {
                    'model': self.provider_cfg['model'],
                    'messages': list(self.session['messages']),
                }
                if self.tools:
                    outbound_payload['tools'] = list(self.tools)

                redacted_payload, ctx = self.privacy_hook.redact_request(outbound_payload, scope=scope)
                try:
                    raw_response = self.model_caller(redacted_payload, self.provider_cfg)
                except Exception:
                    self._emit_usage(
                        attempt_id=attempt_id,
                        request_id=request_id,
                        idempotency_key=idempotency_key,
                        observed_model=None,
                        raw_usage=None,
                        status='failed',
                    )
                    raise

                raw_text, tool_calls, observed_model, raw_usage = _extract_choice(raw_response)
                self._emit_usage(
                    attempt_id=attempt_id,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    observed_model=observed_model,
                    raw_usage=raw_usage,
                    status='ok',
                )

                assistant_msg_id = f'msg-{uuid.uuid4().hex[:12]}'
                if tool_calls:
                    # Keep outbound history redacted; only restore authorized args for tool execution.
                    self.session['messages'].append({
                        'role': 'assistant',
                        'content': raw_text,
                        'tool_calls': tool_calls,
                    })
                    for call in tool_calls:
                        call_id, tool_name, raw_args = _parse_tool_call(call)
                        self._emit_ui('tool.status', message_id=assistant_msg_id, run_id=run_id,
                                      payload={'tool': tool_name, 'call_id': call_id, 'status': 'running'})
                        restored_args = self.privacy_hook.restore_authorized_tool_args(
                            tool_name, raw_args, ctx, self.authority_check,
                        )
                        try:
                            tool_result = self.tool_executor(tool_name, restored_args)
                        except Exception as exc:
                            self._emit_ui('tool.status', message_id=assistant_msg_id, run_id=run_id,
                                          payload={'tool': tool_name, 'call_id': call_id, 'status': 'failed',
                                                   'error': type(exc).__name__})
                            raise
                        self._emit_ui('tool.status', message_id=assistant_msg_id, run_id=run_id,
                                      payload={'tool': tool_name, 'call_id': call_id, 'status': 'ok'})
                        self.session['messages'].append({
                            'role': 'tool',
                            'tool_call_id': call_id,
                            'name': tool_name,
                            'content': json.dumps(tool_result, ensure_ascii=False),
                        })
                    continue

                restored_text = self.privacy_hook.restore_response(raw_text, ctx)
                if not isinstance(restored_text, str):
                    restored_text = str(restored_text.get('content', '') if isinstance(restored_text, dict) else restored_text)
                if restored_text:
                    self._emit_ui('text.delta', message_id=assistant_msg_id, run_id=run_id,
                                  payload={'delta': restored_text})
                # Store redacted text in outbound history so decrypted secrets never re-enter outbound requests.
                self.session['messages'].append({'role': 'assistant', 'content': raw_text})
                self.session['state_revision'] += 1
                self.save()
                self._emit_ui('turn.completed', message_id=assistant_msg_id, run_id=run_id,
                              payload={'status': 'ok'})
                return {
                    'status': 'ok',
                    'text': restored_text,
                    'session_id': self.session['session_id'],
                    'state_revision': self.session['state_revision'],
                }

            raise RuntimeError('max_tool_rounds_exceeded')
        except Exception as exc:
            self._emit_ui('turn.failed', message_id=user_msg_id, run_id=run_id,
                          payload={'error': type(exc).__name__, 'reason': str(exc)})
            raise


_CLI_HELP = """Commands:
  /help                         Show this help
  /provider <name> [model]      Switch provider (and optional model)
  /model <model>                Switch model on current provider
  /session                      Show current session, provider, model, billing_mode
  /exit | /quit                 Save session and exit
"""


def run_cli(
    *,
    state_root: Path | str | None = None,
    config_path: Path | str | None = None,
    provider: str | None = None,
    model: str | None = None,
    credential_file: str | None = None,
    session_id: str | None = None,
    resume: str | bool = False,
    workspace: str | None = None,
    prompt: str | None = None,
    input_stream=None,
    output_stream=None,
    runtime_factory=StandaloneChatRuntime,
    **runtime_kwargs,
) -> int:
    in_stream = input_stream if input_stream is not None else sys.stdin
    out = output_stream if output_stream is not None else sys.stdout
    try:
        runtime = runtime_factory(
            state_root=state_root,
            config_path=config_path,
            provider=provider,
            model=model,
            credential_file=credential_file,
            session_id=session_id,
            resume=resume,
            workspace=workspace,
            **runtime_kwargs,
        )
    except (MissingCredentialError, ValueError, FileNotFoundError, OSError) as exc:
        out.write(f'[error] {exc}\n')
        return 2

    if prompt is not None:
        try:
            result = runtime.run_turn(prompt)
            out.write(result['text'] + '\n')
            return 0
        except Exception as exc:
            out.write(f'[error] {exc}\n')
            return 1

    out.write(
        f"Mimi Chat ({runtime.provider_cfg['provider']}/{runtime.provider_cfg['model']}, "
        f"session={runtime.session['session_id']}, billing={runtime.provider_cfg['billing_mode']})\n"
    )
    out.write("Type /help for commands, /exit to quit.\n")
    while True:
        out.write('\nmimi> ')
        out.flush()
        try:
            line = in_stream.readline()
        except KeyboardInterrupt:
            runtime.save()
            out.write('\nSaved and exited.\n')
            return 0
        if not line:
            runtime.save()
            out.write('\nSaved and exited.\n')
            return 0
        text = line.strip()
        if not text:
            continue
        if text in ('/exit', '/quit'):
            runtime.save()
            out.write('Saved and exited.\n')
            return 0
        if text == '/help':
            out.write(_CLI_HELP)
            continue
        if text == '/session':
            out.write(json.dumps({
                'session_id': runtime.session['session_id'],
                'state_revision': runtime.session['state_revision'],
                'provider': runtime.provider_cfg['provider'],
                'model': runtime.provider_cfg['model'],
                'billing_mode': runtime.provider_cfg['billing_mode'],
                'messages': len(runtime.session['messages']),
            }, ensure_ascii=False) + '\n')
            continue
        if text.startswith('/provider'):
            parts = text.split()
            if len(parts) < 2 or len(parts) > 3:
                out.write('[error] usage: /provider <name> [model]\n')
                continue
            try:
                cfg = runtime.switch_provider(parts[1], parts[2] if len(parts) == 3 else None)
                out.write(f"Switched to {cfg['provider']}/{cfg['model']} (billing={cfg['billing_mode']})\n")
            except (MissingCredentialError, ValueError) as exc:
                out.write(f'[error] {exc}\n')
            continue
        if text.startswith('/model'):
            parts = text.split(maxsplit=1)
            if len(parts) != 2 or not parts[1].strip():
                out.write('[error] usage: /model <model>\n')
                continue
            try:
                cfg = runtime.switch_model(parts[1].strip())
                out.write(f"Switched to {cfg['provider']}/{cfg['model']}\n")
            except (MissingCredentialError, ValueError) as exc:
                out.write(f'[error] {exc}\n')
            continue
        try:
            result = runtime.run_turn(text)
            out.write(result['text'] + '\n')
        except Exception as exc:
            out.write(f'[error] {exc}\n')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='mimi chat', description=__doc__)
    parser.add_argument('--state-root', help='Optional private state root for session resume and Core tools.')
    parser.add_argument('--config', help='Optional private product config JSON path.')
    parser.add_argument('--provider', choices=tuple(PROVIDER_ENV_KEYS))
    parser.add_argument('--model')
    parser.add_argument('--credential-file')
    parser.add_argument('--session-id')
    parser.add_argument('--resume', nargs='?', const='latest', default=False,
                        help='Resume a previous session ID (or latest).')
    parser.add_argument('--workspace')
    parser.add_argument('--privacy-gateway', action='store_true',
                        help='Require the W05 Presidio+piighost privacy gateway (fail closed if unavailable).')
    parser.add_argument('--invite-code', help='Optional hosted inference invite code for metered mode.')
    parser.add_argument('-p', '--prompt', help='Run a single natural-language turn and exit.')
    args = parser.parse_args(argv)
    return run_cli(
        state_root=args.state_root,
        config_path=args.config,
        provider=args.provider,
        model=args.model,
        credential_file=args.credential_file,
        session_id=args.session_id,
        resume=args.resume,
        workspace=args.workspace,
        prompt=args.prompt,
        privacy_mode='required' if args.privacy_gateway else 'auto',
        invite_code=args.invite_code,
    )


if __name__ == '__main__':
    raise SystemExit(main())
