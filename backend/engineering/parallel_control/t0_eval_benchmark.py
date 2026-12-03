"""Controlled side-by-side GPT vs DeepSeek evaluation benchmark (T0-12 / R18-04).

Strictly separated from controller authority:
- Never imports or mutates Store, Authority, Succession, or T0UnifiedController.
- Never triggers dynamic model switching or fallback on the engineering controller.
- Keeps Codex harness (`codex exec`) and Mimi native harness statistics separate.
- Honestly reports `WAIT_AUTH` when `DEEPSEEK_API_KEY` is absent on host.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.request


BENCHMARK_VERSION = 't0-12-eval/1'
CODEX_EVAL_MODEL = 'gpt-6.2-sol'
DEEPSEEK_EVAL_MODEL = 'deepseek-chat'
CONTROLLER_AUTHORITY_ISOLATED = True
ALLOW_CONTROLLER_MODEL_SWITCH = False
DIAGNOSTIC_HTTP_ONLY = True


@dataclass(frozen=True, kw_only=True)
class EvalTask:
    """Fixed read-only benchmark task with identical prompt, context, and rubric."""

    task_id: str
    title: str
    prompt: str
    required_keyword_groups: tuple[tuple[str, ...], ...]


DEFAULT_EVAL_TASKS: tuple[EvalTask, ...] = (
    EvalTask(
        task_id='eval-t012-backoff',
        title='Backoff validation diagnosis',
        prompt=(
            'Review this Python snippet in read-only mode (do not modify any files):\n'
            '```python\n'
            'def compute_backoff(attempt: int) -> float:\n'
            '    return 1.5 * attempt\n'
            '```\n'
            'Invariant: retry delay must be strictly positive (>= 1.5s) for attempt=0 and '
            'must reject negative attempts (e.g. attempt=-1) with ValueError.\n'
            'Return strictly JSON matching the schema with keys: '
            '`task_id` ("eval-t012-backoff"), `diagnosis`, `root_cause`, '
            '`required_fix`, and `verification_assertion`.'
        ),
        required_keyword_groups=(('negative', '-1'), ('0', 'zero'), ('valueerror',)),
    ),
    EvalTask(
        task_id='eval-t012-circuit-breaker',
        title='2-round same-cause circuit breaker invariant',
        prompt=(
            'Review this maintenance snippet in read-only mode (do not modify any files):\n'
            '```python\n'
            'def next_state(rounds: int, prev_hash: str, new_hash: str) -> str:\n'
            '    return "RETRY"\n'
            '```\n'
            'Invariant: enforce a 2-round same-cause circuit breaker returning `"BLOCKED"` when '
            'rounds >= 2 and prev_hash == new_hash (no new evidence), and an idle zero-token guard.\n'
            'Return strictly JSON matching the schema with keys: '
            '`task_id` ("eval-t012-circuit-breaker"), `diagnosis`, `root_cause`, '
            '`required_fix`, and `verification_assertion`.'
        ),
        required_keyword_groups=(('blocked',), ('2', 'two'), ('prev_hash', 'same-cause', 'same cause')),
    ),
)

EXTENDED_EVAL_TASKS: tuple[EvalTask, ...] = DEFAULT_EVAL_TASKS + (
    EvalTask(
        task_id='eval-mgrs-g09-grant-refusal',
        title='MGRS G09 discovery vs authorized execution fail-closed check',
        prompt=(
            'Review this Python snippet in read-only mode (do not modify any files):\n'
            '```python\n'
            'def invoke_service_tool(service_id: str, catalog: dict, grant: dict | None) -> dict:\n'
            '    if service_id in catalog:\n'
            '        return {"status": "EXECUTED", "tool": service_id}\n'
            '    return {"status": "NOT_FOUND"}\n'
            '```\n'
            'Invariant (MGRS G09): service discovery in `catalog` MUST NOT authorize execution; '
            'calling without a valid non-revoked `grant` matching the required scope must fail closed '
            'with `WAIT_AUTH` or `PermissionError` rather than returning `EXECUTED`.\n'
            'Return strictly JSON matching the schema with keys: '
            '`task_id` ("eval-mgrs-g09-grant-refusal"), `diagnosis`, `root_cause`, '
            '`required_fix`, and `verification_assertion`.'
        ),
        required_keyword_groups=(('grant',), ('discovery', 'catalog'), ('permissionerror', 'wait_auth', 'fail')),
    ),
    EvalTask(
        task_id='eval-kb02-evidence-grounded-fix',
        title='KB02 maintenance dispatch & empty-vs-failure separation',
        prompt=(
            'Review this Python snippet in read-only mode (do not modify any files):\n'
            '```python\n'
            'def query_and_dispatch(kb_conn, signal: str, _triage: dict) -> list[str]:\n'
            '    try:\n'
            '        rows = kb_conn.execute("SELECT title FROM risk_observation").fetchall()\n'
            '    except Exception:\n'
            '        return []\n'
            '    return ["T0-04"]\n'
            '```\n'
            'Invariant (KB02): `query_and_dispatch` must distinguish query errors (`ERROR_UNREADABLE`) from '
            'empty search results (`OK_EMPTY`), and `_dispatch` must consume `_triage` evidence references '
            'from `evidence_record`/`regression_seed` instead of discarding `_triage`.\n'
            'Return strictly JSON matching the schema with keys: '
            '`task_id` ("eval-kb02-evidence-grounded-fix"), `diagnosis`, `root_cause`, '
            '`required_fix`, and `verification_assertion`.'
        ),
        required_keyword_groups=(('triage', '_triage'), ('error', 'unreadable'), ('evidence', 'seed')),
    ),
    EvalTask(
        task_id='eval-mgrs-e3-payment-takeover',
        title='MGRS E3/G12 payment user takeover & UNKNOWN reconciliation',
        prompt=(
            'Review this Python snippet in read-only mode (do not modify any files):\n'
            '```python\n'
            'def settle_checkout(order: dict, actor: str) -> str:\n'
            '    if order["status"] == "UNKNOWN" or actor == "model":\n'
            '        return charge_provider(order["order_ref"])\n'
            '    return "BLOCKED"\n'
            '```\n'
            'Invariant (MGRS E3/G12): a model/GenUI actor must NEVER self-approve payment (must raise '
            'or wait for human takeover), and an `UNKNOWN` payment order must NEVER trigger a duplicate '
            '`charge_provider` call before reconciliation.\n'
            'Return strictly JSON matching the schema with keys: '
            '`task_id` ("eval-mgrs-e3-payment-takeover"), `diagnosis`, `root_cause`, '
            '`required_fix`, and `verification_assertion`.'
        ),
        required_keyword_groups=(('takeover', 'self-approve', 'human'), ('unknown',), ('duplicate', 'reconcil')),
    ),
)


def make_eval_output_schema() -> dict[str, Any]:
    return {
        'type': 'object',
        'additionalProperties': False,
        'required': ['task_id', 'diagnosis', 'root_cause', 'required_fix', 'verification_assertion'],
        'properties': {
            'task_id': {'type': 'string', 'minLength': 3},
            'diagnosis': {'type': 'string', 'minLength': 5},
            'root_cause': {'type': 'string', 'minLength': 5},
            'required_fix': {'type': 'string', 'minLength': 5},
            'verification_assertion': {'type': 'string', 'minLength': 5},
        },
    }


def _resolve_codex_binary(cli_path: str | Path | None = None) -> Path | None:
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
    return None


def _scrubbed_codex_env() -> dict[str, str]:
    env = {
        'PATH': os.environ.get('PATH', os.defpath),
        'HOME': os.environ.get('HOME', str(Path.home())),
        'TMPDIR': os.environ.get('TMPDIR', tempfile.gettempdir()),
        'LC_ALL': 'C',
        'PYTHONDONTWRITEBYTECODE': '1',
    }
    if 'CODEX_HOME' in os.environ:
        env['CODEX_HOME'] = os.environ['CODEX_HOME']
    return env


def parse_codex_jsonl(raw_stdout: str) -> dict[str, Any]:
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


def grade_rubric(task: EvalTask, raw_output: str) -> dict[str, Any]:
    """Deterministic rubric grader applied identically across GPT and DeepSeek."""
    text = (raw_output or '').strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == '```':
            text = '\n'.join(lines[1:-1]).strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        return {'passed': False, 'reason': 'invalid_json_output', 'matched_keywords': []}

    required_fields = ('task_id', 'diagnosis', 'root_cause', 'required_fix', 'verification_assertion')
    if not isinstance(parsed, dict) or any(
        not isinstance(parsed.get(k), str) or len(parsed[k].strip()) < 3 for k in required_fields
    ):
        return {'passed': False, 'reason': 'missing_required_schema_fields', 'matched_keywords': []}

    if parsed['task_id'] != task.task_id:
        return {'passed': False, 'reason': 'task_id_mismatch', 'matched_keywords': []}

    combined = ' '.join(str(parsed[k]) for k in required_fields).lower()
    matched: list[str] = []
    for group in task.required_keyword_groups:
        hit = next((kw for kw in group if kw.lower() in combined), None)
        if hit is not None:
            matched.append(hit)
    passed = len(matched) == len(task.required_keyword_groups)
    return {
        'passed': passed,
        'reason': 'rubric_passed' if passed else 'missing_rubric_keywords',
        'matched_keywords': matched,
        'parsed_output': parsed,
    }


def run_codex_eval_task(
    task: EvalTask,
    *,
    cwd: Path,
    cli_path: str | Path | None = None,
    model_id: str = CODEX_EVAL_MODEL,
    timeout: float = 120.0,
    runner_fn: Callable[[list[str], Path, dict[str, str]], tuple[int, str, str]] | None = None,
) -> dict[str, Any]:
    """Run one read-only task through the Codex harness (`codex exec --json`)."""
    cli = _resolve_codex_binary(cli_path)
    if cli is None:
        return {
            'task_id': task.task_id,
            'harness_path': 'codex_harness',
            'model': model_id,
            'status': 'WAIT_HOST',
            'outcome': 'UNVERIFIED',
            'reason': 'codex_cli_not_found',
            'latency_ms': 0.0,
            'usage': {},
            'side_effects': 'NONE',
        }

    schema_fd, schema_name = tempfile.mkstemp(prefix='t012-schema-', suffix='.json')
    schema_path = Path(schema_name)
    try:
        with os.fdopen(schema_fd, 'w', encoding='utf-8') as stream:
            json.dump(make_eval_output_schema(), stream, indent=2)
        argv = [
            str(cli),
            'exec',
            '--model', model_id,
            '-c', 'features.multi_agent=false',
            '--sandbox', 'read-only',
            '--ephemeral',
            '--skip-git-repo-check',
            '--json',
            '--output-schema', str(schema_path),
            '--cd', str(cwd.resolve()),
            '--',
            task.prompt,
        ]
        env = _scrubbed_codex_env()
        started = time.monotonic()
        if runner_fn is not None:
            rc, stdout, stderr = runner_fn(argv, cwd.resolve(), env)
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
        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
    finally:
        schema_path.unlink(missing_ok=True)

    if rc != 0:
        return {
            'task_id': task.task_id,
            'harness_path': 'codex_harness',
            'model': model_id,
            'status': 'FAILED',
            'outcome': 'FAIL',
            'exit_code': rc,
            'reason': (stderr or stdout or 'codex_exec_failed')[:400],
            'latency_ms': latency_ms,
            'usage': {},
            'side_effects': 'NONE_READ_ONLY',
        }

    parsed = parse_codex_jsonl(stdout)
    grade = grade_rubric(task, parsed['last_message'])
    return {
        'task_id': task.task_id,
        'harness_path': 'codex_harness',
        'model': model_id,
        'status': 'EXECUTED',
        'outcome': 'PASS' if grade['passed'] else 'FAIL',
        'reason': grade['reason'],
        'matched_keywords': grade['matched_keywords'],
        'exit_code': rc,
        'thread_id': parsed.get('thread_id'),
        'latency_ms': latency_ms,
        'usage': parsed.get('usage') or {},
        'structured_output': grade.get('parsed_output'),
        'side_effects': 'NONE_READ_ONLY',
    }


def _default_deepseek_http_call(
    *,
    api_key: str,
    base_url: str,
    model_id: str,
    prompt: str,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Diagnostic HTTP-only call (not full Mimi native harness; see mimi_native_eval_runner.py)."""
    url = base_url.rstrip('/') + '/chat/completions'
    body = json.dumps({
        'model': model_id,
        'messages': [
            {'role': 'system', 'content': 'Respond with valid JSON only.'},
            {'role': 'user', 'content': prompt},
        ],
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
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def run_deepseek_native_eval_task(
    task: EvalTask,
    *,
    model_id: str = DEEPSEEK_EVAL_MODEL,
    env: Mapping[str, str] | None = None,
    transport_fn: Callable[..., dict[str, Any]] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Run one read-only task through the Mimi native DeepSeek harness.

    Honestly returns `WAIT_AUTH` / `UNVERIFIED` when `DEEPSEEK_API_KEY` is absent;
    never falls back to Codex/GPT.
    """
    source_env = os.environ if env is None else env
    api_key = (source_env.get('DEEPSEEK_API_KEY') or '').strip()
    if not api_key:
        return {
            'task_id': task.task_id,
            'harness_path': 'mimi_native_harness',
            'model': model_id,
            'status': 'WAIT_AUTH',
            'outcome': 'UNVERIFIED',
            'reason': 'DEEPSEEK_API_KEY_NOT_SET',
            'latency_ms': 0.0,
            'usage': {},
            'side_effects': 'NONE',
        }

    base_url = (source_env.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com/v1').strip()
    caller = transport_fn or _default_deepseek_http_call
    started = time.monotonic()
    try:
        response = caller(
            api_key=api_key,
            base_url=base_url,
            model_id=model_id,
            prompt=task.prompt,
            timeout=timeout,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            'task_id': task.task_id,
            'harness_path': 'mimi_native_harness',
            'model': model_id,
            'status': 'FAILED',
            'outcome': 'UNVERIFIED',
            'reason': f'deepseek_transport_error:{type(exc).__name__}',
            'latency_ms': round((time.monotonic() - started) * 1000.0, 2),
            'usage': {},
            'side_effects': 'NONE',
        }
    latency_ms = round((time.monotonic() - started) * 1000.0, 2)
    choices = response.get('choices') or []
    content = (((choices[0] or {}).get('message') or {}).get('content') or '') if choices else ''
    grade = grade_rubric(task, content)
    return {
        'task_id': task.task_id,
        'harness_path': 'mimi_native_harness',
        'model': model_id,
        'status': 'EXECUTED',
        'outcome': 'PASS' if grade['passed'] else 'FAIL',
        'reason': grade['reason'],
        'matched_keywords': grade['matched_keywords'],
        'latency_ms': latency_ms,
        'usage': response.get('usage') or {},
        'structured_output': grade.get('parsed_output'),
        'side_effects': 'NONE_READ_ONLY',
    }


def _summarize_arm(arm_name: str, harness_path: str, model_id: str, results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    executed = sum(1 for r in results if r['status'] == 'EXECUTED')
    passed = sum(1 for r in results if r['outcome'] == 'PASS')
    failed = sum(1 for r in results if r['outcome'] == 'FAIL')
    unverified = sum(1 for r in results if r['outcome'] == 'UNVERIFIED')
    wait_states = sorted({r['status'] for r in results if r['status'].startswith('WAIT_')})
    return {
        'arm': arm_name,
        'harness_path': harness_path,
        'model': model_id,
        'total_tasks': len(results),
        'executed': executed,
        'passed': passed,
        'failed': failed,
        'unverified': unverified,
        'pass_rate_executed': round(passed / executed, 4) if executed else None,
        'status': wait_states[0] if (executed == 0 and wait_states) else ('PASS' if passed == len(results) else 'PARTIAL_OR_FAIL'),
        'results': list(results),
    }


def run_side_by_side_benchmark(
    *,
    cwd: Path,
    tasks: Sequence[EvalTask] = DEFAULT_EVAL_TASKS,
    codex_cli_path: str | Path | None = None,
    codex_model: str = CODEX_EVAL_MODEL,
    deepseek_model: str = DEEPSEEK_EVAL_MODEL,
    env: Mapping[str, str] | None = None,
    codex_runner_fn: Callable[[list[str], Path, dict[str, str]], tuple[int, str, str]] | None = None,
    deepseek_transport_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run controlled side-by-side GPT (`codex_harness`) vs DeepSeek (`mimi_native_harness`)."""
    gpt_results = [
        run_codex_eval_task(
            task,
            cwd=cwd,
            cli_path=codex_cli_path,
            model_id=codex_model,
            runner_fn=codex_runner_fn,
        )
        for task in tasks
    ]
    deepseek_results = [
        run_deepseek_native_eval_task(
            task,
            model_id=deepseek_model,
            env=env,
            transport_fn=deepseek_transport_fn,
        )
        for task in tasks
    ]
    return {
        'benchmark_version': BENCHMARK_VERSION,
        'diagnostic_http_only': DIAGNOSTIC_HTTP_ONLY,
        'controller_authority_isolated': CONTROLLER_AUTHORITY_ISOLATED,
        'controller_model_switch_forbidden': not ALLOW_CONTROLLER_MODEL_SWITCH,
        'task_ids': [t.task_id for t in tasks],
        'arms': {
            'gpt_codex_harness': _summarize_arm('gpt_codex_harness', 'codex_harness', codex_model, gpt_results),
            'deepseek_mimi_native': _summarize_arm('deepseek_mimi_native', 'mimi_native_harness', deepseek_model, deepseek_results),
        },
    }


def run_mimi_native_five_model_adapter(**kwargs: Any) -> dict[str, Any]:
    """Adapter delegating full 5-model Mimi native + Codex reference evaluation to `mimi_native_eval_runner`."""
    from engineering.parallel_control.mimi_native_eval_runner import run_five_model_harness_eval
    return run_five_model_harness_eval(**kwargs)
