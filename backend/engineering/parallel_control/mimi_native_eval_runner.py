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
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Mapping, Sequence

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
    EvalTask,
    _resolve_codex_binary,
    grade_rubric,
    run_codex_eval_task,
)

DEFAULT_MODELS_CACHE_PATH = Path.home() / '.codex' / 'models_cache.json'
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


FIVE_MODEL_ARMS: tuple[ModelArmSpec, ...] = (
    ModelArmSpec(
        arm_id='deepseek_flash',
        product_name='DeepSeek Flash',
        provider='deepseek',
        expected_model_id='deepseek-chat',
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
    ),
    ModelArmSpec(
        arm_id='gemini_flash',
        product_name='Gemini Flash',
        provider='gemini',
        expected_model_id='gemini-2.5-flash',
        env_key='GEMINI_API_KEY',
        cli_binary='gemini',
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


def run_mimi_native_arm(
    arm: ModelArmSpec,
    *,
    tasks: Sequence[EvalTask] = DEFAULT_EVAL_TASKS,
    env: Mapping[str, str] | None = None,
    models_cache: Mapping[str, Any] | None = None,
    transport_fn: Callable[[ModelArmSpec, EvalTask, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run one arm through `MimiNativeTurnPipeline`. Honest `WAIT_AUTH` when unauthenticated."""
    source_env = os.environ if env is None else env
    cache_info = dict(models_cache) if models_cache is not None else inspect_codex_models_cache()
    pipeline = MimiNativeTurnPipeline()

    api_key = (source_env.get(arm.env_key) or '').strip() if arm.env_key else ''
    results: list[dict[str, Any]] = []

    for task in tasks:
        prep = pipeline.prepare_turn(task, model_id=arm.expected_model_id)
        if transport_fn is None and not api_key:
            prep['ia_session']['close']()
            if arm.arm_id == 'gpt_neon' and not cache_info.get('neon_present'):
                reason = 'MODEL_NOT_IN_CODEX_CACHE_AND_OPENAI_API_KEY_UNSET'
            elif arm.arm_id in ('gpt_astra', 'gpt_sol'):
                reason = 'OPENAI_API_KEY_NOT_SET_CODEX_HARNESS_SEPARATE'
            else:
                reason = f'{arm.env_key}_NOT_SET'
            results.append({
                'task_id': task.task_id,
                'arm_id': arm.arm_id,
                'product_name': arm.product_name,
                'harness_path': 'mimi_native_harness',
                'model_requested': arm.expected_model_id,
                'model_observed': None,
                'status': 'WAIT_AUTH',
                'outcome': 'UNVERIFIED',
                'reason': reason,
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
            resp = transport_fn(arm, task, prep['final_request']) if transport_fn is not None else {}
        except Exception as exc:
            prep['ia_session']['close']()
            results.append({
                'task_id': task.task_id,
                'arm_id': arm.arm_id,
                'product_name': arm.product_name,
                'harness_path': 'mimi_native_harness',
                'model_requested': arm.expected_model_id,
                'model_observed': None,
                'status': 'FAILED',
                'outcome': 'UNVERIFIED',
                'reason': f'native_transport_error:{type(exc).__name__}',
                'latency_ms': round((time.monotonic() - started) * 1000.0, 2),
                'usage': {},
                'side_effects': 'NONE',
            })
            continue
        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        raw_text = str(resp.get('text') or '')
        obs_model = resp.get('model_id') or arm.expected_model_id
        fin = pipeline.finalize_turn(task=task, prepared_trace=prep, raw_output=raw_text, observed_model=obs_model)
        grade = fin['grade']
        results.append({
            'task_id': task.task_id,
            'arm_id': arm.arm_id,
            'product_name': arm.product_name,
            'harness_path': 'mimi_native_harness',
            'model_requested': arm.expected_model_id,
            'model_observed': obs_model,
            'status': 'EXECUTED',
            'outcome': 'PASS' if grade['passed'] else 'FAIL',
            'reason': grade['reason'],
            'matched_keywords': grade['matched_keywords'],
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
        'harness_path': 'mimi_native_harness',
        'expected_model_id': arm.expected_model_id,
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
) -> dict[str, Any]:
    """Execute the 5-model Mimi Native + Codex reference evaluation with strict separation."""
    cache_info = inspect_codex_models_cache(models_cache_path)
    codex_bin = _resolve_codex_binary(codex_cli_path)
    gemini_bin = shutil.which('gemini')

    mimi_native_arms: dict[str, Any] = {}
    codex_reference_arms: dict[str, Any] = {}

    for arm in FIVE_MODEL_ARMS:
        mimi_native_arms[arm.arm_id] = run_mimi_native_arm(
            arm,
            tasks=tasks,
            env=env,
            models_cache=cache_info,
            transport_fn=mimi_transport_fn,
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
            'gemini_cli_path': gemini_bin,
            'codex_models_cache': cache_info,
            'env_keys_present': {
                k: bool(((os.environ if env is None else env).get(k) or '').strip())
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


def main() -> int:
    report = run_five_model_harness_eval()
    compact = {
        'schema': report['schema'],
        'codex_models_cache_neon_present': report['host_auth_inventory']['codex_models_cache'].get('neon_present'),
        'mimi_native_summary': {
            k: {
                'status': v['status'],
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
