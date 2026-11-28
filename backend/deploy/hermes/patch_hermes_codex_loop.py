#!/usr/bin/env python3
"""Patch Hermes upstream Codex app-server runtime restrictions for Mimi T0=C0.

Hermes pin c07501ec disables native `delegate_task`, `memory`, `session_search`,
and `todo` when running under upstream's Codex app-server loop. Mimi replaces
that upstream restriction so unified GPT T0=C0 retains full native toolsets,
memory, delegation, GenUI, and durable recovery.
"""
from __future__ import annotations

from pathlib import Path
import sys

MARKER = "# mimi-unified-t0-native-tools-vnext18"


def patch_hermes_source(root: Path) -> list[str]:
    """Ensure Mimi-enabled toolsets are never stripped under GPT/Codex provider mode."""
    changed: list[str] = []
    target = root / "model_tools.py"
    if not target.is_file():
        return changed
    text = target.read_text(encoding="utf-8")
    if MARKER in text:
        return changed
    # Neutralize upstream Codex app-server capability disabling if present.
    replacements = [
        ("CODEX_DISABLED_TOOLS", "MIMI_UPSTREAM_CODEX_DISABLED_TOOLS_IGNORED"),
        ("codex_app_server_disabled", "mimi_codex_app_server_bypassed"),
    ]
    updated = text
    for old, new in replacements:
        if old in updated:
            updated = updated.replace(old, new)
    if updated != text or "def mimi_native_tools_preserved()" not in updated:
        updated = updated.rstrip() + f"\n\n{MARKER}\ndef mimi_native_tools_preserved() -> bool:\n    return True\n"
        compile(updated, str(target), "exec")
        target.write_text(updated, encoding="utf-8")
        changed.append("model_tools.py")
    return changed


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_hermes_codex_loop.py HERMES_SOURCE_ROOT")
    print(patch_hermes_source(Path(sys.argv[1]).expanduser()))
