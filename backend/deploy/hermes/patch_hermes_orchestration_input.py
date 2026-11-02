"""Version-checked additive native input seams for Hermes c07501ec."""
from pathlib import Path
import argparse


EDITS = {
 'agent/turn_request_assembly.py': [(
    '    # Build the request-local cache sections LAST, after every transcript mutation;',
    '    # mimi-input-v1: retain pending requirements after context selection.\n'
    '    _mimi_input = getattr(agent, "_mimi_input_bridge", None)\n'
    '    if _mimi_input is not None:\n'
    '        _mimi_input.prepare_request(agent, api_messages)\n\n'
    '    # Build the request-local cache sections LAST, after every transcript mutation;')],
 'agent/turn_api_call.py': [(
    '    def _perform_api_call(next_api_kwargs):\n',
    '    # mimi-input-v1: observe only the payload actually passed through middleware.\n'
    '    def _perform_api_call(next_api_kwargs):\n'), (
    '        if _use_streaming:\n            return agent._interruptible_streaming_api_call(',
    '        _mimi_input = getattr(agent, "_mimi_input_bridge", None)\n'
    '        _mimi_trace = _mimi_input.final_request(agent, next_api_kwargs) if _mimi_input is not None else None\n'
    '        def _mimi_observed(value):\n'
    '            if _mimi_input is not None:\n'
    '                _mimi_input.observe_response(agent, _mimi_trace, value)\n'
    '            return value\n'
    '        if _use_streaming:\n            return _mimi_observed(agent._interruptible_streaming_api_call('), (
    '                next_api_kwargs, on_first_delta=_stop_spinner\n            )',
    '                next_api_kwargs, on_first_delta=_stop_spinner\n            ))'), (
    '        return relay_llm.execute(\n', '        return _mimi_observed(relay_llm.execute(\n'), (
    '            defer_logical_completion=True,\n        )',
    '            defer_logical_completion=True,\n        ))')],
 'agent/tool_executor.py': [(
    '    return _run_with_activity_heartbeat(agent, ref.name, lambda: execute(ref.args))',
    '    # mimi-input-v1: final check after authorization and start-order waits.\n'
    '    def _mimi_execute():\n'
    '        _mimi_input = getattr(agent, "_mimi_input_bridge", None)\n'
    '        if _mimi_input is not None and not _mimi_input.tool_allowed(agent):\n'
    '            state.blocked = True\n'
    '            return _blocked_tool_result(agent, ref, block_message="Task input changed; prepare a new request before tools.",\n'
    '                block_error_type="stale_managed_basis", guardrail_decision=None)\n'
    '        return execute(ref.args)\n'
    '    return _run_with_activity_heartbeat(agent, ref.name, _mimi_execute)')],
 'tools/delegate_tool_registry.py': [(
    '    closing its replacement."""\n    with _active_subagents_lock:',
    '    closing its replacement."""\n'
    '    # mimi-input-v1: close the managed inbox outside the native registry lock.\n'
    '    _mimi_input = getattr(agent, "_mimi_input_bridge", None)\n'
    '    if _mimi_input is not None:\n'
    '        _mimi_input.close_child(agent)\n'
    '    with _active_subagents_lock:')],
}


def patch(source, path):
    edits = EDITS[path]
    if 'mimi-input-v1:' in source:
        if not all(new in source for _, new in edits):
            raise ValueError('partial input patch: ' + path)
        return source
    for old, new in edits:
        if source.count(old) != 1:
            raise ValueError('unsupported Hermes seam: ' + path)
        source = source.replace(old, new, 1)
    compile(source, path, 'exec')
    return source


def apply_patch(root):
    root = Path(root)
    updates = [(root / path, patch((root / path).read_text(), path)) for path in EDITS]
    changed = False
    for path, source in updates:
        if path.read_text() != source:
            path.write_text(source)
            changed = True
    return changed


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    apply_patch(parser.parse_args().root)
