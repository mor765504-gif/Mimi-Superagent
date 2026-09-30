#!/usr/bin/env python3
"""Patch Hermes 0.21.4 model delegation with a trusted child toolset allowlist.

Usage (as hermes): python3 patch_hermes_delegation.py ~/.hermes/hermes-agent
All anchors and resulting Python are checked before writing any file. Re-running
verifies each replacement, rather than trusting a marker alone. No config edits,
model calls, MCP discovery, service operations or network access are performed.
"""
from pathlib import Path
import sys

MARK = "# assisthub-delegation-allowlist-v1"

CONFIG_SIG = 'def _load_config() -> dict:\n'
CONFIG_NEW_SIG = 'def _load_config(*, strict: bool = False) -> dict:\n'
CONFIG_ANCHOR = '    if os.environ.get("HERMES_IGNORE_USER_CONFIG") != "1":\n'
CONFIG_STRICT = '''    # assisthub-delegation-allowlist-v1: spawns must not use a stale fallback on parse errors.
    if strict:
        try:
            if os.environ.get("HERMES_IGNORE_USER_CONFIG") == "1":
                from cli import CLI_CONFIG
                full_cfg = CLI_CONFIG
            else:
                # The shared loader may swallow YAML errors. Validate the on-disk
                # profile first, without changing it or losing merged defaults.
                from hermes_constants import get_hermes_home
                import yaml
                path = get_hermes_home() / "config.yaml"
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
                if raw is not None and not isinstance(raw, dict):
                    raise ValueError("config root must be a mapping")
                raw_section = (raw or {}).get("delegation")
                if raw_section is not None and not isinstance(raw_section, dict):
                    raise ValueError("delegation must be a mapping")
                from hermes_cli.config import load_config_readonly
                full_cfg = load_config_readonly()
                if isinstance(raw_section, dict) and "child_toolsets" in raw_section:
                    # Even a loader that falls back to defaults cannot drop this policy.
                    section = full_cfg.get("delegation")
                    if (not isinstance(section, dict) or "child_toolsets" not in section
                            or section["child_toolsets"] != raw_section["child_toolsets"]):
                        raise ValueError("child_toolsets policy lost during config loading")
            section = full_cfg.get("delegation")
            if section is None:
                return {}
            if not isinstance(section, dict):
                raise ValueError("delegation must be a mapping")
            return section
        except Exception as exc:
            raise ValueError(
                "delegation.child_toolsets: config parsing failed; child creation refused "
                f"({type(exc).__name__})"
            ) from exc
''' + CONFIG_ANCHOR

RESOLVER_SIG = '''def _resolve_child_toolsets(
    parent_agent, toolsets: Optional[List[str]], effective_role: str
) -> tuple[List[str], List[str]]:
'''
RESOLVER_NEW_SIG = '''def _resolve_child_toolsets_legacy(
    parent_agent, toolsets: Optional[List[str]], effective_role: str, *, inherit_mcp: bool = True
) -> tuple[List[str], List[str]]:
'''
# Keep the exact deployed v1 payload so upgrades verify its full contents.
POLICY_HELPERS_V1 = '''

# assisthub-delegation-allowlist-v1

def _configured_child_toolsets(cfg: dict) -> Optional[List[str]]:
    """Absent means legacy inheritance; null/empty/malformed never mean inherit."""
    if "child_toolsets" not in cfg:
        return None
    value = cfg["child_toolsets"]
    if not isinstance(value, list) or not value or any(
        not isinstance(name, str) or not name.strip() or name != name.strip() for name in value
    ):
        raise ValueError("delegation.child_toolsets must be a non-empty list of toolset names; child creation refused")
    return list(dict.fromkeys(value))


def _resolve_child_toolsets(
    parent_agent, toolsets: Optional[List[str]], effective_role: str, *, delegation_cfg: Optional[dict] = None
) -> tuple[List[str], List[str]]:
    from tools.delegate_tool import _load_config
    try:
        allowlist = _configured_child_toolsets(
            _load_config(strict=True) if delegation_cfg is None else delegation_cfg
        )
        if allowlist is None:
            return _resolve_child_toolsets_legacy(parent_agent, toolsets, effective_role)
        if parent_agent is None or (
            getattr(parent_agent, "enabled_toolsets", None) is None
            and not hasattr(parent_agent, "valid_tool_names")
        ):
            raise ValueError("parent tool scope is unavailable")
        requested = allowlist if toolsets is None else [name for name in allowlist if name in toolsets]
        if not requested:
            raise ValueError("empty allowlist intersection")
        # Reuse Hermes' composite-expanded intersection, with MCP augmentation off.
        enabled, disabled = _resolve_child_toolsets_legacy(
            parent_agent, requested, effective_role, inherit_mcp=False
        )
        # Orchestrator role grants must also stay inside the trusted allowlist.
        enabled = [name for name in enabled if name in requested]
        if not enabled:
            raise ValueError("empty allowlist intersection")
        if hasattr(parent_agent, "valid_tool_names"):
            resolved_names = {name for ts in enabled for name in resolve_toolset(ts)}
            if not resolved_names.intersection(parent_agent.valid_tool_names):
                raise ValueError("empty intersection with parent's available tool table")
        return enabled, disabled
    except Exception as exc:
        raise ValueError(
            "delegation.child_toolsets: toolset resolution failed; child creation refused "
            f"({type(exc).__name__}: {exc})"
        ) from exc


def _assert_child_tool_scope(child, parent_agent, enabled: List[str]) -> None:
    """Check the constructed schema too: native/platform/MCP additions must fail closed."""
    try:
        allowed_names = {name for ts in enabled for name in resolve_toolset(ts)}
        if not allowed_names:
            raise ValueError("allowlist resolved to no tools")
        actual_toolsets = child.enabled_toolsets
        if actual_toolsets is None or not set(actual_toolsets).issubset(enabled):
            raise ValueError("child toolsets exceed allowlist")
        actual_names = set(child.valid_tool_names)
        schema_names = {tool["function"]["name"] for tool in child.tools}
        if not actual_names or schema_names != actual_names:
            raise ValueError("child tool table is empty or inconsistent")
        if not actual_names.issubset(allowed_names):
            raise ValueError("child tool table exceeds allowlist")
        if not actual_names.issubset(set(parent_agent.valid_tool_names)):
            raise ValueError("child tool table exceeds parent's available tools")
    except Exception as exc:
        raise ValueError(
            "delegation.child_toolsets: constructed tool table rejected; child creation refused "
            f"({type(exc).__name__}: {exc})"
        ) from exc
'''

LAZY_SCOPE_HELPER = '''

# assisthub-delegation-lazy-scope-v2
def _effective_session_tool_names(agent) -> set:
    """Direct names plus the SAME scoped deferred names native tool_call may invoke.

    A model-visible lazy table is not the permission table. Never infer authority
    from all registered tools or query the all-tools (enabled=None) scope here.
    """
    names = set(agent.valid_tool_names)
    bridge = {"tool_search", "tool_describe", "tool_call"}
    if not names.intersection(bridge):
        return names
    if not bridge.issubset(names):
        raise ValueError("incomplete native tool-search bridge")
    schema_names = {tool["function"]["name"] for tool in agent.tools}
    if schema_names != names:
        raise ValueError("inconsistent native tool-search table")
    enabled = getattr(agent, "enabled_toolsets", None)
    if not isinstance(enabled, (list, tuple, set)) or not enabled or any(
        not isinstance(name, str) or not name.strip() for name in enabled
    ):
        raise ValueError("explicit session tool scope is unavailable for lazy tools")
    from agent.tool_executor import _tool_search_scoped_names
    import model_tools
    # Native scope lookup can update the process-wide last-resolved display table.
    # Preserve it just as Hermes' child-construction wrapper does.
    saved = list(model_tools._last_resolved_tool_names)
    try:
        deferred = set(_tool_search_scoped_names(agent))
    finally:
        model_tools._last_resolved_tool_names = saved
    if not deferred:
        raise ValueError("empty native deferred session scope")
    return (names - bridge) | deferred
'''

POLICY_HELPERS = POLICY_HELPERS_V1.replace(
    "resolved_names.intersection(parent_agent.valid_tool_names)",
    "resolved_names.intersection(_effective_session_tool_names(parent_agent))",
).replace(
    '        if not actual_names.issubset(allowed_names):\n',
    '        actual_names = _effective_session_tool_names(child)\n'
    '        if not actual_names or not actual_names.issubset(allowed_names):\n',
).replace(
    'set(parent_agent.valid_tool_names)', '_effective_session_tool_names(parent_agent)',
) + LAZY_SCOPE_HELPER

IMPORT_OLD = '    DELEGATE_BLOCKED_TOOLS, _expand_parent_toolsets, _resolve_child_toolsets, _strip_blocked_tools,\n'
IMPORT_NEW = '    DELEGATE_BLOCKED_TOOLS, _assert_child_tool_scope, _configured_child_toolsets, _expand_parent_toolsets, _resolve_child_toolsets, _strip_blocked_tools,\n'
BUILD_CFG_OLD = '    delegation_cfg = _load_config()\n    child_toolsets, child_disabled_toolsets = _resolve_child_toolsets(parent_agent, toolsets, effective_role)\n'
BUILD_CFG_NEW = '''    delegation_cfg = _load_config(strict=True)  # assisthub-delegation-allowlist-v1
    child_allowlist = _configured_child_toolsets(delegation_cfg)
    child_toolsets, child_disabled_toolsets = _resolve_child_toolsets(
        parent_agent, toolsets, effective_role, delegation_cfg=delegation_cfg
    )
'''
CHECK_ANCHOR = '''                iteration_budget=None,  # fresh budget per subagent
            )
        except BaseException:
'''
CHECK_NEW = '''                iteration_budget=None,  # fresh budget per subagent
            )
            if child_allowlist is not None:
                try:
                    _assert_child_tool_scope(child, parent_agent, child_toolsets)
                except Exception:
                    with _quiet("Rejected child close failed", exc_info=True):
                        child.close()
                    raise
        except BaseException:
'''
CHILD_ANCHOR = '    children = []\n    for i, t in enumerate(task_list):\n'
CHILD_NEW = '''    try:
        scope_cfg = _load_config(strict=True)
        configured_toolsets = _configured_child_toolsets(scope_cfg)
        if configured_toolsets is not None:
            # Preflight the whole batch before constructing even its first child.
            _resolve_child_toolsets(parent_agent, configured_toolsets, "leaf", delegation_cfg=scope_cfg)
    except Exception as exc:
        return [], f"delegation.child_toolsets: preflight failed; child creation refused ({exc})"
    children = []
    for i, t in enumerate(task_list):
'''
SPAWN_PREFLIGHT_OLD = '    depth = getattr(parent_agent, "_delegate_depth", 0)\n    max_spawn = _get_max_spawn_depth()\n'
SPAWN_PREFLIGHT_NEW = '''    try:
        cfg = _load_config(strict=True)
        _configured_child_toolsets(cfg)
    except ValueError as exc:
        return tool_error(str(exc))
    depth = getattr(parent_agent, "_delegate_depth", 0)
    max_spawn = _get_max_spawn_depth()
'''
SPAWN_CFG_OLD = '    cfg = _load_config()\n    default_max_iter = cfg.get("max_iterations", DEFAULT_MAX_ITERATIONS)\n'
SPAWN_CFG_NEW = '    default_max_iter = cfg.get("max_iterations", DEFAULT_MAX_ITERATIONS)\n'

EDITS = {
    "tools/delegate_tool_config.py": [(CONFIG_SIG, CONFIG_NEW_SIG), (CONFIG_ANCHOR, CONFIG_STRICT)],
    "tools/delegate_tool_toolsets.py": [
        (RESOLVER_SIG, RESOLVER_NEW_SIG),
        ('        if _get_inherit_mcp_toolsets():\n', '        if inherit_mcp and _get_inherit_mcp_toolsets():\n'),
        ('    return child_toolsets, child_disabled_toolsets\n', '    return child_toolsets, child_disabled_toolsets\n' + POLICY_HELPERS),
    ],
    "tools/delegate_tool.py": [
        (IMPORT_OLD, IMPORT_NEW), (BUILD_CFG_OLD, BUILD_CFG_NEW), (CHECK_ANCHOR, CHECK_NEW),
        (CHILD_ANCHOR, CHILD_NEW),
        ('                toolsets=None,  # always inherit the parent\'s toolsets\n',
         '                toolsets=configured_toolsets,  # trusted config; None retains legacy inheritance\n'),
        (SPAWN_PREFLIGHT_OLD, SPAWN_PREFLIGHT_NEW), (SPAWN_CFG_OLD, SPAWN_CFG_NEW),
    ],
}


def main(root: Path) -> None:
    planned = {}
    for rel, edits in EDITS.items():
        path = root / rel
        source = path.read_text(encoding="utf-8")
        if MARK in source:
            upgraded = False
            if rel == "tools/delegate_tool_toolsets.py" and source.count(POLICY_HELPERS_V1) == 1:
                source = source.replace(POLICY_HELPERS_V1, POLICY_HELPERS, 1)
                upgraded = True
            # A partial patch or upstream edit must not silently pass as idempotent.
            for _, new in edits:
                if source.count(new) != 1:
                    raise ValueError(f"incomplete or changed patch in {rel}; no files changed")
            compile(source, str(path), "exec")
            if upgraded:
                planned[path] = source
            else:
                print("already patched:", rel)
            continue
        for old, new in edits:
            if source.count(old) != 1:
                raise ValueError(f"anchor not found exactly once in {rel}; no files changed")
            source = source.replace(old, new, 1)
        compile(source, str(path), "exec")
        planned[path] = source
    for path, source in planned.items():
        path.write_text(source, encoding="utf-8")
        print("patched:", path.relative_to(root))


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("usage: patch_hermes_delegation.py HERMES_SOURCE_ROOT")
        main(Path(sys.argv[1]).expanduser())
    except (OSError, ValueError, SyntaxError) as exc:
        sys.exit(str(exc))
