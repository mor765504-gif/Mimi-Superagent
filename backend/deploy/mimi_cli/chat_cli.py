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
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .config import (
    DEFAULT_MODEL,
    DEFAULT_PROVIDER,
    MissingCredentialError,
    PROVIDER_ENV_KEYS,
    resolve_provider_config,
)
from .mimi_node_seam import (
    NodeSeamError,
    NodeSeamRegistry,
    validate_environment_id,
)

UI_CONTRACT = 'mimi-ui/1'
PLAIN_PROJECTION_VERSION = 'v17m-plain/1'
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
_PLAIN_FAST_TRIGGER_RE = re.compile(
    r'```mimi-ui|~~~mimi-ui|\[(?:cite|img|ref):|sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}|'
    r'gh[pous]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|'
    r'AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._~+/-]{12,}|ui26_session=|'
    r'eyJ[A-Za-z0-9_-]{10,}\.eyJ|BEGIN [A-Z0-9 ]*PRIVATE KEY|https?://[^/\s:@]+:[^/\s@]+@',
    re.IGNORECASE,
)
_CLI_PLAIN_NODE_RUNNER = r"""
import { pathToFileURL } from 'node:url';
const mod = await import(pathToFileURL(process.argv[1]).href);
let raw = '';
for await (const chunk of process.stdin) raw += chunk;
const req = JSON.parse(raw || '{}');
const text = mod.projectMessagePlainText(req.message, req.options || {});
process.stdout.write(JSON.stringify({ version: mod.PLAIN_PROJECTION_VERSION, text }));
""".strip()


def _find_plain_projector_path(projector_path: Path | str | None = None) -> Path | None:
    if projector_path is not None:
        candidate = Path(projector_path).expanduser().resolve()
        return candidate if candidate.is_file() else None
    env_override = os.environ.get('MIMI_PLAIN_PROJECTOR_PATH')
    if env_override:
        candidate = Path(env_override).expanduser().resolve()
        if candidate.is_file():
            return candidate
    here = Path(__file__).resolve()
    for ancestor in (here.parents[2], here.parents[1]):
        candidate = ancestor / 'frontend' / 'web' / 'shared' / 'genui' / 'plain-projector.js'
        if candidate.is_file():
            return candidate
    return None


def _redact_cli_secrets(text: str) -> str:
    if not text:
        return ''
    out = re.sub(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----', '[REDACTED_PRIVATE_KEY]', text)
    out = re.sub(r'(https?://)([^/\s:@]+):([^/\s@]+)@', r'\1', out, flags=re.IGNORECASE)
    out = re.sub(r'\b(Bearer)\s+[A-Za-z0-9._~+/-]{12,}=*', r'\1 [REDACTED]', out, flags=re.IGNORECASE)
    out = re.sub(r'\b(ui26_session|sessionid|connect\.sid)=[^\s;,\'"]+', r'\1=[REDACTED]', out, flags=re.IGNORECASE)
    out = re.sub(r'\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b', '[REDACTED_JWT]', out)
    out = re.sub(
        r'\b(?:sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}|gh[pous]_[A-Za-z0-9]{20,}|'
        r'github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b',
        '[REDACTED]',
        out,
    )
    return out


def _fallback_project_plain_text(
    message_or_text,
    *,
    refs: dict | list | None = None,
    status: str | None = None,
    tool_results: list[dict] | None = None,
    artifacts: list[dict] | None = None,
    sources: list[dict] | None = None,
) -> str:
    """Honest fallback when plain-projector.js or node is unavailable outside a checkout."""
    ref_map: dict[str, dict] = {}
    if isinstance(refs, dict):
        for k, v in refs.items():
            if isinstance(v, dict):
                ref_map[str(k)] = v
    elif isinstance(refs, list):
        for item in refs:
            if isinstance(item, dict) and item.get('ref'):
                ref_map[str(item['ref'])] = item

    if isinstance(message_or_text, dict):
        raw_text = str(message_or_text.get('content') or message_or_text.get('text') or '')
        status = status or message_or_text.get('failure') or message_or_text.get('status')
        tool_results = tool_results or message_or_text.get('tool_results')
        artifacts = artifacts or message_or_text.get('artifacts')
        sources = sources or message_or_text.get('sources')
    else:
        raw_text = str(message_or_text or '')

    def _replace_ref(match: re.Match) -> str:
        kind, body, label = match.group(1), match.group(2), match.group(3) or ''
        resolved = ref_map.get(body) or ref_map.get(f'{kind}:{body}')
        if not resolved or resolved.get('unverified') is True or resolved.get('status') == 'unverified':
            shown = _redact_cli_secrets(label or body)
            if kind == 'img':
                return f'[图片 · unverified] {shown} ({body})'
            return f'[{shown} ({body}, unverified)]'
        url = str(resolved.get('source_url') or resolved.get('url') or '').strip()
        parsed = urllib.parse.urlsplit(url)
        clean_url = f'{parsed.scheme}://{parsed.hostname}{parsed.path or ""}' if parsed.scheme in ('http', 'https') and parsed.hostname else ''
        shown = _redact_cli_secrets(label or str(resolved.get('title') or body))
        if kind == 'img':
            return f'[图片] {shown} ({body})' + (f' - {clean_url}' if clean_url else '')
        return f'[{shown} ({clean_url})]' if clean_url else f'[{shown} ({body})]'

    text = re.sub(r'\[(cite|img|ref):([A-Za-z0-9:_-]+)(?:\|([^\]\n]*))?\]', _replace_ref, raw_text)
    text = re.sub(r'```mimi-ui\n([\s\S]*?)```', lambda m: re.sub(r'<[^>]+>', ' ', m.group(1)).strip(), text)
    text = _redact_cli_secrets(text)
    extras: list[str] = []
    if isinstance(tool_results, list) and tool_results:
        lines = ['Tools:']
        for item in tool_results:
            if isinstance(item, dict):
                lines.append(f"- {_redact_cli_secrets(str(item.get('tool') or item.get('name') or 'tool'))} [{_redact_cli_secrets(str(item.get('status') or 'ok'))}]")
        if len(lines) > 1:
            extras.append('\n'.join(lines))
    if isinstance(artifacts, list) and artifacts:
        lines = ['Artifacts:']
        for art in artifacts:
            if isinstance(art, dict):
                aid = art.get('artifact_id') or art.get('material_id') or art.get('id') or art.get('ref') or ''
                parts = [f'id: {aid}'] if aid else []
                if art.get('version'):
                    parts.append(f"version: {art['version']}")
                chk = art.get('sha256') or art.get('checksum')
                if chk:
                    parts.append(f'checksum: {chk}')
                parts.append(f"status: {art.get('status') or 'ready'}")
                lines.append(f"- [Artifact] {_redact_cli_secrets(str(art.get('name') or aid or 'artifact'))} ({' | '.join(parts)})")
        if len(lines) > 1:
            extras.append('\n'.join(lines))
    if isinstance(sources, list) and sources:
        lines = ['Sources:']
        for src in sources:
            if isinstance(src, dict):
                title = _redact_cli_secrets(str(src.get('title') or src.get('label') or src.get('ref') or 'source'))
                url = str(src.get('source_url') or src.get('url') or '').strip()
                lines.append(f'- {title}' + (f' - {url}' if url else ''))
        if len(lines) > 1:
            extras.append('\n'.join(lines))
    if status in ('failed', 'unavailable', 'unverified') and status not in text:
        extras.append(f'[status: {status}]')
    return '\n\n'.join([text.rstrip(), *extras]) if extras else text


def project_cli_plain_text(
    message_or_text,
    *,
    refs: dict | list | None = None,
    include_actions: bool = True,
    status: str | None = None,
    tool_results: list[dict] | None = None,
    artifacts: list[dict] | None = None,
    sources: list[dict] | None = None,
    projector_path: Path | str | None = None,
    node: str | None = None,
) -> str:
    """Project rich content/GenUI/refs into canonical plain text via shared plain-projector.js."""
    if (
        isinstance(message_or_text, str)
        and not refs
        and not tool_results
        and not artifacts
        and not sources
        and status not in ('failed', 'unavailable', 'unverified')
        and not _PLAIN_FAST_TRIGGER_RE.search(message_or_text)
    ):
        return message_or_text

    script = _find_plain_projector_path(projector_path)
    node_bin = node or shutil.which('node')
    if script is not None and node_bin:
        opts: dict = {'includeActions': bool(include_actions)}
        if refs is not None:
            opts['refs'] = refs
        if status is not None:
            opts['status'] = status
        if tool_results:
            opts['tool_results'] = tool_results
        if artifacts:
            opts['artifacts'] = artifacts
        if sources:
            opts['sources'] = sources
        try:
            proc = subprocess.run(
                [node_bin, '--input-type=module', '-e', _CLI_PLAIN_NODE_RUNNER, str(script)],
                input=json.dumps({'message': message_or_text, 'options': opts}, ensure_ascii=False),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                parsed = json.loads(proc.stdout)
                if isinstance(parsed, dict) and isinstance(parsed.get('text'), str):
                    return parsed['text']
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass

    return _fallback_project_plain_text(
        message_or_text,
        refs=refs,
        status=status,
        tool_results=tool_results,
        artifacts=artifacts,
        sources=sources,
    )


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


def _compact_safe_sources(tool_result: dict) -> list[dict]:
    """Extract compact http(s) source refs without leaking credentials or full payloads."""
    raw_items = []
    if isinstance(tool_result.get('sources'), list):
        raw_items.extend(tool_result['sources'])
    data = tool_result.get('data') if isinstance(tool_result.get('data'), dict) else {}
    for key in ('candidates', 'items', 'sources'):
        if isinstance(data.get(key), list):
            raw_items.extend(data[key])
    out = []
    seen = set()
    for item in raw_items:
        if isinstance(item, str):
            url = item
            title = None
        elif isinstance(item, dict):
            url = item.get('url') or item.get('canonical_url') or ''
            if not url and isinstance(item.get('source_ref'), dict):
                url = item['source_ref'].get('url') or ''
            if not url and isinstance(item.get('material_ref'), dict):
                sref = item['material_ref'].get('source_ref')
                if isinstance(sref, dict):
                    url = sref.get('url') or ''
            title = item.get('title') or item.get('label')
        else:
            continue
        if not isinstance(url, str):
            continue
        parsed = urllib.parse.urlsplit(url.strip())
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            continue
        # Strip credentials and query/fragment when forwarding compact citation summary
        clean_host = parsed.hostname or ''
        clean_url = f'{parsed.scheme}://{clean_host}{parsed.path or ""}'
        if clean_url in seen:
            continue
        seen.add(clean_url)
        entry = {'domain': clean_host.lower(), 'url': clean_url}
        if isinstance(title, str) and title.strip():
            entry['title'] = title.strip()[:120]
        out.append(entry)
        if len(out) >= 12:
            break
    return out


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


SUPPORTED_PRIVACY_TRANSPORTS = frozenset({
    'http_json',
    'openai_chat_completions',
    'openai_responses',
    'codex_responses',
    'anthropic_messages',
    'auxiliary_json',
})

UNSUPPORTED_PRIVACY_TRANSPORTS = frozenset({
    'external_oar_agent',
    'third_party_site',
    'opaque_cli_pty',
    'raw_binary_transport',
})

MODEL_REQUEST_ENTRYPOINTS = (
    {'id': 'primary_t0_turn', 'surface': 'StandaloneChatRuntime.run_turn', 'transport': 'openai_chat_completions', 'protected': True},
    {'id': 'codex_responses_turn', 'surface': 'StandaloneChatRuntime.run_codex_turn', 'transport': 'codex_responses', 'protected': True},
    {'id': 'auxiliary_title', 'surface': 'StandaloneChatRuntime.run_auxiliary_call(title)', 'transport': 'auxiliary_json', 'protected': True},
    {'id': 'auxiliary_compaction', 'surface': 'StandaloneChatRuntime.run_auxiliary_call(compaction)', 'transport': 'auxiliary_json', 'protected': True},
    {'id': 'auxiliary_moa', 'surface': 'StandaloneChatRuntime.run_auxiliary_call(moa)', 'transport': 'auxiliary_json', 'protected': True},
    {'id': 'http_model_caller', 'surface': '_http_model_caller', 'transport': 'http_json', 'protected': True},
    {'id': 'external_oar_agent', 'surface': 'external_oar_internal_reasoning', 'transport': 'external_oar_agent', 'protected': False},
    {'id': 'third_party_site', 'surface': 'third_party_site_requests', 'transport': 'third_party_site', 'protected': False},
)


def _privacy_refusal_cls():
    try:
        from deploy.hermes.privacy_gateway.gateway import PrivacyRefusal
        return PrivacyRefusal
    except Exception:
        return ValueError


def _is_passthrough_hook(hook) -> bool:
    return hook is None or isinstance(hook, PassthroughPrivacyHook) or bool(getattr(hook, 'is_passthrough', False))


def _http_model_caller(
    payload: dict,
    provider_cfg: dict,
    *,
    privacy_hook=None,
    scope: dict | None = None,
    privacy_mode: str = 'auto',
    transport: str = 'openai_chat_completions',
) -> dict:
    """Call OpenAI-compatible chat/completions endpoint using resolved provider config."""
    refusal_cls = _privacy_refusal_cls()
    if transport not in SUPPORTED_PRIVACY_TRANSPORTS:
        raise refusal_cls(f'unsupported_transport_for_privacy_mode:{transport}')
    if privacy_mode == 'required' and _is_passthrough_hook(privacy_hook):
        raise refusal_cls('passthrough_forbidden_in_required_privacy_mode')
    wire_payload = payload
    if privacy_hook is not None and not _is_passthrough_hook(privacy_hook):
        if scope is None:
            raise refusal_cls('privacy_scope_required_for_http_egress')
        if hasattr(privacy_hook, 'prepare_request'):
            wire_payload, body, _ctx = privacy_hook.prepare_request(payload, scope=scope, transport=transport)
        else:
            wire_payload, _ctx = privacy_hook.redact_request(payload, scope=scope)
            body = json.dumps(wire_payload, ensure_ascii=False).encode('utf-8')
    else:
        body = json.dumps(wire_payload, ensure_ascii=False).encode('utf-8')
    url = provider_cfg['base_url'].rstrip('/') + '/chat/completions'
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


def _default_core_tool_defs(state_root: Path | None) -> list[dict]:
    """Best-effort discovery of live reviewed Core tool schemas for standalone CLI turns."""
    if state_root is None:
        return []
    root = Path(state_root).expanduser()
    if not (root / 'authority' / 'native-binding.json').is_file() or not (root / 'core.sock').exists():
        return []
    try:
        from . import backend_ops
        client = backend_ops._client(str(root))
        allowed = sorted(backend_ops._available(client))
        return [
            {
                'type': 'function',
                'function': {
                    'name': name,
                    'description': f'Authorized Mimi Core tool: {name}',
                    'parameters': {'type': 'object', 'properties': {}},
                },
            }
            for name in allowed
        ]
    except Exception:
        return []


def _default_privacy_hook(
    *,
    privacy_mode: str = 'auto',
    authority_check=None,
    env: dict | None = None,
    vault_dir: Path | str | None = None,
):
    """Attach the real W05 SEAM-01 gateway when requested or provisioned; never bypass on explicit demand."""
    env_map = env if env is not None else os.environ
    raw_flag = str(env_map.get('MIMI_PRIVACY_GATEWAY', '')).strip().lower()
    env_required = raw_flag in ('1', 'true', 'yes', 'required')
    if privacy_mode == 'passthrough':
        if env_required:
            raise ValueError('passthrough_forbidden_in_required_privacy_mode')
        return PassthroughPrivacyHook()
    if privacy_mode not in ('auto', 'required'):
        raise ValueError(f'unsupported_privacy_mode:{privacy_mode}')
    required = privacy_mode == 'required' or env_required
    if not required and raw_flag in ('0', 'false', 'no', 'passthrough'):
        return PassthroughPrivacyHook()
    has_engines = (
        importlib.util.find_spec('piighost') is not None
        and importlib.util.find_spec('presidio_analyzer') is not None
    )
    if required or has_engines:
        from deploy.hermes.privacy_gateway import build_seam01_hook
        hook_kwargs = {'default_authority_check': authority_check}
        if vault_dir is not None:
            hook_kwargs['vault_dir'] = vault_dir
        return build_seam01_hook(**hook_kwargs)
    return PassthroughPrivacyHook()


_TERMINAL_RUN_STATUSES = frozenset({'completed', 'failed', 'cancelled'})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _read_private_secret_file(path: Path) -> str:
    resolved = path.expanduser()
    info = resolved.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise PermissionError('private_owned_secret_file_required')
    value = resolved.read_text(encoding='utf-8').rstrip('\r\n')
    if not value:
        raise ValueError('empty_local_password_file')
    return value


def _parse_sse_lines(lines):
    """Parse SSE text/byte lines into (event_name, parsed_json_payload) tuples."""
    event_name = None
    data_chunks = []
    for raw_line in lines:
        line = raw_line.decode('utf-8', errors='replace') if isinstance(raw_line, (bytes, bytearray)) else str(raw_line)
        line = line.rstrip('\r\n')
        if not line:
            if data_chunks:
                raw_data = '\n'.join(data_chunks)
                try:
                    payload = json.loads(raw_data)
                except ValueError:
                    payload = {'raw': raw_data}
                yield (event_name or 'message', payload)
            event_name = None
            data_chunks = []
            continue
        if line.startswith(':'):
            continue
        if line.startswith('event:'):
            event_name = line[6:].strip()
        elif line.startswith('data:'):
            data_chunks.append(line[5:].lstrip())
    if data_chunks:
        raw_data = '\n'.join(data_chunks)
        try:
            payload = json.loads(raw_data)
        except ValueError:
            payload = {'raw': raw_data}
        yield (event_name or 'message', payload)


class HostSessionClient:
    """Cross-client Mimi host HTTP/SSE client reusing Mac WKWebView & Web UI auth/session/run parity.

    Authenticates against the local Mimi host (`http://127.0.0.1:18260`) via `POST /api/local-login`
    using the owner-private `<state_root>/authority/local-password` file (yielding the same
    `ui26_session` cookie used by Web/Mac), verifies `/api/context`, and subscribes to or reads
    existing runs without ever re-submitting user messages.
    """

    def __init__(
        self,
        host_url: str = 'http://127.0.0.1:18260',
        *,
        state_root: Path | str | None = None,
        password_file: Path | str | None = None,
        session_cookie: str | None = None,
        allow_non_loopback: bool = False,
        timeout: float = 30.0,
        opener=None,
    ):
        parsed = urllib.parse.urlsplit(str(host_url).strip())
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('invalid_host_url')
        if not allow_non_loopback and parsed.hostname not in ('127.0.0.1', 'localhost'):
            raise ValueError('loopback_host_url_required')
        self.host_url = f'{parsed.scheme}://{parsed.netloc}'
        self.host_header = parsed.netloc
        self.origin = self.host_url
        self.state_root = Path(state_root).expanduser() if state_root else None
        self.password_file = Path(password_file).expanduser() if password_file else None
        self.timeout = float(timeout)
        self._opener = opener or urllib.request.build_opener(_NoRedirectHandler())
        self._cookie = f'ui26_session={session_cookie}' if session_cookie and '=' not in session_cookie else session_cookie
        self.auth_context: dict | None = None

    def _password_path(self) -> Path:
        if self.password_file is not None:
            return self.password_file
        if self.state_root is not None:
            return self.state_root / 'authority' / 'local-password'
        raise MissingCredentialError('missing_local_password_source:provide --state-root or password_file')

    def _headers(self, *, accept: str = 'application/json', has_body: bool = False) -> dict[str, str]:
        headers = {
            'Host': self.host_header,
            'Origin': self.origin,
            'Accept': accept,
        }
        if has_body:
            headers['Content-Type'] = 'application/json'
        if self._cookie:
            headers['Cookie'] = self._cookie
        return headers

    def _request_json(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict, dict]:
        if not path.startswith('/'):
            raise ValueError('relative_api_path_required')
        data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        req = urllib.request.Request(
            self.host_url + path,
            data=data,
            headers=self._headers(accept='application/json', has_body=data is not None),
            method=method,
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
                payload = json.loads(raw) if raw.strip() else {}
                return resp.status, payload, dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode('utf-8', errors='replace')
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except ValueError:
                payload = {'error': {'code': f'HTTP_{exc.code}', 'message': raw[:200]}}
            return exc.code, payload, dict(exc.headers.items()) if exc.headers else {}

    def authenticate(self) -> dict:
        """Reuse Mac/Web local-login cookie exchange when no session cookie is attached yet."""
        if not self._cookie:
            password = _read_private_secret_file(self._password_path())
            status, payload, headers = self._request_json('POST', '/api/local-login', {'password': password})
            if status != 200:
                code = (payload.get('error') or {}).get('code') if isinstance(payload, dict) else f'HTTP_{status}'
                raise PermissionError(f'local_login_failed:{code or status}')
            set_cookie = None
            for k, v in headers.items():
                if k.lower() == 'set-cookie' and 'ui26_session=' in v:
                    set_cookie = v.split(';', 1)[0].strip()
                    break
            if not set_cookie:
                raise PermissionError('local_login_missing_session_cookie')
            self._cookie = set_cookie
        return self.get_context()

    def get_context(self) -> dict:
        status, payload, _ = self._request_json('GET', '/api/context')
        if status != 200 or not isinstance(payload, dict):
            raise RuntimeError(f'host_context_unavailable:{status}')
        auth = payload.get('auth') or {}
        if not auth.get('authenticated') and not payload.get('fixture'):
            raise PermissionError('host_auth_required')
        self.auth_context = payload
        return payload

    def list_sessions(self) -> list[dict]:
        status, payload, _ = self._request_json('GET', '/api/features/target_role/sessions')
        if status != 200:
            raise RuntimeError(f'list_sessions_failed:{status}')
        return list(payload.get('data') or [])

    def create_session(self, *, title: str | None = None) -> dict:
        body = {'title': title} if title else {}
        status, payload, _ = self._request_json('POST', '/api/features/target_role/sessions', body)
        if status not in (200, 201):
            raise RuntimeError(f'create_session_failed:{status}')
        return payload

    def get_history(self, session_id: str) -> dict:
        sid = urllib.parse.quote(str(session_id), safe='')
        status, payload, _ = self._request_json('GET', f'/api/features/target_role/sessions/{sid}/messages')
        if status != 200:
            raise RuntimeError(f'get_history_failed:{status}')
        return payload

    def get_run(self, session_id: str, run_id: str) -> dict:
        sid = urllib.parse.quote(str(session_id), safe='')
        rid = urllib.parse.quote(str(run_id), safe='')
        status, payload, _ = self._request_json('GET', f'/api/features/target_role/sessions/{sid}/runs/{rid}')
        if status != 200:
            raise RuntimeError(f'get_run_failed:{status}')
        return payload

    def get_plain(self, session_id: str, message_id: str, *, block_id: str | None = None) -> dict:
        """Fetch canonical server-side semantic plain projection for a message/block."""
        params = {'session_id': str(session_id), 'message_id': str(message_id)}
        if block_id:
            params['block_id'] = str(block_id)
        query = urllib.parse.urlencode(params)
        status, payload, _ = self._request_json('GET', f'/api/features/gu_actions/plain?{query}')
        if status in (404, 503):
            status, payload, _ = self._request_json('GET', f'/api/features/gu_renderer/plain?{query}')
        if status != 200 or not isinstance(payload, dict):
            raise RuntimeError(f'get_plain_failed:{status}')
        return payload

    def _resolve_host_plain_text(self, session_id: str, raw_text: str, *, message_id: str | None = None, status: str | None = None) -> str:
        if message_id and _PLAIN_FAST_TRIGGER_RE.search(raw_text or ''):
            try:
                plain_resp = self.get_plain(session_id, message_id)
                if isinstance(plain_resp.get('text'), str):
                    return plain_resp['text']
            except Exception:
                pass
        return project_cli_plain_text(
            raw_text,
            status=status if status in ('failed', 'unavailable', 'unverified') else None,
        )

    def stop_run(
        self,
        session_id: str,
        run_id: str,
        *,
        scope: str = 'current_turn',
        target_id: str | None = None,
        request_key: str | None = None,
    ) -> dict:
        """Issue Seam-1 scoped stop without faking cancellation when unsupported."""
        if scope not in ('current_turn', 'worker', 'task_tree'):
            raise ValueError(f'invalid_stop_scope:{scope}')
        sid = urllib.parse.quote(str(session_id), safe='')
        rid = urllib.parse.quote(str(run_id), safe='')
        body = {
            'scope': scope,
            'request_key': request_key or f'cli-stop-{uuid.uuid4().hex[:12]}',
        }
        if target_id:
            body['target_id'] = str(target_id)
        status, payload, _ = self._request_json('POST', f'/api/features/target_role/sessions/{sid}/runs/{rid}/stop', body)
        if status in (404, 405, 501, 503):
            return {
                'run_id': str(run_id),
                'session_id': str(session_id),
                'scope': scope,
                'status': 'unknown',
                'terminal': False,
                'error': 'STOP_UNSUPPORTED',
                'http_status': status,
            }
        if status != 200:
            raise RuntimeError(f'stop_run_failed:{status}')
        return payload

    def _emit_normalized_event(self, event_emitter, event_name: str, payload: dict, *, session_id: str, run_id: str, seq: int | None):
        if event_emitter is None:
            return
        if payload.get('contract') == UI_CONTRACT and payload.get('type') in UI_EVENT_TYPES:
            event_emitter(payload)
            return
        msg_id = str(payload.get('message_id') or payload.get('stream_message_id') or f'{run_id}:msg')
        rev = str(seq if seq is not None else 0)
        mapping = {
            'run.started': ('turn.started', payload),
            'assistant.delta': ('text.delta', {'delta': payload.get('delta', ''), 'seq': seq}),
            'tool.status': ('tool.status', payload),
            'browser.handoff': ('browser.handoff', payload),
            'run.completed': ('turn.completed', {'status': 'completed', 'seq': seq}),
            'run.cancelled': ('turn.completed', {'status': 'cancelled', 'seq': seq}),
            'run.failed': ('turn.failed', {'error': payload.get('error') or 'run_failed', 'seq': seq}),
        }
        if event_name in mapping:
            ev_type, ev_payload = mapping[event_name]
            event_emitter(
                make_ui_event(
                    ev_type,
                    session_id=str(payload.get('session_id') or session_id),
                    message_id=msg_id,
                    run_id=str(payload.get('run_id') or run_id),
                    state_revision=rev,
                    payload=ev_payload,
                )
            )

    def subscribe_run(
        self,
        session_id: str,
        run_id: str,
        *,
        after_seq: int = -1,
        event_emitter=None,
    ) -> dict:
        """Observe an active or completed run without re-submitting any user message.

        Prefers Seam-1 SSE (`GET /sessions/{sid}/runs/{rid}/events?after_seq=<int>`),
        enforcing monotonic `seq` deduplication and terminal-state fencing, and falls
        back cleanly to authoritative run+history readback when `/events` is absent.
        """
        sid = urllib.parse.quote(str(session_id), safe='')
        rid = urllib.parse.quote(str(run_id), safe='')
        url = f'{self.host_url}/api/features/target_role/sessions/{sid}/runs/{rid}/events?after_seq={int(after_seq)}'
        req = urllib.request.Request(
            url,
            headers=self._headers(accept='text/event-stream', has_body=False),
            method='GET',
        )
        last_seq = int(after_seq)
        last_message_id: str | None = None
        status = 'running'
        text_parts: list[str] = []
        observed_events: list[dict] = []
        mode = 'sse'
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                for event_name, payload in _parse_sse_lines(resp):
                    if not isinstance(payload, dict):
                        continue
                    frame_rid = payload.get('run_id')
                    if frame_rid is not None and str(frame_rid) != str(run_id):
                        continue
                    if payload.get('native_message_id') or payload.get('message_id'):
                        last_message_id = str(payload.get('native_message_id') or payload.get('message_id'))
                    seq = payload.get('seq')
                    if isinstance(seq, int):
                        if seq <= last_seq:
                            continue
                        last_seq = seq
                    # Once settled in a terminal state, ignore late delta/start frames.
                    if status in _TERMINAL_RUN_STATUSES and event_name in (
                        'run.started', 'message.started', 'assistant.delta', 'assistant.completed', 'text.delta',
                    ):
                        continue
                    observed_events.append({'name': event_name, 'payload': payload})
                    if event_name == 'assistant.delta':
                        text_parts.append(str(payload.get('delta') or ''))
                    elif event_name == 'text.delta':
                        inner = payload.get('payload') if isinstance(payload.get('payload'), dict) else payload
                        text_parts.append(str(inner.get('delta') or ''))
                    elif event_name == 'assistant.completed' and isinstance(payload.get('content'), str):
                        text_parts = [payload['content']]
                    elif event_name == 'run.completed':
                        if payload.get('cancelled') or payload.get('interrupted'):
                            status = 'cancelled'
                        elif payload.get('failed') or payload.get('error'):
                            status = 'failed'
                        else:
                            status = 'completed'
                    elif event_name == 'run.cancelled':
                        status = 'cancelled'
                    elif event_name == 'run.failed':
                        status = 'failed'
                    elif event_name == 'turn.completed':
                        inner = payload.get('payload') if isinstance(payload.get('payload'), dict) else payload
                        st = str(inner.get('status') or 'completed')
                        status = st if st in _TERMINAL_RUN_STATUSES else 'completed'
                    elif event_name == 'turn.failed':
                        status = 'failed'
                    self._emit_normalized_event(
                        event_emitter,
                        event_name,
                        payload,
                        session_id=session_id,
                        run_id=run_id,
                        seq=seq if isinstance(seq, int) else None,
                    )
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 405, 501, 503):
                mode = 'snapshot_fallback'
            else:
                raise RuntimeError(f'subscribe_run_http_{exc.code}') from exc

        run_snapshot = None
        history = None
        try:
            run_snapshot = self.get_run(session_id, run_id)
            if isinstance(run_snapshot, dict) and run_snapshot.get('status'):
                status = str(run_snapshot['status'])
            if not text_parts and isinstance(run_snapshot, dict) and isinstance(run_snapshot.get('output'), str):
                text_parts = [run_snapshot['output']]
        except Exception:
            if status not in _TERMINAL_RUN_STATUSES:
                status = 'unknown'
        try:
            history = self.get_history(session_id)
        except Exception:
            history = None

        raw_text = ''.join(text_parts)
        plain_text = self._resolve_host_plain_text(
            str((history or {}).get('session_id') or session_id),
            raw_text,
            message_id=last_message_id,
            status=status,
        )
        return {
            'session_id': str((history or {}).get('session_id') or session_id),
            'run_id': str(run_id),
            'status': status,
            'last_seq': last_seq,
            'text': raw_text,
            'plain_text': plain_text,
            'projection_version': PLAIN_PROJECTION_VERSION,
            'events': observed_events,
            'run': run_snapshot,
            'history': history,
            'mode': mode,
        }

    def submit_turn(
        self,
        session_id: str,
        text: str,
        *,
        seat_id: str | None = None,
        expected_version: int | None = None,
        attachments: list[dict] | None = None,
        quote: str | None = None,
        event_emitter=None,
    ) -> dict:
        """Submit a turn via the exact target_role SSE endpoint and recover via readback without reposting."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError('empty_message')
        sid = urllib.parse.quote(str(session_id), safe='')
        body: dict = {'message': text}
        if seat_id:
            body['seat_id'] = seat_id
            if expected_version is not None:
                body['expected_version'] = expected_version
        if attachments:
            body['attachments'] = list(attachments)
        if quote:
            body['quote'] = quote

        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(
            f'{self.host_url}/api/features/target_role/sessions/{sid}/chat/stream',
            data=data,
            headers=self._headers(accept='text/event-stream', has_body=True),
            method='POST',
        )
        run_id: str | None = None
        last_message_id: str | None = None
        last_seq = -1
        status = 'submitting'
        text_parts: list[str] = []
        observed_events: list[dict] = []
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                for event_name, payload in _parse_sse_lines(resp):
                    if not isinstance(payload, dict):
                        continue
                    if payload.get('run_id'):
                        run_id = str(payload['run_id'])
                    if payload.get('native_message_id') or payload.get('message_id'):
                        last_message_id = str(payload.get('native_message_id') or payload.get('message_id'))
                    seq = payload.get('seq')
                    if isinstance(seq, int):
                        if seq <= last_seq:
                            continue
                        last_seq = seq
                    if status in _TERMINAL_RUN_STATUSES and event_name in (
                        'run.started', 'message.started', 'assistant.delta', 'assistant.completed',
                    ):
                        continue
                    observed_events.append({'name': event_name, 'payload': payload})
                    if event_name == 'run.started':
                        status = 'running'
                    elif event_name == 'assistant.delta':
                        text_parts.append(str(payload.get('delta') or ''))
                    elif event_name == 'assistant.completed' and isinstance(payload.get('content'), str):
                        text_parts = [payload['content']]
                    elif event_name == 'run.completed':
                        status = 'cancelled' if (payload.get('cancelled') or payload.get('interrupted')) else (
                            'failed' if (payload.get('failed') or payload.get('error')) else 'completed'
                        )
                    elif event_name == 'run.cancelled':
                        status = 'cancelled'
                    elif event_name == 'run.failed':
                        status = 'failed'
                    if run_id:
                        self._emit_normalized_event(
                            event_emitter,
                            event_name,
                            payload,
                            session_id=session_id,
                            run_id=run_id,
                            seq=seq if isinstance(seq, int) else None,
                        )
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500:
                raise RuntimeError(f'submit_turn_rejected:{exc.code}') from exc
            status = 'unknown'
        except (OSError, urllib.error.URLError, TimeoutError):
            status = 'unknown'

        # Reconcile authoritative state via readback; NEVER re-POST on uncertain disconnect.
        run_snapshot = None
        if run_id:
            try:
                run_snapshot = self.get_run(session_id, run_id)
                if isinstance(run_snapshot, dict) and run_snapshot.get('status'):
                    status = str(run_snapshot['status'])
                if not text_parts and isinstance(run_snapshot, dict) and isinstance(run_snapshot.get('output'), str):
                    text_parts = [run_snapshot['output']]
            except Exception:
                if status not in _TERMINAL_RUN_STATUSES:
                    status = 'unknown'
        history = None
        try:
            history = self.get_history(session_id)
        except Exception:
            history = None

        raw_text = ''.join(text_parts)
        plain_text = self._resolve_host_plain_text(
            str((history or {}).get('session_id') or session_id),
            raw_text,
            message_id=last_message_id,
            status=status,
        )
        return {
            'session_id': str((history or {}).get('session_id') or session_id),
            'run_id': run_id,
            'status': status,
            'last_seq': last_seq,
            'text': raw_text,
            'plain_text': plain_text,
            'projection_version': PLAIN_PROJECTION_VERSION,
            'events': observed_events,
            'run': run_snapshot,
            'history': history,
        }


def _probe_local_gui_readiness(env: dict | None = None) -> dict:
    env_map = env if env is not None else os.environ
    cmd = env_map.get('HERMES_CUA_DRIVER_CMD') or shutil.which('cua-driver')
    if cmd and Path(cmd).exists():
        return {'available': True, 'engine': 'cua-driver', 'path': str(cmd)}
    return {'available': False, 'engine': 'cua-driver', 'reason': 'cua_driver_not_installed'}


def _probe_local_browser_readiness() -> dict:
    candidates = [
        Path('/Applications/ego lite.app'),
        Path.home() / 'Applications' / 'ego lite.app',
    ]
    for path in candidates:
        if path.exists():
            return {'available': True, 'engine': 'ego_lite', 'path': str(path)}
    return {'available': False, 'engine': 'ego_lite', 'reason': 'egolite_app_not_found'}


class EnvironmentTaskDispatcher:
    """Dispatches native GUI (Cua) and Browser (EgoLite) tasks with explicit Seam-4 environment_id."""

    def __init__(
        self,
        *,
        node_registry: NodeSeamRegistry | None = None,
        executor_registry: dict | None = None,
        env: dict | None = None,
    ):
        self.node_registry = node_registry
        self.executor_registry = dict(executor_registry or {})
        self.env = env

    def dispatch(
        self,
        *,
        task_kind: str,
        action: str,
        environment_id: str,
        session_id: str,
        run_id: str | None = None,
        args: dict | None = None,
        owner_client: str = 'cli:chat_cli',
        node_id: str | None = None,
        request_key: str | None = None,
        ttl_seconds: float = 60.0,
        event_emitter=None,
    ) -> dict:
        if task_kind not in ('gui', 'browser'):
            raise ValueError(f'unsupported_cli_task_kind:{task_kind}')
        if not isinstance(action, str) or not action.strip():
            raise ValueError('task_action_required')
        env_id, env_kind = validate_environment_id(environment_id)
        _validate_session_id(session_id)
        rid = str(run_id or f'run-{uuid.uuid4().hex[:12]}')
        msg_id = f'msg-{uuid.uuid4().hex[:12]}'
        call_id = f'call-{uuid.uuid4().hex[:8]}'
        t_start = time.time()

        def emit_status(status: str, extra: dict | None = None):
            if event_emitter is None:
                return
            payload = {
                'tool': f'native_{task_kind}:{action.strip()}',
                'call_id': call_id,
                'status': status,
                'environment_id': env_id,
                'environment_kind': env_kind,
                'started_at': t_start,
                **(extra or {}),
            }
            event_emitter(
                make_ui_event(
                    'tool.status',
                    session_id=session_id,
                    message_id=msg_id,
                    run_id=rid,
                    state_revision='0',
                    payload=payload,
                )
            )

        emit_status('running', {'node_id': node_id or 'node:local'})
        if self.node_registry is not None:
            lease = None
            try:
                lease = self.node_registry.acquire_lease(
                    environment_id=env_id,
                    node_id=node_id,
                    session_id=session_id,
                    run_id=rid,
                    owner_client=owner_client,
                    request_key=request_key or f'cli-task-{uuid.uuid4().hex[:12]}',
                    capabilities=(task_kind,),
                    ttl_seconds=ttl_seconds,
                )
                receipt = self.node_registry.dispatch_task(
                    lease_id=lease['lease_id'],
                    fence_token=lease['fence_token'],
                    task_kind=task_kind,
                    action=action.strip(),
                    args=dict(args or {}),
                    executor_registry=self.executor_registry,
                )
                emit_status('ok', {
                    'node_id': receipt['node_id'],
                    'lease_id': lease['lease_id'],
                    'finished_at': time.time(),
                })
                return receipt
            except NodeSeamError as exc:
                emit_status('failed', {'error': exc.code, 'finished_at': time.time()})
                raise
            finally:
                if lease is not None:
                    try:
                        self.node_registry.release_lease(
                            lease['lease_id'],
                            fence_token=lease['fence_token'],
                            reason='cli_dispatch_finished',
                        )
                    except NodeSeamError:
                        pass

        # Without a NodeSeamRegistry, still enforce zero silent VM/sandbox -> host fallback.
        executor = self.executor_registry.get(env_id)
        if executor is not None:
            result = executor({
                'node_id': node_id or 'node:local',
                'environment_id': env_id,
                'environment_kind': env_kind,
                'session_id': session_id,
                'run_id': rid,
                'task_kind': task_kind,
                'action': action.strip(),
                'args': dict(args or {}),
            })
            emit_status('ok', {'node_id': node_id or 'node:local', 'finished_at': time.time()})
            return {
                'status': str(result.get('status') or 'ok') if isinstance(result, dict) else 'ok',
                'node_id': node_id or 'node:local',
                'environment_id': env_id,
                'environment_kind': env_kind,
                'session_id': session_id,
                'run_id': rid,
                'task_kind': task_kind,
                'action': action.strip(),
                'result': result,
            }

        if env_kind in ('vm', 'sandbox'):
            emit_status('failed', {'error': 'vm_host_fallback_forbidden', 'finished_at': time.time()})
            raise NodeSeamError(
                'vm_host_fallback_forbidden',
                f'No executor bound for {env_id}; silent fallback to local host is forbidden',
                status=503,
            )

        probe = _probe_local_gui_readiness(self.env) if task_kind == 'gui' else _probe_local_browser_readiness()
        reason = 'local_executor_not_attached' if probe['available'] else probe['reason']
        emit_status('failed', {'error': reason, 'finished_at': time.time()})
        return {
            'status': 'unavailable',
            'reason': reason,
            'probe': probe,
            'node_id': node_id or 'node:local',
            'environment_id': env_id,
            'environment_kind': env_kind,
            'session_id': session_id,
            'run_id': rid,
            'task_kind': task_kind,
            'action': action.strip(),
        }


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
        environment_id: str | None = None,
        node_registry: NodeSeamRegistry | None = None,
        task_dispatcher: EnvironmentTaskDispatcher | None = None,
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
        self.node_registry = node_registry
        self.task_dispatcher = task_dispatcher or EnvironmentTaskDispatcher(
            node_registry=node_registry,
            env=env,
        )
        env_map = env if env is not None else os.environ
        raw_flag = str(env_map.get('MIMI_PRIVACY_GATEWAY', '')).strip().lower()
        effective_mode = 'required' if (privacy_mode == 'required' or raw_flag in ('1', 'true', 'yes', 'required')) else privacy_mode
        if effective_mode not in ('auto', 'required', 'passthrough'):
            raise ValueError(f'unsupported_privacy_mode:{effective_mode}')
        self.privacy_mode = effective_mode
        self.privacy_hook = (
            privacy_hook
            if privacy_hook is not None
            else _default_privacy_hook(privacy_mode=effective_mode, authority_check=authority_check, env=env)
        )
        if self.privacy_mode == 'required':
            if _is_passthrough_hook(self.privacy_hook) or not hasattr(self.privacy_hook, 'gateway_coverage'):
                raise ValueError('passthrough_forbidden_in_required_privacy_mode')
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
        self.tools = list(tools) if tools is not None else _default_core_tool_defs(self.state_root)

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
        if environment_id is not None:
            validate_environment_id(environment_id)
            self.session['environment_id'] = environment_id
        elif 'environment_id' not in self.session:
            self.session['environment_id'] = 'env:host:local'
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

    def set_environment(self, environment_id: str) -> str:
        env_id, _ = validate_environment_id(environment_id)
        self.session['environment_id'] = env_id
        self.session['state_revision'] += 1
        self.save()
        return env_id

    def dispatch_environment_task(
        self,
        task_kind: str,
        action: str,
        args: dict | None = None,
        *,
        environment_id: str | None = None,
        node_id: str | None = None,
    ) -> dict:
        target_env = environment_id or self.session.get('environment_id')
        if not target_env:
            raise ValueError('explicit_environment_id_required')
        return self.task_dispatcher.dispatch(
            task_kind=task_kind,
            action=action,
            environment_id=target_env,
            node_id=node_id,
            session_id=self.session['session_id'],
            args=args,
            event_emitter=self.event_emitter,
        )

    def save(self):
        if self.store is not None:
            self.store.save(self.session)

    def _assert_privacy_ready(self, transport: str) -> None:
        refusal_cls = _privacy_refusal_cls()
        if self.privacy_mode == 'required':
            if _is_passthrough_hook(self.privacy_hook) or not hasattr(self.privacy_hook, 'gateway_coverage'):
                raise refusal_cls('passthrough_forbidden_in_required_privacy_mode')
        if (self.privacy_mode == 'required' or not _is_passthrough_hook(self.privacy_hook)) and transport not in SUPPORTED_PRIVACY_TRANSPORTS:
            raise refusal_cls(f'unsupported_transport_for_privacy_mode:{transport}')

    def _prepare_wire_payload(self, outbound_payload: dict, *, scope: dict, transport: str) -> tuple[dict, bytes | None, Any]:
        self._assert_privacy_ready(transport)
        if hasattr(self.privacy_hook, 'prepare_request') and not _is_passthrough_hook(self.privacy_hook):
            return self.privacy_hook.prepare_request(outbound_payload, scope=scope, transport=transport)
        redacted_payload, ctx = self.privacy_hook.redact_request(outbound_payload, scope=scope)
        return redacted_payload, None, ctx

    def _call_model_with_retry(
        self,
        outbound_payload: dict,
        *,
        scope: dict,
        transport: str,
        max_retries: int = 0,
    ) -> tuple[dict, Any, dict, str, str, str]:
        last_exc: Exception | None = None
        for _attempt in range(max(1, int(max_retries) + 1)):
            attempt_id = f'att-{uuid.uuid4().hex[:12]}'
            request_id = f'req-{uuid.uuid4().hex[:12]}'
            idempotency_key = f"{self.session['session_id']}:{scope.get('lineage', 'turn')}:{_attempt}"
            redacted_payload, _wire_bytes, ctx = self._prepare_wire_payload(
                outbound_payload,
                scope=scope,
                transport=transport,
            )
            try:
                raw_response = self.model_caller(redacted_payload, self.provider_cfg)
                return raw_response, ctx, redacted_payload, attempt_id, request_id, idempotency_key
            except Exception as exc:
                self._emit_usage(
                    attempt_id=attempt_id,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    observed_model=None,
                    raw_usage=None,
                    status='failed',
                )
                last_exc = exc
        assert last_exc is not None
        raise last_exc

    def run_auxiliary_call(
        self,
        kind: str,
        payload: dict,
        *,
        transport: str = 'auxiliary_json',
        max_retries: int = 0,
    ) -> dict:
        """Execute an auxiliary model request (title/compaction/MoA/summarization) through SEAM-01."""
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError('auxiliary_kind_required')
        if not isinstance(payload, dict):
            raise ValueError('auxiliary_payload_must_be_object')
        run_id = f'aux-{kind.strip()}-{uuid.uuid4().hex[:8]}'
        self.session['state_revision'] += 1
        scope = {
            'principal': 'owner',
            'profile': 'default',
            'account': self.session['session_id'],
            'lineage': run_id,
            'auth_generation': str(self.session['state_revision']),
        }
        outbound_payload = dict(payload)
        outbound_payload.setdefault('model', self.provider_cfg['model'])
        outbound_payload.setdefault('subsystem', f'auxiliary:{kind.strip()}')
        raw_response, ctx, _redacted, attempt_id, request_id, idempotency_key = self._call_model_with_retry(
            outbound_payload,
            scope=scope,
            transport=transport,
            max_retries=max_retries,
        )
        raw_text, _tool_calls, observed_model, raw_usage = _extract_choice(raw_response)
        self._emit_usage(
            attempt_id=attempt_id,
            request_id=request_id,
            idempotency_key=idempotency_key,
            observed_model=observed_model,
            raw_usage=raw_usage,
            status='ok',
        )
        restored_text = self.privacy_hook.restore_response(raw_text, ctx) if raw_text else ''
        if not isinstance(restored_text, str):
            restored_text = str(restored_text.get('content', '') if isinstance(restored_text, dict) else restored_text)
        return {
            'status': 'ok',
            'kind': kind.strip(),
            'text': restored_text,
            'raw_redacted_text': raw_text,
            'session_id': self.session['session_id'],
            'state_revision': self.session['state_revision'],
        }

    def run_codex_turn(self, user_text: str, *, max_tool_rounds: int = 8, max_retries: int = 0) -> dict:
        """Execute a Codex Responses-transport turn enforced by the same SEAM-01 privacy boundary."""
        return self.run_turn(
            user_text,
            max_tool_rounds=max_tool_rounds,
            transport='codex_responses',
            max_retries=max_retries,
        )

    def run_turn(
        self,
        user_text: str,
        *,
        max_tool_rounds: int = 8,
        attachments: list[dict] | None = None,
        memory_context: list[dict] | None = None,
        transport: str = 'openai_chat_completions',
        max_retries: int = 0,
    ) -> dict:
        """Execute one natural-language user turn with SEAM-01 hooks and tool loop."""
        self._assert_privacy_ready(transport)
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
        observed_sources: list[dict] = []
        try:
            for _round in range(max_tool_rounds):
                outbound_payload = {
                    'model': self.provider_cfg['model'],
                    'messages': list(self.session['messages']),
                }
                if self.tools:
                    outbound_payload['tools'] = list(self.tools)
                if attachments:
                    outbound_payload['attachments'] = list(attachments)
                if memory_context:
                    outbound_payload['memory'] = list(memory_context)

                raw_response, ctx, _redacted_payload, attempt_id, request_id, idempotency_key = self._call_model_with_retry(
                    outbound_payload,
                    scope=scope,
                    transport=transport,
                    max_retries=max_retries,
                )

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
                        t_start = time.time()
                        self._emit_ui('tool.status', message_id=assistant_msg_id, run_id=run_id,
                                      payload={'tool': tool_name, 'call_id': call_id, 'status': 'running',
                                               'started_at': t_start})
                        restored_args = self.privacy_hook.restore_authorized_tool_args(
                            tool_name, raw_args, ctx, self.authority_check,
                        )
                        try:
                            tool_result = self.tool_executor(tool_name, restored_args)
                        except Exception as exc:
                            self._emit_ui('tool.status', message_id=assistant_msg_id, run_id=run_id,
                                          payload={'tool': tool_name, 'call_id': call_id, 'status': 'failed',
                                                   'started_at': t_start, 'finished_at': time.time(),
                                                   'error': type(exc).__name__})
                            raise
                        done_payload = {
                            'tool': tool_name,
                            'call_id': call_id,
                            'status': 'ok',
                            'started_at': t_start,
                            'finished_at': time.time(),
                        }
                        if isinstance(tool_result, dict):
                            sources = _compact_safe_sources(tool_result)
                            if sources:
                                done_payload['sources'] = sources
                                observed_sources.extend(sources)
                        self._emit_ui('tool.status', message_id=assistant_msg_id, run_id=run_id,
                                      payload=done_payload)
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
                plain_text = project_cli_plain_text(
                    restored_text,
                    sources=observed_sources if observed_sources else None,
                )
                return {
                    'status': 'ok',
                    'text': restored_text,
                    'plain_text': plain_text,
                    'projection_version': PLAIN_PROJECTION_VERSION,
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
  /env [environment_id]         Show or set explicit environment_id (env:<kind>:<id>)
  /gui <action> [json]          Dispatch native GUI task bound to current environment_id
  /browser <action> [json]      Dispatch native Browser task bound to current environment_id
  /session                      Show current session, provider, model, billing_mode, environment_id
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
    environment_id: str | None = None,
    host_url: str | None = None,
    attach_run: str | None = None,
    after_seq: int = -1,
    dispatch_task: str | None = None,
    task_action: str | None = None,
    task_args: dict | None = None,
    host_client: HostSessionClient | None = None,
    task_dispatcher: EnvironmentTaskDispatcher | None = None,
    prompt: str | None = None,
    input_stream=None,
    output_stream=None,
    runtime_factory=StandaloneChatRuntime,
    **runtime_kwargs,
) -> int:
    in_stream = input_stream if input_stream is not None else sys.stdin
    out = output_stream if output_stream is not None else sys.stdout

    # Cross-client host attach / subscribe / turn mode (reuses Mac/Web auth & sessions).
    if host_url is not None or host_client is not None:
        try:
            client = host_client or HostSessionClient(host_url=host_url or 'http://127.0.0.1:18260', state_root=state_root)
            client.authenticate()
            sid = session_id
            if not sid:
                sessions = client.list_sessions()
                if not sessions:
                    created = client.create_session()
                    sid = (created.get('session') or {}).get('id') or created.get('id')
                else:
                    sid = sessions[0]['id']
            if not sid:
                raise RuntimeError('no_host_session_available')
            if attach_run is not None:
                res = client.subscribe_run(
                    sid,
                    attach_run,
                    after_seq=after_seq,
                    event_emitter=runtime_kwargs.get('event_emitter'),
                )
                out.write(json.dumps({
                    'session_id': res['session_id'],
                    'run_id': res['run_id'],
                    'status': res['status'],
                    'last_seq': res['last_seq'],
                    'mode': res['mode'],
                    'text': res.get('plain_text', res['text']),
                    'projection_version': res.get('projection_version', PLAIN_PROJECTION_VERSION),
                }, ensure_ascii=False) + '\n')
                return 0 if res['status'] != 'failed' else 1
            if prompt is not None:
                res = client.submit_turn(
                    sid,
                    prompt,
                    event_emitter=runtime_kwargs.get('event_emitter'),
                )
                display = res.get('plain_text') if res.get('plain_text') is not None else res['text']
                out.write((display or json.dumps({'run_id': res['run_id'], 'status': res['status']})) + '\n')
                return 0 if res['status'] in ('completed', 'ok') else 1
            out.write(json.dumps({
                'host_url': client.host_url,
                'session_id': sid,
                'authenticated': True,
            }, ensure_ascii=False) + '\n')
            return 0
        except (MissingCredentialError, PermissionError, ValueError, FileNotFoundError, OSError) as exc:
            out.write(f'[error] {exc}\n')
            return 2
        except Exception as exc:
            out.write(f'[error] {exc}\n')
            return 1

    # Direct CLI native GUI / Browser task dispatch with explicit environment_id.
    if dispatch_task is not None:
        try:
            if not environment_id:
                raise ValueError('explicit_environment_id_required')
            if not task_action:
                raise ValueError('task_action_required')
            dispatcher = task_dispatcher or EnvironmentTaskDispatcher(
                node_registry=runtime_kwargs.get('node_registry'),
                executor_registry=runtime_kwargs.get('executor_registry'),
                env=runtime_kwargs.get('env'),
            )
            sid = _validate_session_id(session_id) if session_id else f'sess-{uuid.uuid4().hex[:12]}'
            receipt = dispatcher.dispatch(
                task_kind=dispatch_task,
                action=task_action,
                environment_id=environment_id,
                session_id=sid,
                args=task_args or {},
                event_emitter=runtime_kwargs.get('event_emitter'),
            )
            out.write(json.dumps(receipt, ensure_ascii=False) + '\n')
            return 0 if receipt.get('status') in ('ok', 'completed') else 1
        except NodeSeamError as exc:
            out.write(f'[error] {exc.code}: {exc}\n')
            return 2
        except (ValueError, PermissionError) as exc:
            out.write(f'[error] {exc}\n')
            return 2
        except Exception as exc:
            out.write(f'[error] {exc}\n')
            return 1

    try:
        rt_init_kwargs = dict(runtime_kwargs)
        if environment_id is not None:
            rt_init_kwargs['environment_id'] = environment_id
        if task_dispatcher is not None:
            rt_init_kwargs['task_dispatcher'] = task_dispatcher
        runtime = runtime_factory(
            state_root=state_root,
            config_path=config_path,
            provider=provider,
            model=model,
            credential_file=credential_file,
            session_id=session_id,
            resume=resume,
            workspace=workspace,
            **rt_init_kwargs,
        )
    except (MissingCredentialError, ValueError, FileNotFoundError, OSError) as exc:
        out.write(f'[error] {exc}\n')
        return 2

    if prompt is not None:
        try:
            result = runtime.run_turn(prompt)
            display = result.get('plain_text') if result.get('plain_text') is not None else result['text']
            out.write(display + '\n')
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
                'environment_id': runtime.session.get('environment_id'),
                'messages': len(runtime.session['messages']),
            }, ensure_ascii=False) + '\n')
            continue
        if text.startswith('/env'):
            parts = text.split(maxsplit=1)
            if len(parts) == 1:
                out.write(f"environment_id={runtime.session.get('environment_id')}\n")
                continue
            try:
                env_id = runtime.set_environment(parts[1].strip())
                out.write(f'Switched environment to {env_id}\n')
            except (NodeSeamError, ValueError) as exc:
                out.write(f'[error] {exc}\n')
            continue
        if text.startswith('/gui ') or text.startswith('/browser '):
            cmd, _, rest = text.partition(' ')
            task_kind = cmd[1:]
            action_name, _, raw_json = rest.strip().partition(' ')
            try:
                parsed_args = json.loads(raw_json) if raw_json.strip() else {}
                if not isinstance(parsed_args, dict):
                    raise ValueError('task_args_must_be_json_object')
                receipt = runtime.dispatch_environment_task(task_kind, action_name, parsed_args)
                out.write(json.dumps(receipt, ensure_ascii=False) + '\n')
            except NodeSeamError as exc:
                out.write(f'[error] {exc.code}: {exc}\n')
            except (ValueError, json.JSONDecodeError) as exc:
                out.write(f'[error] {exc}\n')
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
            display = result.get('plain_text') if result.get('plain_text') is not None else result['text']
            out.write(display + '\n')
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
    parser.add_argument('--environment-id', help='Explicit Seam-4 environment_id (env:<host|vm|sandbox>:<id>).')
    parser.add_argument('--host-url', help='Attach to a running Mimi loopback host (e.g. http://127.0.0.1:18260) reusing Mac/Web auth.')
    parser.add_argument('--attach-run', help='Subscribe to an existing run_id on --host-url without re-submitting.')
    parser.add_argument('--after-seq', type=int, default=-1, help='Last observed SSE sequence cursor for --attach-run.')
    parser.add_argument('--dispatch-task', choices=('gui', 'browser'), help='Dispatch a native GUI (Cua) or Browser (EgoLite) task.')
    parser.add_argument('--task-action', help='Action name for --dispatch-task (e.g. screenshot, click, navigate).')
    parser.add_argument('--task-args', help='JSON object arguments for --dispatch-task.')
    parser.add_argument('--privacy-gateway', action='store_true',
                        help='Require the W05 Presidio+piighost privacy gateway (fail closed if unavailable).')
    parser.add_argument('--invite-code', help='Optional hosted inference invite code for metered mode.')
    parser.add_argument('-p', '--prompt', help='Run a single natural-language turn and exit.')
    args = parser.parse_args(argv)
    parsed_task_args = None
    if args.task_args is not None:
        try:
            parsed_task_args = json.loads(args.task_args)
            if not isinstance(parsed_task_args, dict):
                raise ValueError('task_args_must_be_json_object')
        except (ValueError, json.JSONDecodeError) as exc:
            sys.stdout.write(f'[error] {exc}\n')
            return 2
    return run_cli(
        state_root=args.state_root,
        config_path=args.config,
        provider=args.provider,
        model=args.model,
        credential_file=args.credential_file,
        session_id=args.session_id,
        resume=args.resume,
        workspace=args.workspace,
        environment_id=args.environment_id,
        host_url=args.host_url,
        attach_run=args.attach_run,
        after_seq=args.after_seq,
        dispatch_task=args.dispatch_task,
        task_action=args.task_action,
        task_args=parsed_task_args,
        prompt=args.prompt,
        privacy_mode='required' if args.privacy_gateway else 'auto',
        invite_code=args.invite_code,
    )


if __name__ == '__main__':
    raise SystemExit(main())
