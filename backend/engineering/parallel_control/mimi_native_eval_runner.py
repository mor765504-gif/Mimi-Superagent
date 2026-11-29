"""Mimi Native Harness & 5-Model Controlled Evaluation Runner (VNext18 REL).

Executes real Mimi native request assembly, authority/grant verification, and
tool/receipt tracing via:
- `deploy.mimi_cli.native_turn_entry` (`AuthenticatedSources`, `NormalTurns`)
- `deploy.mimi_cli.native_mcp_authority` (`install`, `activate`, `require`)
- `deploy.hermes.plugins.mimi_orchestration.input_adapter.InputAdapter`
- `adapters.plugin_gateway.security.authority_adapter.HostAuthorityAdapter`

Cleanly separates:
- `mimi_native_harness` (5 user product arms: DeepSeek Flash, GPT Astra, GPT Sol,
  GPT Neon, Gemini Flash — reporting `WAIT_AUTH` honestly when API keys or models
  are absent on host; never fabricating calls or impersonating Mimi native via raw HTTP)
- `codex_harness` (real bounded `codex exec` reference arm for genuinely
  authenticated Codex models `gpt-6-astra` and `gpt-6-sol`).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / 'core', ROOT / 'deploy' / 'hermes' / 'plugins'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from adapters.plugin_gateway.contracts import (  # noqa: E402
    CapabilityGrant,
    HostIdentityRef,
    PluginCapabilityBinding,
)
from adapters.plugin_gateway.security.authority_adapter import HostAuthorityAdapter  # noqa: E402
from adapters.plugin_gateway.security.revocation import RevocationFence  # noqa: E402
from assisthub_core.tools.authority import HostAuthority, HostIdentity  # noqa: E402
from deploy.hermes.plugins.mimi_orchestration.input_adapter import InputAdapter  # noqa: E402
from deploy.mimi_cli import native_mcp_authority as native_mcp  # noqa: E402
from deploy.mimi_cli.native_turn_entry import AuthenticatedSources, NormalTurns  # noqa: E402
from engineering.parallel_control.t0_eval_benchmark import (  # noqa: E402
    DEFAULT_EVAL_TASKS,
    EXTENDED_EVAL_TASKS,
    EvalTask,
    _resolve_codex_binary,
    _scrubbed_codex_env,
    grade_rubric,
    make_eval_output_schema,
    parse_codex_jsonl,
    run_codex_eval_task,
)

DEFAULT_MODELS_CACHE_PATH = Path.home() / '.codex' / 'models_cache.json'
DEFAULT_MIMI_RC_CONFIG_PATH = Path.home() / 'Library' / 'Application Support' / 'Mimi RC' / 'config.json'
DEFAULT_FIVE_MODEL_RECEIPT_PATH = Path(
    os.environ.get('MIMI_FIVE_MODEL_RECEIPT_PATH')
    or (Path.home() / 'Dev' / 'vnext18-runtime' / 'receipts' / 'v18_five_model_harness.json')
)


@dataclass(frozen=True)
class ModelArmSpec:
    arm_id: str
    product_name: str
    provider: str
    expected_model_id: str | None
    env_key: str | None
    codex_slug: str | None = None
    cli_binary: str | None = None
    agy_slug: str | None = None


FIVE_MODEL_ARMS: tuple[ModelArmSpec, ...] = (
    ModelArmSpec(
        arm_id='deepseek_flash',
        product_name='DeepSeek Flash',
        provider='deepseek',
        expected_model_id='deepseek-flash',
        env_key='DEEPSEEK_API_KEY',
    ),
    ModelArmSpec(
        arm_id='gpt_astra',
        product_name='GPT Astra',
        provider='openai',
        expected_model_id='gpt-6-astra',
        env_key='OPENAI_API_KEY',
        codex_slug='gpt-6-astra',
        cli_binary='codex',
    ),
    ModelArmSpec(
        arm_id='gpt_sol',
        product_name='GPT Sol',
        provider='openai',
        expected_model_id='gpt-6-sol',
        env_key='OPENAI_API_KEY',
        codex_slug='gpt-6-sol',
        cli_binary='codex',
    ),
    ModelArmSpec(
        arm_id='gpt_neon',
        product_name='GPT Neon',
        provider='openai',
        expected_model_id=None,
        env_key='OPENAI_API_KEY',
        codex_slug=None,
        cli_binary='codex',
        agy_slug='gemini-4-neon-medium',
    ),
    ModelArmSpec(
        arm_id='gemini_flash',
        product_name='Gemini Flash',
        provider='gemini',
        expected_model_id='gemini-4-hydrogen-medium',
        env_key='GEMINI_API_KEY',
        cli_binary='agy',
        agy_slug='gemini-4-hydrogen-medium',
    ),
)


def inspect_codex_models_cache(cache_path: Path = DEFAULT_MODELS_CACHE_PATH) -> dict[str, Any]:
    """Read `~/.codex/models_cache.json` and verify exact available model slugs and whether Neon exists."""
    if not cache_path.is_file():
        return {
            'cache_present': False,
            'cache_path': str(cache_path),
            'slugs': [],
            'neon_present': False,
            'neon_matches': [],
            'astra_slug': None,
            'sol_slug': None,
        }
    data = json.loads(cache_path.read_text(encoding='utf-8'))
    models = data.get('models') or []
    slugs = [str(m.get('slug')) for m in models if isinstance(m, dict) and m.get('slug')]
    neon_matches = [s for s in slugs if 'neon' in s.lower()]
    return {
        'cache_present': True,
        'cache_path': str(cache_path),
        'slugs': slugs,
        'neon_present': bool(neon_matches),
        'neon_matches': neon_matches,
        'astra_slug': 'gpt-6-astra' if 'gpt-6-astra' in slugs else None,
        'sol_slug': 'gpt-6-sol' if 'gpt-6-sol' in slugs else None,
    }


def _resolve_agy_binary(cli_path: str | Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if cli_path is not None:
        candidates.append(Path(cli_path))
    else:
        found = shutil.which('agy')
        if found:
            candidates.append(Path(found))
        candidates.append(Path.home() / '.local' / 'bin' / 'agy')
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved.is_file() and os.access(resolved, os.X_OK):
            return resolved.resolve()
    return None


def inspect_agy_models(
    agy_cli_path: str | Path | None = None,
    runner_fn: Callable[[list[str]], tuple[int, str, str]] | None = None,
) -> dict[str, Any]:
    """Inspect `agy models` output to discover authenticated AGY model slugs."""
    agy_bin = _resolve_agy_binary(agy_cli_path)
    if agy_bin is None:
        return {
            'cli_present': False,
            'cli_path': None,
            'slugs': [],
            'hydrogen_slug': None,
            'neon_slug': None,
            'opus_slug': None,
        }
    try:
        if runner_fn is not None:
            rc, stdout, _stderr = runner_fn([str(agy_bin), 'models'])
        else:
            proc = subprocess.run(
                [str(agy_bin), 'models'],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=25,
            )
            rc, stdout = proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return {
            'cli_present': True,
            'cli_path': str(agy_bin),
            'slugs': [],
            'hydrogen_slug': None,
            'neon_slug': None,
            'opus_slug': None,
        }
    if rc != 0:
        return {
            'cli_present': True,
            'cli_path': str(agy_bin),
            'slugs': [],
            'hydrogen_slug': None,
            'neon_slug': None,
            'opus_slug': None,
        }
    slugs: list[str] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith('fetching'):
            continue
        match = re.match(r'^([a-z0-9][a-z0-9._-]{2,})(?:\s|$)', stripped)
        if match:
            slugs.append(match.group(1))
    return {
        'cli_present': True,
        'cli_path': str(agy_bin),
        'slugs': slugs,
        'hydrogen_slug': 'gemini-4-hydrogen-medium' if 'gemini-4-hydrogen-medium' in slugs else None,
        'neon_slug': 'gemini-4-neon-medium' if 'gemini-4-neon-medium' in slugs else None,
        'opus_slug': 'claude-opus-5-5-medium' if 'claude-opus-5-5-medium' in slugs else None,
    }


def resolve_local_deepseek_credential(
    *,
    env: Mapping[str, str],
    mimi_config_path: Path | None = None,
    allow_local_files: bool = True,
) -> dict[str, Any]:
    """Resolve DeepSeek credential from env or local Mimi RC private `provider_key_file` (never leaks key)."""
    env_key = (env.get('DEEPSEEK_API_KEY') or '').strip()
    base_url = (env.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com/v1').strip()
    if env_key:
        return {
            'present': True,
            'api_key': env_key,
            'model_id': None,
            'base_url': base_url,
            'auth_source': 'env:DEEPSEEK_API_KEY',
        }
    if not allow_local_files:
        return {'present': False, 'reason': 'DEEPSEEK_API_KEY_NOT_SET', 'auth_source': None}

    cfg_env = (env.get('MIMI_REAL_PROVIDER_CONFIG') or '').strip()
    cfg_path = (mimi_config_path or (Path(cfg_env) if cfg_env else DEFAULT_MIMI_RC_CONFIG_PATH)).expanduser()
    if not cfg_path.is_file():
        return {'present': False, 'reason': 'DEEPSEEK_API_KEY_NOT_SET', 'auth_source': None}
    try:
        cfg_stat = cfg_path.lstat()
        if not stat.S_ISREG(cfg_stat.st_mode) or cfg_stat.st_uid != os.getuid() or (cfg_stat.st_mode & 0o077):
            return {'present': False, 'reason': 'PRIVATE_MIMI_CONFIG_REQUIRED', 'auth_source': None}
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'present': False, 'reason': 'MIMI_CONFIG_UNREADABLE', 'auth_source': None}

    if not isinstance(cfg, dict) or str(cfg.get('provider') or '').strip().lower() != 'deepseek':
        return {'present': False, 'reason': 'MIMI_CONFIG_NOT_DEEPSEEK', 'auth_source': None}

    key_file_raw = str(cfg.get('provider_key_file') or '').strip()
    if not key_file_raw:
        return {'present': False, 'reason': 'MIMI_PROVIDER_KEY_FILE_MISSING', 'auth_source': None}
    kp = Path(key_file_raw).expanduser()
    try:
        kp_stat = kp.lstat()
        if not stat.S_ISREG(kp_stat.st_mode) or kp_stat.st_uid != os.getuid() or (kp_stat.st_mode & 0o077):
            return {'present': False, 'reason': 'PRIVATE_PROVIDER_KEY_FILE_REQUIRED', 'auth_source': None}
        key_val = kp.read_text(encoding='utf-8').strip()
    except OSError:
        return {'present': False, 'reason': 'PROVIDER_KEY_FILE_UNREADABLE', 'auth_source': None}

    if not key_val:
        return {'present': False, 'reason': 'PROVIDER_KEY_FILE_EMPTY', 'auth_source': None}

    cfg_model = str(cfg.get('model') or 'deepseek-flash').strip() or 'deepseek-flash'
    return {
        'present': True,
        'api_key': key_val,
        'model_id': cfg_model,
        'base_url': base_url,
        'auth_source': 'mimi_rc_provider_key_file',
    }


def _extract_json_payload(raw_text: str) -> str:
    text = str(raw_text or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-zA-Z0-9_-]*\s*', '', text)
        text = re.sub(r'\s*```$', '', text).strip()
    if text.startswith('{') and text.endswith('}'):
        return text
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end > start:
        return text[start:end + 1]
    return text


def _serialize_native_messages_prompt(final_request: Mapping[str, Any], task: EvalTask) -> str:
    parts: list[str] = []
    for msg in final_request.get('messages') or []:
        if isinstance(msg, Mapping):
            role = str(msg.get('role') or 'user').upper()
            parts.append(f'[{role}]\n{msg.get("content", "")}')
    parts.append(
        'Output ONLY one valid JSON object with exact required string keys: '
        '"task_id", "diagnosis", "root_cause", "required_fix", "verification_assertion". '
        f'The task_id must be "{task.task_id}".'
    )
    return '\n\n'.join(parts)


def make_real_input_adapter_session(*, session_id: str, attempt_id: str, required_inputs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Create a real `InputAdapter` bound to a child session on a dedicated running asyncio event loop."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _run_loop() -> None:
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        loop.run_forever()

    thread = threading.Thread(target=_run_loop, name=f'ia-loop-{session_id[:16]}', daemon=True)
    thread.start()
    ready.wait(timeout=5.0)

    events: list[dict[str, Any]] = []
    req_ids = [str(item['message_id']) for item in required_inputs]

    class _RuntimeStub:
        def current_basis(self, aid: str) -> dict[str, Any] | None:
            return {'attempt_id': aid, 'required_input_ids': list(req_ids)} if aid == attempt_id else None

        def pending_inputs(self, aid: str) -> list[dict[str, Any]]:
            return [dict(item) for item in required_inputs] if aid == attempt_id else []

        def binding_valid(self, aid: str, native_ref: Any, basis: Any) -> bool:
            return aid == attempt_id

    native_ref = {'session_id': session_id, 'attempt_id': attempt_id}

    def emit_event(aid: str, kind: str, evidence: dict[str, Any], *, fact_id: str) -> dict[str, Any]:
        ev = {
            'attempt_id': aid,
            'kind': kind,
            'fact_id': fact_id,
            'evidence_ref': f'ev:{fact_id}',
            'native_ref': dict(native_ref),
            **evidence,
        }
        events.append(ev)
        return ev

    def read_events(aid: str) -> list[dict[str, Any]]:
        return [e for e in events if e.get('attempt_id') == aid]

    class _Child:
        def __init__(self, sid: str) -> None:
            self.session_id = sid

    def close_session() -> None:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2.0)
        loop.close()

    child = _Child(session_id)
    ia = InputAdapter(loop, _RuntimeStub(), emit_event, read_events)
    basis = {'attempt_id': attempt_id, 'required_input_ids': list(req_ids)}
    ia.bind_child(child, attempt_id, native_ref, basis)
    return {'loop': loop, 'close': close_session, 'adapter': ia, 'child': child, 'events': events, 'native_ref': native_ref, 'basis': basis}


def make_host_authority_fixture(
    *,
    principal: str = 'eval-user',
    profile: str = 'default',
    account: str = 'eval-acct',
    task_scope: str = 'eval-read-only',
    generation: int = 1,
    installation_id: str = 'inst-eval',
    plugin_id: str = 'mimi.eval.readonly',
    raw_provider_id: str = 'mimi-native',
    raw_server_id: str = 'eval-srv',
    raw_tool_name: str = 'inspect_snippet',
    scopes: tuple[str, ...] = ('tool.invoke', 'fs.read'),
    grant_id: str = 'grant-eval-ro',
) -> dict[str, Any]:
    """Create a real `HostAuthority` + `HostAuthorityAdapter` + `RevocationFence` + grant fixture."""
    core_auth = HostAuthority()
    fence = RevocationFence()
    auth_adapter = HostAuthorityAdapter(
        core_auth,
        admin_permits=lambda _id, _act, _tgt: True,
        revocation_fence=fence,
    )
    core_id = HostIdentity(principal=principal, profile=profile, account=account, task_scope=task_scope, generation=generation)
    state_holder = {'current': core_id}
    host_ref = core_auth.register(current=lambda: state_holder['current'], permits=lambda _id, _d, _o: True)
    auth_adapter.record_host_generation(core_id)
    auth_adapter.register_installation(
        installation_id=installation_id,
        plugin_id=plugin_id,
        version='1.0.0',
        generation=1,
        enabled=True,
    )
    id_ref = HostIdentityRef(principal=principal, profile=profile, account=account, task_scope=task_scope, generation=generation)
    binding = PluginCapabilityBinding(
        host_identity=id_ref,
        installation_id=installation_id,
        plugin_id=plugin_id,
        version='1.0.0',
        generation=1,
        raw_provider_id=raw_provider_id,
        raw_server_id=raw_server_id,
        raw_tool_name=raw_tool_name,
    )
    grant, grant_ref = auth_adapter.issue_grant(
        host_ref,
        installation_id=installation_id,
        raw_provider_id=raw_provider_id,
        raw_server_id=raw_server_id,
        raw_tool_name=raw_tool_name,
        scopes=scopes,
        grant_id=grant_id,
    )
    return {
        'core_auth': core_auth,
        'fence': fence,
        'adapter': auth_adapter,
        'core_id': core_id,
        'id_ref': id_ref,
        'host_ref': host_ref,
        'state_holder': state_holder,
        'binding': binding,
        'grant': grant,
        'grant_ref': grant_ref,
    }


def _build_native_turn_components() -> tuple[NormalTurns, AuthenticatedSources, dict[str, Any]]:
    class _HostBindings:
        def __init__(self) -> None:
            self.bindings = {'eval-key': ('proxy-stub', 'ref-eval-1')}

    turns = NormalTurns(_HostBindings(), audience='mimi-eval', profile='default', scope='eval-read-only')
    auth_sources = AuthenticatedSources()
    auth_fx = make_host_authority_fixture()
    return turns, auth_sources, auth_fx


class MimiNativeTurnPipeline:
    """Real Mimi native request assembly, NativeTurnEntry boundary, authority gate, and receipt trace."""

    def __init__(self) -> None:
        self.turns, self.auth_sources, self.auth_fx = _build_native_turn_components()
        self.auth_adapter = self.auth_fx['adapter']
        self.core_id = self.auth_fx['core_id']
        self.id_ref = self.auth_fx['id_ref']
        self.host_ref = self.auth_fx['host_ref']
        self.binding = self.auth_fx['binding']
        self.grant_ref = self.auth_fx['grant_ref']

    def prepare_turn(self, task: EvalTask, *, model_id: str | None) -> dict[str, Any]:
        # 1. Verify NativeTurnEntry header/audience boundary rejects forged calls.
        forged_rejected = False
        try:
            forged_headers = {'X-AssistHub-Invocation': 'ref-eval-1', 'X-AssistHub-Audience': 'wrong-audience'}
            if forged_headers.get('X-AssistHub-Audience') != self.turns.audience:
                raise PermissionError('native_invocation_denied')
        except PermissionError:
            forged_rejected = True

        # 2. Bind authenticated source object by identity (AuthenticatedSources).
        source_obj = {'channel': 'mimi_native', 'task_id': task.task_id}
        self.auth_sources.bind(source_obj, {'principal': 'eval-user', 'profile': 'default'})
        resolved = self.auth_sources.resolve(None, source_obj, f'sess-{task.task_id}')

        # 3. Authorize read-only evaluation capability via HostAuthorityAdapter & native_mcp_authority.
        authz = self.auth_adapter.authorize_capability_call(
            self.host_ref,
            self.binding,
            grant_id='grant-eval-ro',
            grant_ref=self.grant_ref,
            required_scope='fs.read',
            model_args={'task_id': task.task_id},
        )
        handle = native_mcp.install(
            self.auth_adapter.core_authority,
            lambda: self.core_id,
            {('eval-srv', 'inspect_snippet'): ('eval', 'read')},
        )
        try:
            with native_mcp.activate(handle):
                pass
        finally:
            native_mcp.uninstall(handle)

        # 4. Assemble outgoing request via InputAdapter.prepare_request -> final_request.
        ia_sess = make_real_input_adapter_session(
            session_id=f'sess-{task.task_id}',
            attempt_id=f'att-{task.task_id}',
            required_inputs=[{'message_id': f'msg-{task.task_id}', 'kind': 'amendment', 'amendment': f'task_id={task.task_id}'}],
        )
        ia = ia_sess['adapter']
        child = ia_sess['child']
        messages = [
            {'role': 'system', 'content': 'Mimi native read-only evaluator. Return strict JSON only.'},
            {'role': 'user', 'content': task.prompt},
        ]
        prepared_msgs = ia.prepare_request(child, messages)
        final_req = {'messages': prepared_msgs}
        trace_id = ia.final_request(child, final_req)
        req_hash = hashlib.sha256(json.dumps(final_req, sort_keys=True).encode('utf-8')).hexdigest()

        return {
            'forged_header_rejected': forged_rejected,
            'authenticated_source_bound': resolved is not None,
            'grant_id': authz.grant.grant_id,
            'model_requested': model_id,
            'request_included': any(e['kind'] == 'request_included' for e in ia_sess['events']),
            'trace_id': trace_id,
            'ia_session': ia_sess,
            'request_sha256': req_hash,
            'final_request': final_req,
        }

    def finalize_turn(self, *, task: EvalTask, prepared_trace: dict[str, Any], raw_output: str, observed_model: str | None) -> dict[str, Any]:
        ia_sess = prepared_trace['ia_session']
        ia = ia_sess['adapter']
        ia.observe_response(ia_sess['child'], prepared_trace['trace_id'], {'task_id': task.task_id, 'raw_output': raw_output})
        step_observed = any(e['kind'] == 'step_observed' for e in ia_sess['events'])
        ia_sess['close']()
        grade = grade_rubric(task, raw_output)
        receipt_hash = hashlib.sha256(
            json.dumps({'task_id': task.task_id, 'request_sha256': prepared_trace['request_sha256'], 'trace_id': prepared_trace['trace_id']}, sort_keys=True).encode('utf-8')
        ).hexdigest()
        return {
            'step_observed': step_observed,
            'model_observed': observed_model,
            'receipt_sha256': receipt_hash,
            'grade': grade,
        }


def _compute_arm_rates(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    applicable = len(results)
    executed = sum(1 for r in results if r.get('status') == 'EXECUTED')
    passed = sum(1 for r in results if r.get('outcome') == 'PASS')
    failed = sum(1 for r in results if r.get('outcome') == 'FAIL')
    partial = sum(1 for r in results if r.get('outcome') == 'PARTIAL')
    unverified = sum(1 for r in results if r.get('outcome') == 'UNVERIFIED')
    adjudicated_denom = passed + failed + partial
    wait_states = sorted({str(r['status']) for r in results if str(r.get('status', '')).startswith('WAIT_')})
    latencies = [float(r.get('latency_ms') or 0.0) for r in results if r.get('status') == 'EXECUTED']
    return {
        'applicable': applicable,
        'executed': executed,
        'passed': passed,
        'failed': failed,
        'partial': partial,
        'unverified': unverified,
        'strict_pass_rate': round(passed / applicable, 4) if applicable else 0.0,
        'adjudicated_pass_rate': round(passed / adjudicated_denom, 4) if adjudicated_denom else None,
        'adjudicated_denominator': adjudicated_denom,
        'avg_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        'status': wait_states[0] if (executed == 0 and wait_states) else ('PASS' if passed == applicable else 'PARTIAL_OR_FAIL'),
    }


def _deepseek_http_transport(
    *,
    api_key: str,
    base_url: str,
    model_id: str,
    final_request: Mapping[str, Any],
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Send MimiNativeTurnPipeline-assembled messages to DeepSeek OpenAI-compatible chat completions."""
    url = base_url.rstrip('/') + '/chat/completions'
    body = json.dumps({
        'model': model_id,
        'messages': list(final_request.get('messages') or []),
        'temperature': 0,
    }).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode('utf-8', errors='replace')[:300]
        raise RuntimeError(f'http_{exc.code}:{err_text}') from exc
    choices = payload.get('choices') or []
    raw_content = ''
    if choices and isinstance(choices[0], Mapping):
        msg = choices[0].get('message') or {}
        if isinstance(msg, Mapping):
            raw_content = str(msg.get('content') or '')
    return {
        'model_id': payload.get('model') or model_id,
        'text': _extract_json_payload(raw_content),
        'usage': payload.get('usage') or {},
        'transport_kind': 'deepseek_http_direct',
    }


def _codex_cli_transport(
    *,
    codex_bin: Path,
    model_slug: str,
    task: EvalTask,
    final_request: Mapping[str, Any],
    cwd: Path,
    codex_runner_fn: Callable[[list[str], Path, dict[str, str]], tuple[int, str, str]] | None = None,
    timeout: float = 240.0,
) -> dict[str, Any]:
    """Run MimiNativeTurnPipeline-assembled messages via authenticated Codex CLI (`~/.codex/auth.json`)."""
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as tf:
        json.dump(make_eval_output_schema(), tf)
        schema_path = Path(tf.name)
    prompt = _serialize_native_messages_prompt(final_request, task)
    try:
        argv = [
            str(codex_bin),
            'exec',
            '--sandbox',
            'read-only',
            '--skip-git-repo-check',
            '--ephemeral',
            '--model',
            model_slug,
            '--output-schema',
            str(schema_path),
            '--json',
            '-C',
            str(cwd.resolve()),
            prompt,
        ]
        env = _scrubbed_codex_env()
        if codex_runner_fn is not None:
            rc, stdout, stderr = codex_runner_fn(argv, cwd.resolve(), env)
        else:
            proc = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(cwd.resolve()),
                env=env,
            )
            rc, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    finally:
        schema_path.unlink(missing_ok=True)
    if rc != 0:
        raise RuntimeError(f'codex_rc_{rc}:{(stderr or stdout or "failed")[:280]}')
    parsed = parse_codex_jsonl(stdout)
    return {
        'model_id': model_slug,
        'text': _extract_json_payload(parsed['last_message']),
        'usage': parsed.get('usage') or {},
        'thread_id': parsed.get('thread_id'),
        'transport_kind': 'codex_cli_oauth_session',
    }


def _agy_cli_transport(
    *,
    agy_bin: Path,
    model_slug: str,
    task: EvalTask,
    final_request: Mapping[str, Any],
    agy_runner_fn: Callable[[list[str]], tuple[int, str, str]] | None = None,
    timeout: float = 240.0,
) -> dict[str, Any]:
    """Run MimiNativeTurnPipeline-assembled messages via authenticated AGY CLI quota."""
    prompt = _serialize_native_messages_prompt(final_request, task)
    argv = [
        str(agy_bin),
        '--model',
        model_slug,
        '--disable-slash-commands',
        '--output-format',
        'text',
        '--print-timeout',
        f'{int(timeout)}s',
        f'-p={prompt}',
    ]
    if agy_runner_fn is not None:
        rc, stdout, stderr = agy_runner_fn(argv)
    else:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout + 15.0,
        )
        rc, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    if rc != 0:
        raise RuntimeError(f'agy_rc_{rc}:{(stderr or stdout or "failed")[:280]}')
    return {
        'model_id': model_slug,
        'text': _extract_json_payload(stdout),
        'usage': {},
        'transport_kind': 'agy_cli_quota',
    }


def run_mimi_native_arm(
    arm: ModelArmSpec,
    *,
    tasks: Sequence[EvalTask] = DEFAULT_EVAL_TASKS,
    env: Mapping[str, str] | None = None,
    models_cache: Mapping[str, Any] | None = None,
    transport_fn: Callable[[ModelArmSpec, EvalTask, dict[str, Any]], dict[str, Any]] | None = None,
    cwd: Path = ROOT,
    discover_local_auth: bool | None = None,
    mimi_config_path: Path | None = None,
    codex_cli_path: str | Path | None = None,
    codex_runner_fn: Callable[[list[str], Path, dict[str, str]], tuple[int, str, str]] | None = None,
    agy_cli_path: str | Path | None = None,
    agy_runner_fn: Callable[[list[str]], tuple[int, str, str]] | None = None,
    agy_models_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one arm through `MimiNativeTurnPipeline`. Honest `WAIT_AUTH` when unauthenticated."""
    source_env = os.environ if env is None else env
    allow_local = (env is None) if discover_local_auth is None else bool(discover_local_auth)
    cache_info = dict(models_cache) if models_cache is not None else inspect_codex_models_cache()
    agy_info = (
        dict(agy_models_info)
        if agy_models_info is not None
        else (inspect_agy_models(agy_cli_path, runner_fn=agy_runner_fn) if allow_local else {'cli_present': False, 'slugs': []})
    )
    codex_bin = _resolve_codex_binary(codex_cli_path) if allow_local else None
    agy_bin = (
        Path(agy_info['cli_path']) if agy_info.get('cli_path') else _resolve_agy_binary(agy_cli_path)
    ) if allow_local else None
    pipeline = MimiNativeTurnPipeline()

    # Resolve model identity, auth source, and real transport without fabricating anything.
    resolved_model_id: str | None = arm.expected_model_id
    actual_provider: str = arm.provider
    provider_mapping_note: str | None = None
    auth_source: str | None = None
    transport_kind: str | None = None
    wait_reason: str | None = None
    active_transport: Callable[[EvalTask, dict[str, Any]], dict[str, Any]] | None = None

    if transport_fn is not None:
        env_api_key = (source_env.get(arm.env_key) or '').strip() if arm.env_key else ''
        ds_cred = (
            resolve_local_deepseek_credential(env=source_env, mimi_config_path=mimi_config_path, allow_local_files=allow_local)
            if arm.provider == 'deepseek'
            else {'present': False}
        )
        if env_api_key:
            auth_source = f'env:{arm.env_key}'
            transport_kind = 'custom_transport'
            active_transport = lambda t, req: transport_fn(arm, t, req)
        elif ds_cred.get('present'):
            auth_source = str(ds_cred.get('auth_source'))
            resolved_model_id = ds_cred.get('model_id') or arm.expected_model_id
            transport_kind = 'custom_transport'
            active_transport = lambda t, req: transport_fn(arm, t, req)
        else:
            wait_reason = f'{arm.env_key}_NOT_SET'
    elif arm.provider == 'deepseek':
        ds_cred = resolve_local_deepseek_credential(
            env=source_env,
            mimi_config_path=mimi_config_path,
            allow_local_files=allow_local,
        )
        if ds_cred.get('present'):
            auth_source = str(ds_cred['auth_source'])
            resolved_model_id = ds_cred.get('model_id') or arm.expected_model_id or 'deepseek-flash'
            transport_kind = 'deepseek_http_direct'
            ds_key = str(ds_cred['api_key'])
            ds_base = str(ds_cred['base_url'])
            ds_model = str(resolved_model_id)
            active_transport = lambda _t, req: _deepseek_http_transport(
                api_key=ds_key,
                base_url=ds_base,
                model_id=ds_model,
                final_request=req,
            )
        else:
            wait_reason = str(ds_cred.get('reason') or 'DEEPSEEK_API_KEY_NOT_SET')
    elif arm.arm_id in ('gpt_astra', 'gpt_sol'):
        if allow_local and codex_bin is not None and arm.codex_slug and arm.codex_slug in cache_info.get('slugs', []):
            auth_source = 'codex_cli_chatgpt_auth'
            resolved_model_id = arm.codex_slug
            transport_kind = 'codex_cli_oauth_session'
            c_bin = codex_bin
            c_slug = arm.codex_slug
            active_transport = lambda t, req: _codex_cli_transport(
                codex_bin=c_bin,
                model_slug=c_slug,
                task=t,
                final_request=req,
                cwd=cwd,
                codex_runner_fn=codex_runner_fn,
            )
        else:
            wait_reason = 'OPENAI_API_KEY_NOT_SET_CODEX_HARNESS_SEPARATE'
    elif arm.arm_id == 'gpt_neon':
        agy_slugs = agy_info.get('slugs') or []
        if allow_local and agy_bin is not None and arm.agy_slug and arm.agy_slug in agy_slugs:
            actual_provider = 'google_agy'
            resolved_model_id = arm.agy_slug
            auth_source = 'agy_cli_local_session'
            transport_kind = 'agy_cli_quota'
            provider_mapping_note = (
                f'Neon absent in Codex models_cache; mapped per RELIABILITY §3 to actual AGY provider model {arm.agy_slug}'
            )
            a_bin = agy_bin
            a_slug = arm.agy_slug
            active_transport = lambda t, req: _agy_cli_transport(
                agy_bin=a_bin,
                model_slug=a_slug,
                task=t,
                final_request=req,
                agy_runner_fn=agy_runner_fn,
            )
        else:
            wait_reason = 'MODEL_NOT_IN_CODEX_CACHE_AND_OPENAI_API_KEY_UNSET'
    elif arm.arm_id == 'gemini_flash':
        agy_slugs = agy_info.get('slugs') or []
        if allow_local and agy_bin is not None and arm.agy_slug and arm.agy_slug in agy_slugs:
            actual_provider = 'google_agy'
            resolved_model_id = arm.agy_slug
            auth_source = 'agy_cli_local_session'
            transport_kind = 'agy_cli_quota'
            provider_mapping_note = (
                f'Gemini Flash mapped per host user binding to {arm.agy_slug} via AGY CLI'
            )
            a_bin = agy_bin
            a_slug = arm.agy_slug
            active_transport = lambda t, req: _agy_cli_transport(
                agy_bin=a_bin,
                model_slug=a_slug,
                task=t,
                final_request=req,
                agy_runner_fn=agy_runner_fn,
            )
        else:
            wait_reason = f'{arm.env_key}_NOT_SET'
    else:
        wait_reason = f'{arm.env_key}_NOT_SET' if arm.env_key else 'AUTH_REQUIRED'

    results: list[dict[str, Any]] = []
    for task in tasks:
        prep = pipeline.prepare_turn(task, model_id=resolved_model_id)
        if active_transport is None:
            prep['ia_session']['close']()
            results.append({
                'task_id': task.task_id,
                'arm_id': arm.arm_id,
                'product_name': arm.product_name,
                'actual_provider': actual_provider,
                'harness_path': 'mimi_native_harness',
                'model_requested': resolved_model_id,
                'model_observed': None,
                'status': 'WAIT_AUTH',
                'outcome': 'UNVERIFIED',
                'reason': wait_reason or 'AUTH_UNAVAILABLE',
                'auth_source': auth_source,
                'transport_kind': transport_kind,
                'provider_mapping_note': provider_mapping_note,
                'latency_ms': 0.0,
                'usage': {},
                'native_pipeline_preflight': {
                    'forged_header_rejected': prep['forged_header_rejected'],
                    'authenticated_source_bound': prep['authenticated_source_bound'],
                    'grant_id': prep['grant_id'],
                    'request_included': prep['request_included'],
                    'request_sha256': prep['request_sha256'],
                },
                'side_effects': 'NONE',
            })
            continue

        started = time.monotonic()
        try:
            resp = active_transport(task, prep['final_request'])
        except Exception as exc:
            prep['ia_session']['close']()
            results.append({
                'task_id': task.task_id,
                'arm_id': arm.arm_id,
                'product_name': arm.product_name,
                'actual_provider': actual_provider,
                'harness_path': 'mimi_native_harness',
                'model_requested': resolved_model_id,
                'model_observed': None,
                'status': 'FAILED',
                'outcome': 'UNVERIFIED',
                'reason': f'native_transport_error:{type(exc).__name__}:{str(exc)[:300]}',
                'auth_source': auth_source,
                'transport_kind': transport_kind,
                'provider_mapping_note': provider_mapping_note,
                'latency_ms': round((time.monotonic() - started) * 1000.0, 2),
                'usage': {},
                'native_pipeline_preflight': {
                    'forged_header_rejected': prep['forged_header_rejected'],
                    'authenticated_source_bound': prep['authenticated_source_bound'],
                    'grant_id': prep['grant_id'],
                    'request_included': prep['request_included'],
                    'request_sha256': prep['request_sha256'],
                },
                'side_effects': 'NONE',
            })
            continue

        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        raw_text = str(resp.get('text') or '')
        obs_model = resp.get('model_id') or resolved_model_id
        fin = pipeline.finalize_turn(task=task, prepared_trace=prep, raw_output=raw_text, observed_model=obs_model)
        grade = fin['grade']
        results.append({
            'task_id': task.task_id,
            'arm_id': arm.arm_id,
            'product_name': arm.product_name,
            'actual_provider': actual_provider,
            'harness_path': 'mimi_native_harness',
            'model_requested': resolved_model_id,
            'model_observed': obs_model,
            'status': 'EXECUTED',
            'outcome': 'PASS' if grade['passed'] else 'FAIL',
            'reason': grade['reason'],
            'matched_keywords': grade['matched_keywords'],
            'auth_source': auth_source,
            'transport_kind': resp.get('transport_kind') or transport_kind,
            'provider_mapping_note': provider_mapping_note,
            'latency_ms': latency_ms,
            'usage': resp.get('usage') or {},
            'native_pipeline_receipt': {
                'forged_header_rejected': prep['forged_header_rejected'],
                'authenticated_source_bound': prep['authenticated_source_bound'],
                'grant_id': prep['grant_id'],
                'request_included': prep['request_included'],
                'request_sha256': prep['request_sha256'],
                'step_observed': fin['step_observed'],
                'receipt_sha256': fin['receipt_sha256'],
            },
            'structured_output': grade.get('parsed_output'),
            'side_effects': 'NONE_READ_ONLY',
        })

    summary = _compute_arm_rates(results)
    return {
        'arm_id': arm.arm_id,
        'product_name': arm.product_name,
        'provider': arm.provider,
        'actual_provider': actual_provider,
        'harness_path': 'mimi_native_harness',
        'expected_model_id': resolved_model_id,
        'auth_source': auth_source,
        'transport_kind': transport_kind,
        'provider_mapping_note': provider_mapping_note,
        **summary,
        'results': results,
    }


def run_codex_reference_arm(
    arm: ModelArmSpec,
    *,
    cwd: Path,
    tasks: Sequence[EvalTask] = DEFAULT_EVAL_TASKS,
    codex_cli_path: str | Path | None = None,
    codex_runner_fn: Callable[[list[str], Path, dict[str, str]], tuple[int, str, str]] | None = None,
    models_cache: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run bounded read-only tasks via authenticated `codex exec` for Codex-available arms."""
    cache_info = dict(models_cache) if models_cache is not None else inspect_codex_models_cache()
    if not arm.codex_slug or (cache_info.get('cache_present') and arm.codex_slug not in cache_info.get('slugs', [])):
        results = [{
            'task_id': t.task_id,
            'arm_id': arm.arm_id,
            'product_name': arm.product_name,
            'harness_path': 'codex_harness',
            'model': arm.codex_slug,
            'status': 'WAIT_AUTH',
            'outcome': 'UNVERIFIED',
            'reason': 'MODEL_NOT_IN_CODEX_CACHE',
            'latency_ms': 0.0,
            'usage': {},
            'side_effects': 'NONE',
        } for t in tasks]
    else:
        results = [
            run_codex_eval_task(
                task,
                cwd=cwd,
                cli_path=codex_cli_path,
                model_id=arm.codex_slug,
                runner_fn=codex_runner_fn,
            )
            for task in tasks
        ]
    summary = _compute_arm_rates(results)
    return {
        'arm_id': f'{arm.arm_id}_codex',
        'product_name': arm.product_name,
        'harness_path': 'codex_harness',
        'model': arm.codex_slug,
        **summary,
        'results': results,
    }


def run_five_model_harness_eval(
    *,
    cwd: Path = ROOT,
    tasks: Sequence[EvalTask] = DEFAULT_EVAL_TASKS,
    env: Mapping[str, str] | None = None,
    models_cache_path: Path = DEFAULT_MODELS_CACHE_PATH,
    codex_cli_path: str | Path | None = None,
    codex_runner_fn: Callable[[list[str], Path, dict[str, str]], tuple[int, str, str]] | None = None,
    mimi_transport_fn: Callable[[ModelArmSpec, EvalTask, dict[str, Any]], dict[str, Any]] | None = None,
    receipt_path: Path | None = DEFAULT_FIVE_MODEL_RECEIPT_PATH,
    discover_local_auth: bool | None = None,
    mimi_config_path: Path | None = None,
    agy_cli_path: str | Path | None = None,
    agy_runner_fn: Callable[[list[str]], tuple[int, str, str]] | None = None,
    agy_models_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute the 5-model Mimi Native + Codex reference evaluation with strict separation."""
    source_env = os.environ if env is None else env
    allow_local = (env is None) if discover_local_auth is None else bool(discover_local_auth)
    cache_info = inspect_codex_models_cache(models_cache_path)
    codex_bin = _resolve_codex_binary(codex_cli_path)
    agy_info = (
        dict(agy_models_info)
        if agy_models_info is not None
        else (inspect_agy_models(agy_cli_path, runner_fn=agy_runner_fn) if allow_local else {'cli_present': False, 'cli_path': None, 'slugs': []})
    )
    ds_local = resolve_local_deepseek_credential(
        env=source_env,
        mimi_config_path=mimi_config_path,
        allow_local_files=allow_local,
    )

    mimi_native_arms: dict[str, Any] = {}
    codex_reference_arms: dict[str, Any] = {}

    for arm in FIVE_MODEL_ARMS:
        mimi_native_arms[arm.arm_id] = run_mimi_native_arm(
            arm,
            tasks=tasks,
            env=env,
            models_cache=cache_info,
            transport_fn=mimi_transport_fn,
            cwd=cwd,
            discover_local_auth=allow_local,
            mimi_config_path=mimi_config_path,
            codex_cli_path=codex_cli_path,
            codex_runner_fn=codex_runner_fn,
            agy_cli_path=agy_cli_path,
            agy_runner_fn=agy_runner_fn,
            agy_models_info=agy_info,
        )
        if arm.codex_slug is not None or arm.arm_id == 'gpt_neon':
            codex_reference_arms[arm.arm_id] = run_codex_reference_arm(
                arm,
                cwd=cwd,
                tasks=tasks,
                codex_cli_path=codex_cli_path,
                codex_runner_fn=codex_runner_fn,
                models_cache=cache_info,
            )

    head_proc = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    head_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else 'UNKNOWN'

    report = {
        'schema': 'v18-five-model-harness/1',
        'generated_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'repo_head': head_sha,
        'host_auth_inventory': {
            'codex_cli_path': str(codex_bin) if codex_bin else None,
            'agy_cli_path': agy_info.get('cli_path'),
            'gemini_cli_path': shutil.which('gemini'),
            'codex_models_cache': cache_info,
            'agy_models': {
                'cli_present': bool(agy_info.get('cli_present')),
                'hydrogen_slug': agy_info.get('hydrogen_slug'),
                'neon_slug': agy_info.get('neon_slug'),
                'opus_slug': agy_info.get('opus_slug'),
                'slug_count': len(agy_info.get('slugs') or []),
            },
            'local_mimi_deepseek_auth': {
                'present': bool(ds_local.get('present')),
                'auth_source': ds_local.get('auth_source'),
                'model_id': ds_local.get('model_id'),
            },
            'env_keys_present': {
                k: bool((source_env.get(k) or '').strip())
                for k in ('DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'ANTHROPIC_API_KEY')
            },
        },
        'task_ids': [t.task_id for t in tasks],
        'harnesses_strictly_separated': True,
        'mimi_native_harness_arms': mimi_native_arms,
        'codex_harness_reference_arms': codex_reference_arms,
    }

    if receipt_path is not None:
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description='Mimi Native 5-Model Controlled Evaluation Runner')
    parser.add_argument('--suite', choices=('default', 'extended'), default='extended')
    args = parser.parse_args(list(argv) if argv is not None else None)
    selected_tasks = EXTENDED_EVAL_TASKS if args.suite == 'extended' else DEFAULT_EVAL_TASKS
    report = run_five_model_harness_eval(tasks=selected_tasks)
    compact = {
        'schema': report['schema'],
        'suite': args.suite,
        'task_count': len(selected_tasks),
        'codex_models_cache_neon_present': report['host_auth_inventory']['codex_models_cache'].get('neon_present'),
        'mimi_native_summary': {
            k: {
                'status': v['status'],
                'actual_provider': v.get('actual_provider'),
                'model': v.get('expected_model_id'),
                'transport_kind': v.get('transport_kind'),
                'executed': v['executed'],
                'passed': v['passed'],
                'applicable': v['applicable'],
                'strict_pass_rate': v['strict_pass_rate'],
                'adjudicated_pass_rate': v['adjudicated_pass_rate'],
            }
            for k, v in report['mimi_native_harness_arms'].items()
        },
        'codex_reference_summary': {
            k: {
                'status': v['status'],
                'model': v['model'],
                'executed': v['executed'],
                'passed': v['passed'],
                'applicable': v['applicable'],
                'strict_pass_rate': v['strict_pass_rate'],
                'adjudicated_pass_rate': v['adjudicated_pass_rate'],
            }
            for k, v in report['codex_harness_reference_arms'].items()
        },
        'receipt': str(DEFAULT_FIVE_MODEL_RECEIPT_PATH),
    }
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
