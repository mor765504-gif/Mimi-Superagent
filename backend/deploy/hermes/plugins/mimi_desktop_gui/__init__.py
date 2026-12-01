"""Hermes native plugin: built-in desktop GUI tool (`desktop_gui`) via Cua Driver >= 0.20.0.

Exposed at the same native tool tier as Shell (`terminal`), Files (`read_file`/`write_file`),
and Browser (`mimi_browser_navigate` / EgoLite) — NEVER packaged as an optional Skill.

Security & Seam-4 boundaries:
- Shares the exact single-truth ContextVar and host runtime binding in
  `deploy.mimi_cli.native_gui_runtime` so Hermes's generated plugin module names never
  create a split context.
- Host binds the active `(environment_id, node_id, session_id, run_id, message_id)` via
  `bind_turn_gui_context(...)`; model arguments can never escalate out of a selected VM
  environment onto the local host desktop.
- Lifecycle hooks `on_session_end` and `agent_loop_stopped` immediately stop that
  session's GUI driver handle and release its per-desktop locks without touching other
  sessions.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import logging
import os
from pathlib import Path
from typing import Any

from deploy.mimi_cli.desktop_window_grant import WindowReadRuntime
from deploy.mimi_cli.native_gui_runtime import (
    TOOLSET_NAME,
    TOOL_NAME,
    TurnGuiContext,
    bind_turn_gui_context,
    clear_host_runtime,
    current_turn_gui_context,
    default_local_host_environment,
    get_active_runtime,
    get_host_runtime_binding,
    set_host_runtime,
)

_LOG = logging.getLogger(__name__)


DESKTOP_GUI_SCHEMA: dict[str, Any] = {
    "name": TOOL_NAME,
    "description": (
        "In a selected read-only window turn, read the approved window with "
        "{\"action\":\"capture\",\"mode\":\"vision\"} or observe; omit app, pid and window_id "
        "because the host already supplies the approved target. Redundant selectors must match exactly. "
        "Such turns allow only capture/observe, with no desktop capture, discovery or input. "
        "Built-in native desktop GUI control via Cua Driver (>=0.20.0), at the same native tier "
        "as Shell, Files, and Browser (never a Skill). Bound to the task's active execution "
        "environment (environment_id/node_id/session_id/window_id) with zero silent host fallback. "
        "Background-first by default (does not steal cursor/focus); escalate to delivery_mode='foreground' "
        "or request_takeover only when the driver verdict requires it. Supports app launch/focus, "
        "AX tree + screenshot capture, click/drag/scroll/type/key/hotkey/menu/set_value, "
        "observation readback, and cooperative stop."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "doctor",
                    "list_apps",
                    "list_windows",
                    "launch_app",
                    "focus_app",
                    "capture",
                    "observe",
                    "click",
                    "double_click",
                    "right_click",
                    "middle_click",
                    "drag",
                    "scroll",
                    "type",
                    "key",
                    "hotkey",
                    "menu",
                    "set_value",
                    "wait",
                    "request_takeover",
                    "resume_takeover",
                    "cancel_takeover",
                    "stop",
                ],
                "description": "Native desktop GUI action to execute in the bound environment.",
            },
            "mode": {
                "type": "string",
                "enum": ["som", "vision", "ax"],
                "description": "Capture mode (som=screenshot+AX overlays, vision=image only, ax=tree only).",
            },
            "app": {"type": "string", "description": "Omit in selected read-only window turns. Otherwise target application name or bundle ID (or 'screen' for full screen)."},
            "name": {"type": "string", "description": "Application display name for launch_app."},
            "bundle_id": {"type": "string", "description": "Application bundle identifier for launch_app (e.g. com.apple.TextEdit)."},
            "urls": {"type": "array", "items": {"type": "string"}, "description": "Optional URLs/files for launch_app."},
            "additional_arguments": {"type": "array", "items": {"type": "string"}, "description": "Optional launch args."},
            "creates_new_application_instance": {"type": "boolean", "description": "Force a new app instance on launch_app."},
            "pid": {"type": "integer", "description": "Exact process ID target; omit in selected read-only window turns."},
            "window_id": {"type": "integer", "description": "Exact native window ID target; omit in selected read-only window turns."},
            "element": {"type": "integer", "description": "1-based SOM/AX element index from the latest capture."},
            "coordinate": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 2,
                "maxItems": 2,
                "description": "Pixel [x, y] coordinate relative to the captured window.",
            },
            "button": {"type": "string", "enum": ["left", "right", "middle"]},
            "modifiers": {"type": "array", "items": {"type": "string"}},
            "from_element": {"type": "integer"},
            "to_element": {"type": "integer"},
            "from_coordinate": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
            "to_coordinate": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
            "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
            "amount": {"type": "integer"},
            "text": {"type": "string"},
            "keys": {"type": "string", "description": "Key or hotkey combo (e.g. 'cmd+s', 'return')."},
            "menu_path": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Menu traversal path, e.g. ['File', 'Save'].",
            },
            "value": {"type": "string", "description": "Target value for set_value or popup menu selection."},
            "seconds": {"type": "number", "description": "Seconds to wait (0..30)."},
            "raise_window": {"type": "boolean", "description": "For focus_app: explicitly raise window (foreground mode)."},
            "delivery_mode": {
                "type": "string",
                "enum": ["background", "foreground"],
                "description": "Default 'background'. Use 'foreground' only when background delivery is unsupported.",
            },
            "bring_to_front": {"type": "boolean", "description": "Valid only with delivery_mode='foreground'."},
            "uses_clipboard": {"type": "boolean", "description": "Declare clipboard usage to acquire exclusive desktop lock."},
            "capture_after": {"type": "boolean", "description": "Take a follow-up capture after a successful action."},
            "refresh": {"type": "boolean", "description": "For observe: refresh AX/capture before returning."},
            "reason": {"type": "string", "description": "Reason for request_takeover or stop."},
            "handoff_id": {"type": "string", "description": "Takeover handoff_id for resume_takeover or cancel_takeover."},
            "user_confirmed": {"type": "boolean", "description": "Explicit user confirmation for resume_takeover."},
            "grant_foreground": {"type": "boolean", "description": "Grant foreground mode upon resume_takeover."},
        },
        "required": ["action"],
    },
}


def _window_tool_result(result: dict[str, Any], action: str) -> dict[str, Any]:
    """Expose approved window content, not host storage/binding or driver diagnostics."""
    if result.get('ok') is not True:
        code = result.get('code')
        if not isinstance(code, str) or code not in {
            'WINDOW_GRANT_ACTION_DENIED', 'WINDOW_GRANT_SCOPE_DENIED',
            'WINDOW_GRANT_CHANGED', 'WINDOW_IDENTITY_CHANGED', 'DESKTOP_AUTHORITY_DENIED',
            'WINDOW_CAPTURE_UNAVAILABLE',
        }:
            code = 'WINDOW_CAPTURE_UNAVAILABLE'
        return dict(ok=False, action=action, status='failed', code=code)
    fields = {
        'mode', 'app', 'pid', 'window_id', 'window_title', 'width', 'height',
        'elements', 'total_elements', 'truncated_elements', 'screenshot_sha256',
        'artifact_id', 'png_bytes_len', 'image_mime_type', 'screen_unchanged', 'png_b64',
    }
    return dict({k: v for k, v in result.items() if k in fields}, ok=True, action=action)


def _format_tool_response(result: dict[str, Any], *, window_bound: bool = False) -> Any:
    """Return multimodal envelope when capture includes inline image, else JSON string."""
    png_b64 = result.get("png_b64")
    if isinstance(png_b64, str) and png_b64:
        mime = result.get("image_mime_type") or ("image/jpeg" if png_b64.startswith("/9j/") else "image/png")
        text_payload = {k: v for k, v in result.items() if k != "png_b64"}
        summary = json.dumps(text_payload, ensure_ascii=False)
        meta = {
            "screenshot_sha256": result.get("screenshot_sha256"),
            "artifact_id": result.get("artifact_id"),
        }
        if not window_bound:
            meta.update(binding=result.get("binding"), screenshot_path=result.get("screenshot_path"))
        return {
            "_multimodal": True,
            "content": [
                {"type": "text", "text": summary},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{png_b64}"}},
            ],
            "text_summary": summary,
            "meta": meta,
        }
    return json.dumps(result, ensure_ascii=False)


def handle_desktop_gui(args: Any, **kwargs: Any) -> Any:
    """Native Hermes tool handler for `desktop_gui`."""
    if os.environ.get("MIMI_DESKTOP_GUI_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return json.dumps({
            "ok": False,
            "status": "failed",
            "code": "DESKTOP_GUI_DISABLED",
            "error": "Mimi native desktop GUI is disabled via MIMI_DESKTOP_GUI_DISABLED.",
        }, ensure_ascii=False)

    arguments = dict(args) if isinstance(args, Mapping) else {}
    action = str(arguments.get("action") or "").strip().lower()
    if not action:
        return json.dumps({
            "ok": False,
            "status": "failed",
            "code": "MISSING_ACTION",
            "error": "Missing required `action`.",
        }, ensure_ascii=False)

    turn = current_turn_gui_context()
    if turn is None:
        _, strict = get_host_runtime_binding()
        if strict:
            return json.dumps({
                "ok": False,
                "action": action,
                "status": "failed",
                "code": "GUI_CONTEXT_UNBOUND",
                "error": "Native desktop GUI requires a host-bound Seam-4 environment context.",
            }, ensure_ascii=False)
        # Standalone CLI mode (e.g. `mimi chat` / A11): explicit local-host environment.
        cli_sid = str(kwargs.get("session_id") or os.environ.get("MIMI_CLI_SESSION_ID") or "cli-local")
        ws = os.environ.get("TERMINAL_CWD") or os.getcwd()
        env = default_local_host_environment(cli_sid, workspace_root=Path(ws))
        runtime = get_active_runtime()
        res = runtime.execute(
            action,
            arguments,
            environment=env,
            session_id=cli_sid,
            run_id=str(kwargs.get("run_id") or "cli-run"),
            message_id=str(kwargs.get("message_id") or "cli-msg"),
        )
        return _format_tool_response(res)

    runtime = turn.runtime or get_active_runtime()
    window_bound = isinstance(runtime, WindowReadRuntime)
    try:
        res = runtime.execute(
            action,
            arguments,
            environment=turn.environment,
            session_id=turn.session_id,
            run_id=turn.run_id,
            message_id=turn.message_id,
            state_revision=turn.state_revision,
            event_sink=turn.event_sink,
        )
    except Exception:
        if not window_bound:
            raise
        res = dict(ok=False)
    if window_bound:
        res = _window_tool_result(res, action)
    return _format_tool_response(res, window_bound=window_bound)


def _stop_from_hook(
    *,
    session_id: str | None = None,
    session_key: str | None = None,
    reason: str = "hook_stop",
    **_kwargs: Any,
) -> None:
    sid = str(session_id or session_key or "").strip()
    if not sid:
        turn = current_turn_gui_context()
        sid = turn.session_id if turn is not None else ""
    if not sid:
        return
    host_rt, _ = get_host_runtime_binding()
    rt = host_rt
    if rt is None:
        return
    try:
        rt.stop_session(sid, reason=reason)
    except Exception:
        _LOG.debug("mimi_desktop_gui hook stop failed for %s", sid, exc_info=True)


def on_session_end(session_id: str | None = None, **kwargs: Any) -> None:
    _stop_from_hook(session_id=session_id, session_key=kwargs.get("session_key"), reason="session_end")


def agent_loop_stopped(
    session_key: str | None = None,
    session_id: str | None = None,
    reason: str = "agent_loop_stopped",
    **kwargs: Any,
) -> None:
    _stop_from_hook(session_id=session_id, session_key=session_key, reason=str(reason or "agent_loop_stopped"))


def register(ctx: Any) -> None:
    """Register `desktop_gui` as a built-in native tool + stop/cleanup hooks on Hermes PluginContext."""
    if callable(getattr(ctx, "register_tool", None)):
        ctx.register_tool(
            name=TOOL_NAME,
            toolset=TOOLSET_NAME,
            schema=DESKTOP_GUI_SCHEMA,
            handler=handle_desktop_gui,
            description=DESKTOP_GUI_SCHEMA["description"],
        )
    if callable(getattr(ctx, "register_hook", None)):
        ctx.register_hook("on_session_end", on_session_end)
        ctx.register_hook("agent_loop_stopped", agent_loop_stopped)


__all__ = [
    "DESKTOP_GUI_SCHEMA",
    "TOOLSET_NAME",
    "TOOL_NAME",
    "TurnGuiContext",
    "agent_loop_stopped",
    "bind_turn_gui_context",
    "clear_host_runtime",
    "current_turn_gui_context",
    "get_active_runtime",
    "handle_desktop_gui",
    "on_session_end",
    "register",
    "set_host_runtime",
]
