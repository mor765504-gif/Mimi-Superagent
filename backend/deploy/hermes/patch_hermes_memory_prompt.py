#!/usr/bin/env python3
"""Refresh Mimi's memory before each full Hermes request (no runtime edits here).

Apply to an authorized Hermes checkout with this script and its source-root path.
All anchors and Python syntax are checked before writing; repeats verify payloads.
"""
from pathlib import Path
import sys

MARK = '# assisthub-mimi-memory-prompt-v1'
TURN_OLD = '    active_system_prompt = agent._cached_system_prompt\n'
TURN_NEW = '''    # assisthub-mimi-memory-prompt-v1: preserve the caller's prompt override.
    agent._mimi_memory_system_message = system_message
    active_system_prompt = agent._cached_system_prompt
'''
REQUEST_OLD = '    effective_system = active_system_prompt or ""\n'
REQUEST_NEW = '''    # assisthub-mimi-memory-prompt-v1: a session cache cannot authorize memory reads.
    _memory_manager = getattr(agent, "_memory_manager", None)
    if _memory_manager is not None and _memory_manager.get_provider("mimi_memory") is not None:
        # Clear both caches before rebuilding. A failed build must never send the
        # previous session block. Mimi validates every read scope in its accessor.
        agent._cached_system_prompt = None
        agent._cached_system_prompt_static = None
        active_system_prompt = agent._build_system_prompt(
            getattr(agent, "_mimi_memory_system_message", None)
        )
        agent._cached_system_prompt = active_system_prompt
    effective_system = active_system_prompt or ""
'''


def patched_source(source: str) -> str:
    edits = ((TURN_OLD, TURN_NEW), (REQUEST_OLD, REQUEST_NEW))
    if MARK in source:
        if any(source.count(new) != 1 for _, new in edits) or source.count(MARK) != 2:
            raise ValueError('incomplete or changed memory prompt patch; no files changed')
    else:
        for old, new in edits:
            if source.count(old) != 1:
                raise ValueError('memory prompt anchor not found exactly once; no files changed')
            source = source.replace(old, new, 1)
    compile(source, 'agent/turn_context.py', 'exec')
    return source


def main(root: Path) -> None:
    path = root / 'agent/turn_context.py'
    original = path.read_text(encoding='utf-8')
    updated = patched_source(original)
    if updated != original:
        path.write_text(updated, encoding='utf-8')
        print('patched: agent/turn_context.py')
    else:
        print('already patched: agent/turn_context.py')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('usage: patch_hermes_memory_prompt.py HERMES_SOURCE_ROOT')
        main(Path(sys.argv[1]).expanduser())
    except (OSError, ValueError, SyntaxError) as exc:
        sys.exit(str(exc))
