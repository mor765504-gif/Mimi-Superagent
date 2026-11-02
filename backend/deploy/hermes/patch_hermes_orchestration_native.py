#!/usr/bin/env python3
"""Add managed native seams to Hermes c07501e. No configuration/ACL changes.

Validate every anchor and compile every output before writing. Reapply verifies
full replacements. Source drift fails closed. No plugin import for legacy calls.
"""
from pathlib import Path
import sys

CHANGES = {
    "tools/delegate_tool.py": [
        ('    credentials_cfg: Optional[Dict[str, Any]] = None,\n) -> str:',
         '    credentials_cfg: Optional[Dict[str, Any]] = None,\n    _mimi_managed=None,  # trusted internal host only; not a tool schema field\n) -> str:'),
        ('    max_children = _get_max_concurrent_children()\n    task_list, err =',
         '    if _mimi_managed is not None and (creds.get("command") or (not creds.get("provider") and getattr(parent_agent, "acp_command", None)) or creds.get("api_mode") in ("copilot_acp", "acp")):\n'
         '        return tool_error("Managed native execution requires a direct model transport")\n'
         '    max_children = _get_max_concurrent_children()\n    task_list, err ='),
        ('    return _run_batch(batch, background)\n',
         '    return _run_batch(batch, background, managed=_mimi_managed)\n'),
    ],
    "tools/delegate_tool_dispatch.py": [
        ('def _run_batch(batch: _Batch, background: bool) -> str:',
         'def _run_batch(batch: _Batch, background: bool, *, managed=None) -> str:'),
        ('    if background:\n        return _dispatch_background(batch)',
         '    # assisthub-managed-native-v1: managed admission never falls back inline.\n'
         '    if managed is not None:\n        return managed.dispatch(batch)\n'
         '    if background:\n        return _dispatch_background(batch)'),
        ('        runner=lambda: _execute_and_aggregate(unit, honor_parent_interrupt=False),',
         '        runner=lambda: (unit._mimi_managed.run(unit, _execute_and_aggregate)\n'
         '                        if getattr(unit, "_mimi_managed", None) is not None\n'
         '                        else _execute_and_aggregate(unit, honor_parent_interrupt=False)),')
    ],
    "tools/delegate_tool_child_run.py": [
        ('        if callable(close):\n            close()\n',
         '        if callable(close):\n            close()\n            child._mimi_native_closed = True\n'),
        ('    if hasattr(parent_agent, "_active_children"):\n        _with_children_lock(parent_agent, "append", child)',
         '    # assisthub-managed-native-v1: retain descendants beyond registry detach.\n'
         '    ticket = getattr(parent_agent, "_mimi_native_ticket", None)\n'
         '    if ticket is not None:\n        ticket.track_child(child)\n'
         '    if hasattr(parent_agent, "_active_children"):\n        _with_children_lock(parent_agent, "append", child)'),
        ('        if close_deferred:\n            _defer_close_after_timeout(child, future)',
         '        if close_deferred:\n            child._mimi_native_pending_future = future\n'
         '            _defer_close_after_timeout(child, future)'),
        ('                runtime.unregister_subagent({"child_session_id": child_session_id})',
         '                runtime.unregister_subagent({"child_session_id": child_session_id})\n'
         '        # Mark after native cleanup; a deferred future remains separately tracked.\n'
         '        child._mimi_native_cleaned = True'),
    ],
}


def patch(root):
    prepared = {}
    for relative, changes in CHANGES.items():
        path = Path(root) / relative
        original = text = path.read_text()
        for old, new in changes:
            if new in text:
                if text.count(new) != 1:
                    raise ValueError(f"ambiguous applied seam: {relative}")
                continue
            if text.count(old) != 1:
                raise ValueError(f"source drift: {relative}: {old[:80]}")
            text = text.replace(old, new, 1)
        compile(text, str(path), "exec")
        if original != text:
            prepared[path] = text
    for path, text in prepared.items():
        path.write_text(text)
    return [str(path) for path in prepared]


if __name__ == "__main__":
    print("\n".join(patch(sys.argv[1])))
