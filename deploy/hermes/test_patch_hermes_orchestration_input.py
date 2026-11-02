import ast
import importlib.util
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import pytest

spec = importlib.util.spec_from_file_location('input_patch', Path(__file__).with_name('patch_hermes_orchestration_input.py'))
patcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patcher)
ROOT = Path(os.environ.get('HERMES_SOURCE', Path(__file__).resolve().parents[3] / 'repos/hermes'))


@pytest.fixture
def patched(tmp_path):
    assert (ROOT / 'agent/turn_api_call.py').exists(), 'provide pinned real Hermes via HERMES_SOURCE'
    for path in patcher.EDITS:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, target)
    assert patcher.apply_patch(tmp_path)
    assert not patcher.apply_patch(tmp_path)
    return tmp_path


def test_real_source_idempotent_and_fail_closed(patched):
    for path in patcher.EDITS:
        compile((patched / path).read_text(), path, 'exec')
    path = 'agent/tool_executor.py'
    with pytest.raises(ValueError):
        patcher.patch('unknown version', path)


def test_actual_native_tool_boundary_blocks_after_acl(patched):
    # Execute the real upstream function, with only surrounding dependencies faked.
    tree = ast.parse((patched / 'agent/tool_executor.py').read_text())
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_dispatch_authorized_once')
    module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), function], type_ignores=[])
    events = []
    import sys
    from unittest.mock import patch
    ns = dict(_pre_tool_block=lambda a, r: (events.append('acl') or None, r.args),
              _blocked_tool_result=lambda *a, **kw: kw['block_error_type'],
              _begin_tool_execution=lambda *a: None,
              _run_with_activity_heartbeat=lambda a, n, fn: fn())
    exec(compile(ast.fix_missing_locations(module), 'real_tool_boundary', 'exec'), ns)
    allowed = [False]
    agent = SimpleNamespace(_tool_guardrails=SimpleNamespace(before_call=lambda *a: SimpleNamespace(allows_execution=True)),
                            _mimi_input_bridge=SimpleNamespace(tool_allowed=lambda a: events.append('basis') or allowed[0]))
    ref = SimpleNamespace(name='test_tool', args={})
    def invoke():
        return ns['_dispatch_authorized_once'](agent, SimpleNamespace(), ref, execute=lambda args: events.append('execute') or 'ran',
            scope_block=None, display_index=None, begin_execution=None, authorization_gate=None)
    fake = SimpleNamespace(prepare_current_terminal=lambda ref: None)
    with patch.dict(sys.modules, {'agent.terminal_approval_batch': fake}):
        assert invoke() == 'stale_managed_basis'
        assert events == ['acl', 'basis']
        allowed[0] = True
        assert invoke() == 'ran'
        assert events[-3:] == ['acl', 'basis', 'execute']


def test_final_hook_is_inside_real_dispatch_after_preflight(patched):
    tree = ast.parse((patched / 'agent/turn_api_call.py').read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_perform_api_call')
    source = ast.unparse(fn)
    assert source.index('preflight_kwargs') < source.index('final_request') < source.index('_interruptible_streaming_api_call')
    assert 'return _mimi_observed(relay_llm.execute' in source
    assembly = (patched / 'agent/turn_request_assembly.py').read_text()
    assert assembly.index('_apply_context_engine_selection(\n') < assembly.index('_mimi_input.prepare_request') < assembly.index('_initial_cache_plan =')


def test_real_request_closure_records_final_payload_and_response(patched):
    tree = ast.parse((patched / 'agent/turn_api_call.py').read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_perform_api_call')
    module = ast.Module(body=[fn], type_ignores=[])
    events = []
    def preflight(payload, **kwargs):
        events.append('preflight')
        return dict(payload, messages=[{'role': 'user', 'content': 'final selected context'}])
    def final(agent, payload):
        events.append(('included', payload['messages'][0]['content']))
        return 'trace-id'
    def observe(agent, trace, response):
        events.append(('observed', trace, response))
    agent = SimpleNamespace(api_mode='codex_responses', _get_transport=lambda: SimpleNamespace(preflight_kwargs=preflight),
        _is_copilot_url=lambda: False, _is_codex_backend=lambda: True,
        _mimi_input_bridge=SimpleNamespace(final_request=final, observe_response=observe),
        _interruptible_streaming_api_call=lambda payload, **kw: events.append('provider-called') or 'response')
    ns = dict(agent=agent, _use_streaming=True, _stop_spinner=lambda: None)
    exec(compile(ast.fix_missing_locations(module), 'real_request_closure', 'exec'), ns)
    assert ns['_perform_api_call']({'messages': []}) == 'response'
    assert events == ['preflight', ('included', 'final selected context'), 'provider-called', ('observed', 'trace-id', 'response')]
    def failure(payload, **kw):
        raise RuntimeError('provider failed')
    agent._interruptible_streaming_api_call = failure
    events.clear()
    with pytest.raises(RuntimeError):
        ns['_perform_api_call']({'messages': []})
    assert len(events) == 2  # request evidence only; no fabricated response observation
