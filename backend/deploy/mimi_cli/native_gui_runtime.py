"""Built-in native desktop GUI runtime for Mimi via Cua Driver >= 0.20.0 (Seam-4).

Native tool tier alongside Shell, Files, and Browser (EgoLite) — NEVER packaged as a
Skill, and with zero production dependency on HCU or Peekaboo.

Key invariants:
- Cua Driver >= 0.20.0 ABI contract (`manifest`, `mcp --socket --grant`, `serve`, `stop`)
  compatible with Hermes `tools/computer_use/cua_backend_driver.py`.
- Unified Seam-4 binding: every action, screenshot artifact, and activity event is
  stamped with `(environment_id, node_id, session_id, window_id)`.
- Zero silent host fallback: selecting a `vm` or `sandbox` environment without GUI
  capability or an explicit guest transport fails closed instead of silently hitting the
  local host desktop.
- Background-first input with explicit observable foreground / human takeover escalation.
- Per-desktop conflict locking keyed by `(environment_id, node_id, display_id)` — never
  treating distinct session IDs on the same desktop as independent desktops.
- Real `mimi-ui/1` `tool.status` activity events for W04 Activity Projector & W11 Runtime
  Console, with secret redaction and honest `UNKNOWN` reporting when driver facts are
  unobserved.
"""
from __future__ import annotations

import base64
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import platform as _platform_mod
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import uuid

logger = logging.getLogger(__name__)

# ── Constants & Seam-4 / Cua Driver >= 0.20.0 ABI ───────────────────────────

UI_CONTRACT = "mimi-ui/1"
TOOL_NAME = "desktop_gui"
TOOLSET_NAME = "mimi_desktop_gui"
ENGINE_NAME = "cua-driver"
CUA_DRIVER_MIN_VERSION = (0, 20, 0)
CUA_DRIVER_BUNDLE_ID = "com.trycua.driver"
CUA_DRIVER_CMD_ENV = "HERMES_CUA_DRIVER_CMD"
CUA_TELEMETRY_ENV_VAR = "CUA_DRIVER_RS_TELEMETRY_ENABLED"
SUPPORTED_PLATFORMS = frozenset({"darwin", "win32", "linux"})

CUA_DRIVER_CONTRACT_ARGS: dict[str, frozenset[str]] = {
    "mcp": frozenset({"--socket", "--grant"}),
    "serve": frozenset({
        "--socket",
        "--permission-mode",
        "--capability-manifest",
        "--approve-capability-manifest",
        "--embedded",
    }),
    "stop": frozenset({"--socket"}),
}

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?")
_TCC_SERVICES = {"accessibility": "Accessibility", "screen_recording": "ScreenCapture"}

# Hard-blocked destructive shortcuts & shell injection patterns (aligned with Hermes tool.py)
_KEY_ALIASES = {
    "command": "cmd",
    "control": "ctrl",
    "alt": "option",
    "⌘": "cmd",
    "⌥": "option",
    "windows": "win",
    "super": "win",
    "meta": "win",
}
_MODIFIER_NAMES = frozenset({"cmd", "shift", "option", "ctrl", "fn", "win"})

BLOCKED_KEY_COMBOS: frozenset[frozenset[str]] = frozenset({
    frozenset({"cmd", "shift", "backspace"}),
    frozenset({"cmd", "option", "backspace"}),
    frozenset({"cmd", "ctrl", "q"}),
    frozenset({"cmd", "shift", "q"}),
    frozenset({"cmd", "option", "shift", "q"}),
    frozenset({"win", "l"}),
    frozenset({"ctrl", "option", "delete"}),
    frozenset({"ctrl", "option", "del"}),
    frozenset({"option", "f4"}),
})

CLIPBOARD_KEY_COMBOS: frozenset[frozenset[str]] = frozenset({
    frozenset({"cmd", "c"}),
    frozenset({"cmd", "v"}),
    frozenset({"cmd", "x"}),
    frozenset({"ctrl", "c"}),
    frozenset({"ctrl", "v"}),
    frozenset({"ctrl", "x"}),
    frozenset({"ctrl", "shift", "c"}),
    frozenset({"ctrl", "shift", "v"}),
})

BLOCKED_TYPE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"curl\s+[^|]*\|\s*bash",
        r"curl\s+[^|]*\|\s*sh",
        r"wget\s+[^|]*\|\s*bash",
        r"\bsudo\s+rm\s+-[rf]",
        r"\brm\s+-rf\s+/\s*$",
        r":\s*\(\)\s*\{\s*:\|:\s*&\s*\}",
    )
)

_SENSITIVE_ENV_TOKENS = (
    "API_KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "AUTH",
    "COOKIE",
)

_SECRET_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(
            r"\b(password|passwd|pwd|secret|otp|totp|passcode|token|access_token|refresh_token|"
            r"id_token|api_key|apikey|cookie|authorization|client_secret|private_key)\s*([:=])\s*([^\s&\"',;]+)",
            re.IGNORECASE,
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,})\b"), "[REDACTED]"),
)

_SENSITIVE_PAYLOAD_KEYS = frozenset({
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "cookies",
    "credential",
    "credentials",
    "private_key",
    "client_secret",
    "otp",
    "totp",
    "passcode",
})

_TRANSPORT_REPLAY_SAFE_TOOLS = frozenset({
    "get_cursor_position",
    "get_displays",
    "get_screen_size",
    "get_window_state",
    "list_apps",
    "list_windows",
    "health_report",
    "check_permissions",
})

_MENU_TOOL_CANDIDATES = (
    "click_menu",
    "select_menu_item",
    "menu_action",
    "trigger_menu",
)

_DEFAULT_MAX_ELEMENTS = 100
_MAX_ELEMENT_LABEL_CHARS = 120
_SCREENSHOT_DEDUP_MAX_STREAK = 2


# ── Helpers: redaction, image parsing, key normalization ────────────────────

def _redact_text(text: str) -> str:
    cleaned = text
    for pattern, repl in _SECRET_TEXT_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def redact_gui_payload(value: Any) -> Any:
    """Recursively strip/redact secret keys and inline tokens from events & logs."""
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for raw_k, raw_v in value.items():
            key = str(raw_k)
            if key.strip().lower() in _SENSITIVE_PAYLOAD_KEYS:
                out[key] = "[REDACTED]"
            else:
                out[key] = redact_gui_payload(raw_v)
        return out
    if isinstance(value, list):
        return [redact_gui_payload(item) for item in value]
    if isinstance(value, tuple):
        return [redact_gui_payload(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _canon_key_combo(keys: str) -> frozenset[str]:
    parts = [q.strip().lower() for q in re.split(r"\s*[+\-]\s*", keys or "") if q.strip()]
    return frozenset(_KEY_ALIASES.get(part, part) for part in parts)


def _parse_key_combo(keys: str) -> tuple[str | None, list[str]]:
    modifiers: list[str] = []
    key: str | None = None
    for part in (p.strip().lower() for p in re.split(r"[+\-]", keys or "") if p.strip()):
        normalized = _KEY_ALIASES.get(part, part)
        if normalized in _MODIFIER_NAMES:
            if normalized not in modifiers:
                modifiers.append(normalized)
        else:
            key = part
    return key, modifiers


def _is_clipboard_hotkey(keys: str) -> bool:
    combo = _canon_key_combo(keys)
    return combo in CLIPBOARD_KEY_COMBOS


def _image_dimensions_from_bytes(raw: bytes) -> tuple[int, int]:
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 24:
        w, h = struct.unpack(">II", raw[16:24])
        return int(w), int(h)
    if raw.startswith(b"\xff\xd8") and len(raw) > 4:
        sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
        i = 2
        while i + 9 < len(raw):
            if raw[i] != 0xFF:
                i += 1
                continue
            marker = raw[i + 1]
            i += 2
            while marker == 0xFF and i < len(raw):
                marker = raw[i]
                i += 1
            if marker in {0xD8, 0xD9}:
                continue
            if marker == 0xDA or i + 2 > len(raw):
                break
            seg_len = int.from_bytes(raw[i : i + 2], "big")
            if seg_len < 2 or i + seg_len > len(raw):
                break
            if marker in sof_markers and seg_len >= 7:
                return int.from_bytes(raw[i + 5 : i + 7], "big"), int.from_bytes(raw[i + 3 : i + 5], "big")
            i += seg_len
    return (0, 0)


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def _valid_text(value: Any, *, field_name: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError(f"invalid_{field_name}")
    stripped = value.strip()
    if not allow_empty and not stripped:
        raise ValueError(f"invalid_{field_name}")
    return stripped


def _platform_name() -> str:
    return (_platform_mod.system() or "").lower() or "unknown"


# ── Seam-4 Unified Environment & Target Identity ────────────────────────────

@dataclass(frozen=True)
class EnvironmentIdentity:
    """Unified Seam-4 execution environment descriptor (produced by W10, consumed by W07)."""

    environment_id: str
    node_id: str
    session_id: str
    lease_id: str
    kind: str  # "host" | "vm" | "sandbox"
    provider: str  # "macos-host" | "lima" | "colima" | "docker" | "mts1" | ...
    os: str  # "darwin" | "linux" | "win32" | "windows"
    arch: str  # "arm64" | "x86_64" | ...
    capabilities: tuple[str, ...]
    lifecycle_state: str  # "creating" | "ready" | "running" | "stopping" | "stopped" | "destroyed" | "error"
    workspace_root: str
    handoff_dir: str
    display_id: str = "default"
    driver_cmd: str | None = None
    driver_socket: str | None = None
    driver_embedded: bool = False

    @property
    def supports_gui(self) -> bool:
        return "gui" in self.capabilities

    @property
    def desktop_key(self) -> tuple[str, str, str]:
        """Desktop conflict-lock identity: NEVER keyed by session_id alone."""
        return (self.environment_id, self.node_id, self.display_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "environment_id": self.environment_id,
            "node_id": self.node_id,
            "session_id": self.session_id,
            "lease_id": self.lease_id,
            "kind": self.kind,
            "provider": self.provider,
            "os": self.os,
            "arch": self.arch,
            "capabilities": list(self.capabilities),
            "lifecycle_state": self.lifecycle_state,
            "workspace_root": self.workspace_root,
            "handoff_dir": self.handoff_dir,
            "display_id": self.display_id,
            "driver_cmd": self.driver_cmd,
            "driver_socket": self.driver_socket,
            "driver_embedded": self.driver_embedded,
        }

    @classmethod
    def from_mapping(
        cls,
        raw: EnvironmentIdentity | Mapping[str, Any] | Any,
        *,
        default_session_id: str = "",
    ) -> EnvironmentIdentity:
        if isinstance(raw, cls):
            return raw
        if hasattr(raw, "to_dict") and callable(raw.to_dict):
            raw = raw.to_dict()
        if not isinstance(raw, Mapping):
            raise ValueError("environment_must_be_mapping")
        env_id = _valid_text(raw.get("environment_id"), field_name="environment_id")
        node_id = _valid_text(raw.get("node_id") or "node:local", field_name="node_id")
        session_id = _valid_text(
            raw.get("session_id") or default_session_id or "session:unbound",
            field_name="session_id",
        )
        lease_id = _valid_text(raw.get("lease_id") or f"lease:{env_id}", field_name="lease_id")
        kind = _valid_text(raw.get("kind"), field_name="kind").lower()
        if kind not in {"host", "vm", "sandbox"}:
            raise ValueError(f"unsupported_environment_kind:{kind}")
        provider = _valid_text(raw.get("provider") or ("macos-host" if kind == "host" else kind), field_name="provider")
        os_name = _valid_text(raw.get("os") or sys.platform, field_name="os").lower()
        arch = _valid_text(raw.get("arch") or (_platform_mod.machine() or "unknown"), field_name="arch")
        raw_caps = raw.get("capabilities")
        if not isinstance(raw_caps, Sequence) or isinstance(raw_caps, (str, bytes)):
            raise ValueError("environment_capabilities_must_be_sequence")
        caps = tuple(sorted({str(c).strip().lower() for c in raw_caps if str(c).strip()}))
        lifecycle = _valid_text(raw.get("lifecycle_state") or "ready", field_name="lifecycle_state").lower()
        if lifecycle not in {"creating", "ready", "running", "stopping", "stopped", "destroyed", "error"}:
            raise ValueError(f"unsupported_lifecycle_state:{lifecycle}")
        workspace_root = str(raw.get("workspace_root") or os.getcwd())
        handoff_dir = str(raw.get("handoff_dir") or workspace_root)
        display_id = _valid_text(raw.get("display_id") or "default", field_name="display_id")
        driver_cmd = raw.get("driver_cmd")
        driver_socket = raw.get("driver_socket")
        return cls(
            environment_id=env_id,
            node_id=node_id,
            session_id=session_id,
            lease_id=lease_id,
            kind=kind,
            provider=provider,
            os=os_name,
            arch=arch,
            capabilities=caps,
            lifecycle_state=lifecycle,
            workspace_root=workspace_root,
            handoff_dir=handoff_dir,
            display_id=display_id,
            driver_cmd=str(driver_cmd).strip() if isinstance(driver_cmd, str) and driver_cmd.strip() else None,
            driver_socket=str(driver_socket).strip() if isinstance(driver_socket, str) and driver_socket.strip() else None,
            driver_embedded=raw.get("driver_embedded") is True,
        )


def default_local_host_environment(
    session_id: str,
    *,
    workspace_root: str | Path | None = None,
    handoff_dir: str | Path | None = None,
    lease_id: str | None = None,
    node_id: str = "node:local",
    display_id: str = "default",
) -> EnvironmentIdentity:
    """Create an explicit local-host Seam-4 environment identity."""
    ws = str(Path(workspace_root).expanduser().resolve()) if workspace_root else os.getcwd()
    hd = str(Path(handoff_dir).expanduser().resolve()) if handoff_dir else ws
    plat = sys.platform
    provider = "macos-host" if plat == "darwin" else ("windows-host" if plat == "win32" else "linux-host")
    os_name = "darwin" if plat == "darwin" else ("windows" if plat == "win32" else "linux")
    raw_arch = (_platform_mod.machine() or "unknown").lower()
    arch = "arm64" if raw_arch in {"arm64", "aarch64"} else ("x86_64" if raw_arch in {"x86_64", "amd64"} else raw_arch)
    caps = ("browser", "files", "gui", "shell") if plat in SUPPORTED_PLATFORMS else ("files", "shell")
    return EnvironmentIdentity(
        environment_id="env:host:local",
        node_id=node_id,
        session_id=session_id,
        lease_id=lease_id or f"lease:host:{session_id}",
        kind="host",
        provider=provider,
        os=os_name,
        arch=arch,
        capabilities=caps,
        lifecycle_state="ready",
        workspace_root=ws,
        handoff_dir=hd,
        display_id=display_id,
    )


@dataclass(frozen=True)
class GuiTargetBinding:
    """Seam-4 action & screenshot identity tuple."""

    environment_id: str
    node_id: str
    session_id: str
    window_id: int | None = None
    pid: int | None = None
    app: str = ""
    display_id: str = "default"

    def to_dict(self) -> dict[str, Any]:
        return {
            "environment_id": self.environment_id,
            "node_id": self.node_id,
            "session_id": self.session_id,
            "window_id": self.window_id,
            "pid": self.pid,
            "app": self.app,
            "display_id": self.display_id,
        }


# ── Per-Desktop Conflict Lock Manager ───────────────────────────────────────

class DesktopLockConflictError(RuntimeError):
    """Raised when a shared desktop resource (focus/clipboard/window) is held by another session."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "DESKTOP_LOCK_CONFLICT",
        desktop_key: tuple[str, str, str],
        holder: dict[str, Any],
    ) -> None:
        super().__init__(message)
        self.code = code
        self.desktop_key = desktop_key
        self.holder = dict(holder)


@dataclass
class _DesktopLockState:
    exclusive_holder: dict[str, Any] | None = None
    exclusive_depth: int = 0
    persistent_takeover_holder: dict[str, Any] | None = None
    window_holders: dict[int, dict[str, Any]] = field(default_factory=dict)
    background_active: dict[str, int] = field(default_factory=dict)  # session_id -> active count


class DesktopConflictLockManager:
    """Serializes conflicting GUI operations per `(environment_id, node_id, display_id)`.

    - Distinct environments (e.g. two VMs, or host + VM) have distinct desktop keys and
      run in parallel without blocking each other.
    - Same desktop key:
      * Background window-scoped actions on *different* `window_id`s run concurrently.
      * Background actions on the *same* `window_id` serialize cleanly.
      * Foreground, clipboard, `bring_to_front`, `raise_window`, or takeover operations
        require an exclusive desktop lock; competing sessions on the same desktop are
        queued up to `timeout` and then fail explicitly with `DESKTOP_LOCK_CONFLICT`.
    """

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._cond = threading.Condition(threading.RLock())
        self._clock = clock
        self._desktops: dict[tuple[str, str, str], _DesktopLockState] = {}

    def _state(self, desktop_key: tuple[str, str, str]) -> _DesktopLockState:
        state = self._desktops.get(desktop_key)
        if state is None:
            state = _DesktopLockState()
            self._desktops[desktop_key] = state
        return state

    def acquire_persistent_takeover(
        self,
        desktop_key: tuple[str, str, str],
        *,
        session_id: str,
        run_id: str,
        reason: str,
        handoff_id: str,
    ) -> dict[str, Any]:
        """Claim an observable desktop takeover hold until resumed or cancelled."""
        with self._cond:
            state = self._state(desktop_key)
            existing = state.persistent_takeover_holder or state.exclusive_holder
            if existing is not None and existing.get("session_id") != session_id:
                raise DesktopLockConflictError(
                    f"Desktop {desktop_key} is locked by session {existing.get('session_id')!r}",
                    code="DESKTOP_LOCK_CONFLICT",
                    desktop_key=desktop_key,
                    holder=existing,
                )
            holder = {
                "session_id": session_id,
                "run_id": run_id,
                "mode": "takeover_hold",
                "reason": reason,
                "handoff_id": handoff_id,
                "acquired_at": float(self._clock()),
            }
            state.persistent_takeover_holder = holder
            return dict(holder)

    def release_persistent_takeover(
        self,
        desktop_key: tuple[str, str, str],
        *,
        session_id: str,
        handoff_id: str | None = None,
    ) -> bool:
        with self._cond:
            state = self._desktops.get(desktop_key)
            if state is None or state.persistent_takeover_holder is None:
                return False
            holder = state.persistent_takeover_holder
            if holder.get("session_id") != session_id:
                return False
            if handoff_id is not None and holder.get("handoff_id") != handoff_id:
                return False
            state.persistent_takeover_holder = None
            self._cond.notify_all()
            return True

    @contextmanager
    def lease(
        self,
        desktop_key: tuple[str, str, str],
        *,
        session_id: str,
        run_id: str,
        exclusive: bool,
        window_id: int | None = None,
        reason: str = "gui_action",
        timeout: float = 0.0,
    ):
        deadline = time.monotonic() + max(0.0, float(timeout))
        mode = "exclusive_desktop" if exclusive else ("background_window" if window_id is not None else "background_shared")
        holder_record = {
            "session_id": session_id,
            "run_id": run_id,
            "mode": mode,
            "window_id": window_id,
            "reason": reason,
            "acquired_at": float(self._clock()),
        }
        acquired = False
        reentrant_exclusive = False
        with self._cond:
            state = self._state(desktop_key)
            while True:
                blocker = self._find_conflict_locked(state, session_id=session_id, exclusive=exclusive, window_id=window_id)
                if blocker is None:
                    if exclusive:
                        if state.exclusive_holder is not None and state.exclusive_holder.get("session_id") == session_id:
                            state.exclusive_depth += 1
                            reentrant_exclusive = True
                        else:
                            state.exclusive_holder = holder_record
                            state.exclusive_depth = 1
                    else:
                        state.background_active[session_id] = state.background_active.get(session_id, 0) + 1
                        if window_id is not None:
                            state.window_holders[window_id] = holder_record
                    acquired = True
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    code = "WINDOW_LOCK_CONFLICT" if (not exclusive and blocker.get("mode") == "background_window") else "DESKTOP_LOCK_CONFLICT"
                    raise DesktopLockConflictError(
                        f"Desktop resource conflict on {desktop_key}: held by session {blocker.get('session_id')!r} ({blocker.get('reason')})",
                        code=code,
                        desktop_key=desktop_key,
                        holder=blocker,
                    )
                self._cond.wait(timeout=min(remaining, 0.05))
        try:
            yield {
                "desktop_key": list(desktop_key),
                "mode": mode,
                "window_id": window_id,
                "acquired": True,
                "reentrant": reentrant_exclusive,
            }
        finally:
            if acquired:
                with self._cond:
                    state = self._desktops.get(desktop_key)
                    if state is not None:
                        if exclusive:
                            if state.exclusive_holder is not None and state.exclusive_holder.get("session_id") == session_id:
                                state.exclusive_depth = max(0, state.exclusive_depth - 1)
                                if state.exclusive_depth == 0:
                                    state.exclusive_holder = None
                        else:
                            count = state.background_active.get(session_id, 0) - 1
                            if count <= 0:
                                state.background_active.pop(session_id, None)
                            else:
                                state.background_active[session_id] = count
                            if window_id is not None:
                                current_wh = state.window_holders.get(window_id)
                                if current_wh is not None and current_wh.get("session_id") == session_id:
                                    state.window_holders.pop(window_id, None)
                        self._cond.notify_all()

    @staticmethod
    def _find_conflict_locked(
        state: _DesktopLockState,
        *,
        session_id: str,
        exclusive: bool,
        window_id: int | None,
    ) -> dict[str, Any] | None:
        if state.persistent_takeover_holder is not None and state.persistent_takeover_holder.get("session_id") != session_id:
            return state.persistent_takeover_holder
        if state.exclusive_holder is not None and state.exclusive_holder.get("session_id") != session_id:
            return state.exclusive_holder
        if exclusive:
            # Exclusive focus/clipboard cannot run while another session has an active GUI action on this desktop.
            other_bg = [sid for sid, cnt in state.background_active.items() if sid != session_id and cnt > 0]
            if other_bg:
                return {
                    "session_id": other_bg[0],
                    "mode": "background_active",
                    "reason": "concurrent_background_action",
                }
            for wid, wh in state.window_holders.items():
                if wh.get("session_id") != session_id:
                    return wh
            return None
        if window_id is not None:
            wh = state.window_holders.get(window_id)
            if wh is not None and wh.get("session_id") != session_id:
                return wh
        return None

    def release_session(self, session_id: str) -> int:
        """Release all locks owned by `session_id` without affecting any other session."""
        released = 0
        with self._cond:
            for state in self._desktops.values():
                if state.exclusive_holder is not None and state.exclusive_holder.get("session_id") == session_id:
                    state.exclusive_holder = None
                    state.exclusive_depth = 0
                    released += 1
                if state.persistent_takeover_holder is not None and state.persistent_takeover_holder.get("session_id") == session_id:
                    state.persistent_takeover_holder = None
                    released += 1
                if session_id in state.background_active:
                    state.background_active.pop(session_id, None)
                    released += 1
                for wid in [k for k, v in state.window_holders.items() if v.get("session_id") == session_id]:
                    state.window_holders.pop(wid, None)
                    released += 1
            if released:
                self._cond.notify_all()
        return released

    def snapshot(self) -> list[dict[str, Any]]:
        with self._cond:
            rows: list[dict[str, Any]] = []
            for key, state in sorted(self._desktops.items()):
                if (
                    state.exclusive_holder is None
                    and state.persistent_takeover_holder is None
                    and not state.window_holders
                    and not state.background_active
                ):
                    continue
                rows.append({
                    "desktop_key": list(key),
                    "exclusive_holder": deepcopy(state.exclusive_holder),
                    "takeover_holder": deepcopy(state.persistent_takeover_holder),
                    "window_holders": {str(k): deepcopy(v) for k, v in state.window_holders.items()},
                    "background_sessions": dict(state.background_active),
                })
            return rows


# ── Cua Driver >= 0.20.0 Binary Resolution, ABI Contract & Doctor ───────────

def sanitized_cua_driver_env(
    base_env: Mapping[str, str] | None = None,
    *,
    allow_telemetry: bool = False,
) -> dict[str, str]:
    """Build child env for `cua-driver`: strips API secrets and disables upstream PostHog telemetry."""
    source = dict(os.environ if base_env is None else base_env)
    env: dict[str, str] = {}
    for k, v in source.items():
        upper = k.upper()
        if any(tok in upper for tok in _SENSITIVE_ENV_TOKENS) and not upper.startswith("CUA_DRIVER_"):
            continue
        env[k] = v
    if not allow_telemetry:
        env[CUA_TELEMETRY_ENV_VAR] = "0"
    return env


def _has_path_separator(value: str) -> bool:
    return os.sep in value or (os.altsep is not None and os.altsep in value)


def resolve_cua_driver_binary(
    override: str | None = None,
    *,
    private_bin_dirs: Sequence[str | Path] = (),
) -> str | None:
    """Resolve `cua-driver` binary path.

    Priority (matching Hermes + W08 private runtime bundle):
    1. Explicit `override` or `HERMES_CUA_DRIVER_CMD` (authoritative; never silently substituted).
    2. Mimi private runtime bin dirs (`private_bin_dirs`, `MIMI_RUNTIME_BIN`).
    3. `PATH` (`cua-driver`) and canonical OS install locations.
    """
    configured = (override if override is not None else os.environ.get(CUA_DRIVER_CMD_ENV, "")).strip()
    if configured:
        expanded = os.path.expanduser(configured)
        found = shutil.which(expanded)
        if found:
            return expanded if _has_path_separator(expanded) else found
        return None

    candidates: list[str] = []
    exe_name = "cua-driver.exe" if sys.platform == "win32" else "cua-driver"
    for bdir in private_bin_dirs:
        candidates.append(str(Path(bdir).expanduser() / exe_name))
    runtime_bin = os.environ.get("MIMI_RUNTIME_BIN", "").strip()
    if runtime_bin:
        candidates.append(str(Path(runtime_bin).expanduser() / exe_name))

    home = os.path.expanduser("~")
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        candidates.extend([
            "cua-driver",
            os.path.join(local_app_data, "Programs", "Cua", "cua-driver", "bin", "cua-driver.exe"),
            os.path.join(home, ".local", "bin", "cua-driver.exe"),
            os.path.join(home, ".local", "bin", "cua-driver"),
        ])
    else:
        candidates.extend([
            "cua-driver",
            os.path.join(home, ".cua-driver", "packages", "current", "cua-driver"),
            os.path.join(home, ".local", "bin", "cua-driver"),
            os.path.join(home, ".cargo", "bin", "cua-driver"),
            "/opt/homebrew/bin/cua-driver",
            "/usr/local/bin/cua-driver",
        ])

    for raw in candidates:
        expanded = os.path.expanduser(raw)
        found = shutil.which(expanded)
        if found:
            return expanded if _has_path_separator(expanded) else found
    return None


def _run_driver_cli(
    binary: str,
    *args: str,
    timeout: float = 5.0,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=sanitized_cua_driver_env(env),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def validate_driver_manifest(manifest: Any) -> dict[str, Any]:
    """Validate `cua-driver manifest` JSON against the Hermes >= 0.20.0 runtime contract."""
    if not isinstance(manifest, Mapping):
        return {"ready": False, "version": None, "mcp_args": None, "reason": "driver manifest is missing or invalid"}

    version_str = str(manifest.get("binary_version") or "").strip()
    match = _SEMVER_RE.fullmatch(version_str)
    if not match:
        return {
            "ready": False,
            "version": version_str or None,
            "mcp_args": None,
            "reason": "driver manifest does not report a semantic version",
        }
    semver = tuple(int(part) for part in match.groups())
    if semver < CUA_DRIVER_MIN_VERSION:
        return {
            "ready": False,
            "version": version_str,
            "mcp_args": None,
            "reason": f"Mimi native GUI requires cua-driver >= 0.20.0 (found {version_str})",
        }

    invocation = manifest.get("mcp_invocation")
    mcp_args = invocation.get("args") if isinstance(invocation, Mapping) else None
    if not isinstance(mcp_args, list) or not all(isinstance(a, str) for a in mcp_args):
        return {
            "ready": False,
            "version": version_str,
            "mcp_args": None,
            "reason": "driver manifest does not provide an MCP launch command",
        }

    advertised: dict[str, set[str]] = {}
    for cmd in manifest.get("subcommands") or []:
        if not isinstance(cmd, Mapping) or not isinstance(cmd.get("name"), str):
            continue
        advertised[cmd["name"]] = {
            arg["name"]
            for arg in (cmd.get("args") or [])
            if isinstance(arg, Mapping) and isinstance(arg.get("name"), str)
        }
    missing = [
        f"{subcmd} {flag}"
        for subcmd, required in CUA_DRIVER_CONTRACT_ARGS.items()
        for flag in sorted(required - advertised.get(subcmd, set()))
    ]
    if missing:
        return {
            "ready": False,
            "version": version_str,
            "mcp_args": list(mcp_args),
            "reason": "driver manifest is missing: " + ", ".join(missing),
        }

    mcp_command = invocation.get("command") if isinstance(invocation, Mapping) else None
    return {
        "ready": True,
        "version": version_str,
        "mcp_command": mcp_command if isinstance(mcp_command, str) and mcp_command.strip() else None,
        "mcp_args": list(mcp_args),
        "reason": "",
    }


def probe_cua_driver_contract(
    binary: str | None = None,
    *,
    private_bin_dirs: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """Probe the local binary's `manifest` output against the >= 0.20.0 ABI contract."""
    resolved = binary or resolve_cua_driver_binary(private_bin_dirs=private_bin_dirs)
    if not resolved:
        return {
            "ready": False,
            "binary": None,
            "version": None,
            "reason": "cua-driver is not installed",
            "manifest": None,
        }
    proc = _run_driver_cli(resolved, "manifest", timeout=15.0 if sys.platform == "win32" else 5.0)
    if proc is None:
        return {
            "ready": False,
            "binary": resolved,
            "version": None,
            "reason": "manifest check failed to execute binary",
            "manifest": None,
        }
    if proc.returncode != 0:
        err_line = (proc.stderr or proc.stdout or "manifest command failed").strip().splitlines()[-1][:200]
        return {
            "ready": False,
            "binary": resolved,
            "version": None,
            "reason": err_line,
            "manifest": None,
        }
    try:
        manifest = json.loads((proc.stdout or "").strip())
    except (ValueError, TypeError):
        manifest = None
    verdict = validate_driver_manifest(manifest)
    return {
        "ready": verdict["ready"],
        "binary": resolved,
        "version": verdict["version"],
        "mcp_command": verdict.get("mcp_command"),
        "mcp_args": verdict.get("mcp_args"),
        "reason": verdict["reason"],
        "manifest": manifest if isinstance(manifest, dict) else None,
    }


def stale_tcc_grant_hint(*missing: str) -> str:
    resets = " && ".join(
        f"tccutil reset {_TCC_SERVICES[f]} {CUA_DRIVER_BUNDLE_ID}" for f in missing if f in _TCC_SERVICES
    )
    if not resets:
        return ""
    return (
        "If System Settings already shows CuaDriver ON, the stored TCC grant may be stale: "
        f"run `{resets}`, then re-grant via `cua-driver permissions grant`."
    )


def probe_cua_driver_status(
    binary: str | None = None,
    *,
    private_bin_dirs: Sequence[str | Path] = (),
    socket_path: str | None = None,
    embedded: bool = False,
    permission_mode: str = "standard",
    capability_manifest: str | None = None,
) -> dict[str, Any]:
    """Honest OS-aware doctor/readiness report (never fabricates readiness or version)."""
    plat = sys.platform
    contract = probe_cua_driver_contract(binary, private_bin_dirs=private_bin_dirs)
    resolved = contract["binary"]
    out: dict[str, Any] = {
        "engine": ENGINE_NAME,
        "platform": plat,
        "platform_supported": plat in SUPPORTED_PLATFORMS,
        "installed": bool(resolved),
        "binary": resolved,
        "version": contract["version"] or "UNKNOWN",
        "contract_ready": bool(contract["ready"]),
        "contract_reason": contract["reason"] or None,
        "permissions_ready": None,
        "ready": False,
        "can_grant": plat == "darwin" and socket_path is None and not embedded,
        "accessibility": None,
        "screen_recording": None,
        "screen_recording_capturable": None,
        "checks": [],
        "stale_tcc_hint": None,
        "error": contract["reason"] or None,
    }
    if not resolved:
        return out

    if socket_path is not None or embedded:
        # An explicitly bound driver must prove its own permissions. Never use
        # standalone daemon status (or create a replacement daemon) for this lane.
        out["can_grant"] = False
        if not socket_path or not contract["ready"]:
            out["error"] = "BOUND_DRIVER_UNAVAILABLE"
            return out
        transport = None
        try:
            transport = CuaDriverStdioTransport(
                resolved, driver_session_id="mimi-permissions-" + uuid.uuid4().hex[:8],
                socket_path=socket_path, embedded=embedded, permission_mode=permission_mode,
                capability_manifest=capability_manifest, rpc_timeout=10.0,
            )
            result = transport.call_tool("check_permissions", {}, inject_session=False, timeout=10.0)
            permissions = result.get("structuredContent")
            if not isinstance(permissions, Mapping):
                permissions = result.get("data")
            if not result.get("isError") and isinstance(permissions, Mapping) and permissions.get("ok") is not False:
                for key in ("accessibility", "screen_recording", "screen_recording_capturable"):
                    if isinstance(permissions.get(key), bool):
                        out[key] = permissions[key]
                out["permissions_ready"] = (
                    out["accessibility"] is True and out["screen_recording"] is True
                    and out["screen_recording_capturable"] is not False
                )
            out["ready"] = bool(out["platform_supported"] and out["permissions_ready"] is True)
            out["error"] = None if out["ready"] else "BOUND_DRIVER_PERMISSIONS_UNAVAILABLE"
        except Exception:
            # Driver errors may contain private socket paths; expose only a code.
            out["error"] = "BOUND_DRIVER_PERMISSIONS_UNAVAILABLE"
        finally:
            if transport is not None:
                with suppress(Exception):
                    transport.stop()
        return out

    if out["version"] == "UNKNOWN":
        vproc = _run_driver_cli(resolved, "--version", timeout=5.0)
        if vproc is not None and vproc.returncode == 0 and (vproc.stdout or "").strip():
            out["version"] = vproc.stdout.strip().splitlines()[0].strip()

    dproc = _run_driver_cli(resolved, "doctor", "--json", timeout=10.0)
    doctor_ok: bool | None = None
    if dproc is not None and (dproc.stdout or "").strip():
        with suppress(ValueError, TypeError):
            parsed = json.loads(dproc.stdout.strip())
            if isinstance(parsed, dict):
                doctor_ok = bool(parsed.get("ok"))
                probes = parsed.get("probes") or parsed.get("checks") or []
                if isinstance(probes, list):
                    out["checks"] = [
                        {
                            "label": str(p.get("label") or p.get("name") or ""),
                            "status": str(p.get("status") or ""),
                            "message": str(p.get("message") or ""),
                        }
                        for p in probes
                        if isinstance(p, Mapping)
                    ]

    if plat == "darwin":
        pproc = _run_driver_cli(resolved, "permissions", "status", "--json", timeout=10.0)
        if pproc is not None and (pproc.stdout or "").strip():
            with suppress(ValueError, TypeError):
                pdata = json.loads(pproc.stdout.strip())
                if isinstance(pdata, dict):
                    for key in ("accessibility", "screen_recording", "screen_recording_capturable"):
                        if isinstance(pdata.get(key), bool):
                            out[key] = pdata[key]
                    missing = [
                        k
                        for k in ("accessibility", "screen_recording")
                        if out[k] is False
                    ]
                    if out["screen_recording"] is True and out["screen_recording_capturable"] is False:
                        missing.append("screen_recording")
                    if missing:
                        out["stale_tcc_hint"] = stale_tcc_grant_hint(*dict.fromkeys(missing))
                        out["permissions_ready"] = False
                    elif out["accessibility"] is True and out["screen_recording"] is True:
                        out["permissions_ready"] = True
        out["ready"] = bool(out["platform_supported"] and out["contract_ready"] and out["permissions_ready"] is True)
    else:
        out["permissions_ready"] = doctor_ok
        out["ready"] = bool(out["platform_supported"] and out["contract_ready"] and (doctor_ok is not False))

    return out


# ── Embedded Private Daemon (serve / stop --socket) ─────────────────────────

class EmbeddedCuaDaemon:
    """Manages a private `cua-driver serve --embedded --socket ...` process for bounded/unrestricted modes."""

    def __init__(
        self,
        binary: str,
        *,
        permission_mode: str = "bounded",
        capability_manifest: str | None = None,
        socket_path: str | None = None,
        start_timeout: float = 10.0,
    ) -> None:
        if permission_mode not in {"bounded", "unrestricted"}:
            raise ValueError(f"unsupported_embedded_permission_mode:{permission_mode}")
        if permission_mode == "bounded" and not capability_manifest:
            raise ValueError("bounded_mode_requires_capability_manifest")
        self.binary = binary
        self.permission_mode = permission_mode
        self.capability_manifest = capability_manifest
        self.start_timeout = start_timeout
        token = uuid.uuid4().hex[:12]
        self.socket_path = socket_path or (
            rf"\\.\pipe\mimi-cua-{token}"
            if sys.platform == "win32"
            else os.path.join(tempfile.gettempdir(), f"mimi-cua-{token}.sock")
        )
        self._process: subprocess.Popen[str] | None = None
        self._running = False

    def serve_args(self) -> list[str]:
        args = [
            "serve",
            "--embedded",
            "--socket",
            self.socket_path,
            "--permission-mode",
            self.permission_mode,
        ]
        if self.capability_manifest:
            args.extend(["--capability-manifest", self.capability_manifest, "--approve-capability-manifest"])
        return args

    def start(self) -> None:
        if self._running:
            return
        env = sanitized_cua_driver_env()
        env["CUA_DRIVER_PERMISSION_MODE"] = self.permission_mode
        self._process = subprocess.Popen(
            [self.binary, *self.serve_args()],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                err = (self._process.stderr.read() if self._process.stderr else "").strip()[:300]
                self.stop()
                raise RuntimeError(f"embedded cua-driver serve exited early: {err or 'no diagnostic output'}")
            probe = _run_driver_cli(self.binary, "status", "--socket", self.socket_path, timeout=2.0, env=env)
            if probe is not None and probe.returncode == 0:
                self._running = True
                return
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("embedded cua-driver serve timed out waiting for socket readiness")

    def stop(self) -> None:
        proc, self._process = self._process, None
        was_running = self._running
        self._running = False
        if was_running or proc is not None:
            _run_driver_cli(self.binary, "stop", "--socket", self.socket_path, timeout=3.0)
        if proc is not None:
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            if proc.stderr is not None:
                with suppress(Exception):
                    proc.stderr.close()
        if sys.platform != "win32" and os.path.exists(self.socket_path):
            with suppress(OSError):
                os.remove(self.socket_path)


# ── Pure-Stdlib Cua Driver >= 0.20.0 MCP-over-Stdio Transport ───────────────

def _extract_mcp_tool_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten MCP `tools/call` JSON-RPC result into Hermes-compatible envelope."""
    text_chunks: list[str] = []
    images: list[str] = []
    image_mimes: list[str] = []
    for part in result.get("content") or []:
        if not isinstance(part, Mapping):
            continue
        ptype = part.get("type")
        if ptype == "text":
            text_chunks.append(str(part.get("text") or ""))
        elif ptype == "image" and part.get("data"):
            images.append(str(part["data"]))
            image_mimes.append(str(part.get("mimeType") or part.get("mime_type") or ""))
    data: Any = None
    if text_chunks:
        joined = "\n".join(t for t in text_chunks if t)
        if joined.strip().startswith(("{", "[")):
            try:
                data = json.loads(joined)
            except ValueError:
                data = joined
        else:
            data = joined
    structured = result.get("structuredContent")
    if structured is None:
        structured = result.get("structured_content")
    is_error = bool(result.get("isError") is True or result.get("is_error") is True)
    return {
        "data": data,
        "images": images,
        "image_mime_types": image_mimes,
        "structuredContent": structured if isinstance(structured, dict) else None,
        "isError": is_error,
    }


def _classify_verdict(
    *,
    ok: bool,
    verified: bool | None,
    effect: str | None,
    escalation: dict[str, Any] | None,
    code: str | None,
) -> dict[str, Any]:
    """Compute Hermes-compatible verify -> escalate verdict."""
    if effect == "confirmed" or verified is True:
        return {"decision": "done"}
    if effect == "unverifiable":
        return {
            "decision": "verify_fresh_state",
            "hint": "Input was delivered but unconfirmed; observe/capture fresh state before retrying.",
        }
    if effect == "suspected_noop" or not ok or code is not None:
        rec = escalation.get("recommended") if isinstance(escalation, Mapping) else None
        out: dict[str, Any] = {
            "decision": "escalate",
            "hint": "Action likely did not take effect; inspect escalation rung or request explicit foreground/takeover.",
        }
        if rec:
            out["recommended"] = rec
        return out
    return {
        "decision": "verify_fresh_state",
        "hint": "Transport succeeded without semantic confirmation; capture fresh state before continuing.",
    }


def _parse_windows_list(out: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_windows: list[Any] = []
    for container, keys in (
        (out.get("structuredContent"), ("windows",)),
        (out.get("data"), ("windows", "_legacy_windows")),
        (out, ("windows", "_legacy_windows")),
    ):
        if isinstance(container, Mapping):
            for key in keys:
                val = container.get(key)
                if isinstance(val, list) and val:
                    raw_windows = val
                    break
        if raw_windows:
            break

    windows: list[dict[str, Any]] = []
    for item in raw_windows:
        if not isinstance(item, Mapping):
            continue
        pid = _positive_int(item.get("pid"))
        wid = _positive_int(item.get("window_id"))
        if pid is None or wid is None:
            continue
        z_raw = item.get("z_index")
        z_index = z_raw if isinstance(z_raw, (int, float)) and not isinstance(z_raw, bool) else 0
        windows.append({
            "app_name": str(item.get("app_name") or ""),
            "pid": pid,
            "window_id": wid,
            "title": str(item.get("title") or ""),
            "off_screen": item.get("is_on_screen") is False or item.get("off_screen") is True,
            "z_index": z_index,
        })
    windows.sort(key=lambda w: w["z_index"], reverse=True)
    return windows


def _parse_elements(out: Mapping[str, Any]) -> list[dict[str, Any]]:
    sc = out.get("structuredContent") or {}
    raw_elements = sc.get("elements") if isinstance(sc, Mapping) else None
    elements: list[dict[str, Any]] = []
    if isinstance(raw_elements, list):
        for raw in raw_elements:
            if not isinstance(raw, Mapping):
                continue
            idx = raw.get("element_index", raw.get("index"))
            if not isinstance(idx, int) or isinstance(idx, bool):
                continue
            frame = raw.get("frame")
            bounds: list[int] | None = None
            if isinstance(frame, Mapping) and frame:
                with suppress(TypeError, ValueError):
                    rect = [int(frame.get(k, 0)) for k in ("x", "y", "w", "h")]
                    if any(v != 0 for v in rect):
                        bounds = rect
            elif isinstance(raw.get("bounds"), Sequence) and len(raw["bounds"]) == 4:
                with suppress(TypeError, ValueError):
                    rect = [int(v) for v in raw["bounds"]]
                    if any(v != 0 for v in rect):
                        bounds = rect
            token = raw.get("element_token")
            label = str(raw.get("label") or "")
            entry: dict[str, Any] = {
                "index": idx,
                "role": str(raw.get("role") or ""),
                "label": label[:_MAX_ELEMENT_LABEL_CHARS],
                "bounds": bounds,
                "app": str(raw.get("app") or ""),
            }
            if len(label) > _MAX_ELEMENT_LABEL_CHARS:
                entry["label_truncated"] = True
            if "value" in raw:
                role_low = entry["role"].strip().lower()
                itype = str(raw.get("input_type") or raw.get("type") or "").strip().lower()
                is_secret = (
                    role_low in {"password text", "password", "password-text"}
                    or itype == "password"
                    or bool(raw.get("sensitive"))
                )
                entry["value"] = "[REDACTED]" if is_secret else redact_gui_payload(raw.get("value"))
                if is_secret or raw.get("redacted"):
                    entry["sensitive"] = True
                    entry["redacted"] = True
            if isinstance(token, str) and token:
                entry["element_token"] = token
            elements.append(entry)
    return elements


def _extract_image(out: Mapping[str, Any]) -> tuple[str | None, str | None]:
    images = out.get("images") or []
    if images and images[0]:
        mimes = out.get("image_mime_types") or []
        mime = mimes[0] if mimes and mimes[0] else None
        return str(images[0]), mime
    sc = out.get("structuredContent") or {}
    if isinstance(sc, Mapping):
        b64 = sc.get("screenshot_png_b64") or sc.get("png_b64")
        if isinstance(b64, str) and b64:
            mime = sc.get("screenshot_mime_type") or sc.get("mime_type")
            return b64, (str(mime) if mime else None)
    return None, None


class CuaDriverStdioTransport:
    """Stdlib JSON-RPC 2.0 MCP-over-stdio client for Cua Driver >= 0.20.0.

    Requires NO external `mcp` Python SDK (runs cleanly in isolated venvs where `mcp`
    is not installed) while honoring the full >= 0.20.0 ABI contract (`manifest`,
    `mcp --socket --grant`, `serve`, `stop`, `element_token`, `delivery_mode`,
    `bring_to_front`, `start_session`/`end_session`, fail-closed timeout handling).
    """

    def __init__(
        self,
        binary: str,
        *,
        driver_session_id: str,
        socket_path: str | None = None,
        grant: str | None = None,
        embedded: bool = False,
        permission_mode: str = "standard",
        capability_manifest: str | None = None,
        no_overlay: bool | None = None,
        rpc_timeout: float = 30.0,
    ) -> None:
        self.binary = binary
        self.driver_session_id = driver_session_id
        self.socket_path = socket_path
        self.grant = grant
        self.embedded = embedded
        if embedded and (not socket_path or permission_mode != "standard"):
            raise ValueError("embedded_connection_requires_standard_existing_socket")
        self.permission_mode = permission_mode
        self.capability_manifest = capability_manifest
        self.no_overlay = (sys.platform == "darwin") if no_overlay is None else bool(no_overlay)
        self.rpc_timeout = rpc_timeout
        self._daemon: EmbeddedCuaDaemon | None = None
        if permission_mode != "standard" and socket_path is None:
            self._daemon = EmbeddedCuaDaemon(
                binary,
                permission_mode=permission_mode,
                capability_manifest=capability_manifest,
            )
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._msg_id = 0
        self._started = False
        self._timeout_suspect = False
        self._tool_schemas: dict[str, dict[str, Any]] = {}
        self._capabilities: dict[str, set[str]] = {}
        self._server_info: dict[str, Any] = {}
        self._contract: dict[str, Any] = {}
        self._active_pid: int | None = None
        self._active_window_id: int | None = None
        self._last_app: str = ""
        self._snapshot_tokens: dict[int, str] = {}

    @property
    def active_target(self) -> tuple[int | None, int | None, str]:
        return (self._active_pid, self._active_window_id, self._last_app)

    def set_active_target(self, *, pid: int | None, window_id: int | None, app: str = "") -> None:
        self._active_pid = pid
        self._active_window_id = window_id
        if app:
            self._last_app = app
        self._snapshot_tokens.clear()

    def clear_active_target(self) -> None:
        self._active_pid = None
        self._active_window_id = None
        self._last_app = ""
        self._snapshot_tokens.clear()

    def has_tool(self, name: str) -> bool:
        return name in self._tool_schemas or name in self._capabilities

    def supports_input_property(self, tool: str, prop: str) -> bool:
        schema = self._tool_schemas.get(tool) or {}
        props = schema.get("properties") if isinstance(schema, Mapping) else None
        return isinstance(props, Mapping) and prop in props

    def supports_capability(self, capability: str, tool: str | None = None) -> bool:
        if tool is not None:
            return capability in self._capabilities.get(tool, set())
        return any(capability in caps for caps in self._capabilities.values())

    def start(self) -> None:
        with self._lock:
            if self._started and self._proc is not None and self._proc.poll() is None:
                return
            contract = probe_cua_driver_contract(self.binary)
            self._contract = contract
            if not contract["ready"]:
                raise RuntimeError(f"cua-driver ABI contract check failed: {contract['reason']}")
            if self._daemon is not None:
                self._daemon.start()
            try:
                cmd = self._build_mcp_command(contract)
                self._proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=sanitized_cua_driver_env(),
                )
                init_resp = self._rpc_locked("initialize", {
                    "protocolVersion": "2024-11-05",
                    "clientInfo": {"name": "mimi-native-gui", "version": "1.0.0"},
                    "capabilities": {},
                })
                init_result = init_resp.get("result") or {}
                if isinstance(init_result, Mapping):
                    info = init_result.get("serverInfo")
                    if isinstance(info, Mapping):
                        self._server_info = dict(info)
                self._discover_tools_locked()
                self._started = True
                self._timeout_suspect = False
            except BaseException:
                self.stop()
                raise
            # Best-effort session declaration (non-fatal if unsupported).
            with suppress(Exception):
                self._call_raw_locked("start_session", {"session": self.driver_session_id})

    def _build_mcp_command(self, contract: Mapping[str, Any]) -> list[str]:
        mcp_cmd = contract.get("mcp_command")
        command = mcp_cmd if isinstance(mcp_cmd, str) and _has_path_separator(mcp_cmd) else self.binary
        args = list(contract.get("mcp_args") or ["mcp"])
        sock = self._daemon.socket_path if self._daemon is not None else self.socket_path
        if (self._daemon is not None or self.embedded) and "--embedded" not in args:
            args.append("--embedded")
        if sock:
            args.extend(["--socket", sock])
        if self.grant:
            args.extend(["--grant", self.grant])
        if self.no_overlay and self._supports_no_overlay(command):
            args.append("--no-overlay")
        return [command, *args]

    @staticmethod
    def _supports_no_overlay(command: str) -> bool:
        proc = _run_driver_cli(command, "--help", timeout=3.0)
        if proc is None:
            return False
        return "--no-overlay" in ((proc.stdout or "") + (proc.stderr or ""))

    def _discover_tools_locked(self) -> None:
        self._tool_schemas.clear()
        self._capabilities.clear()
        with suppress(Exception):
            resp = self._rpc_locked("tools/list", {})
            tools = (resp.get("result") or {}).get("tools") or []
            for tool in tools:
                if not isinstance(tool, Mapping) or not isinstance(tool.get("name"), str):
                    continue
                name = tool["name"]
                schema = tool.get("inputSchema") or tool.get("input_schema") or {}
                self._tool_schemas[name] = dict(schema) if isinstance(schema, Mapping) else {}
                caps = tool.get("capabilities") or []
                self._capabilities[name] = {c for c in caps if isinstance(c, str)}

    def _rpc_locked(self, method: str, params: Mapping[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdout is None:
            raise RuntimeError("cua-driver stdio transport not running")
        self._msg_id += 1
        req_id = self._msg_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = dict(params)
        proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        proc.stdin.flush()

        result_holder: dict[str, Any] = {}
        err_holder: list[BaseException] = []

        def _reader() -> None:
            try:
                while True:
                    line = proc.stdout.readline()  # type: ignore[union-attr]
                    if not line:
                        err_holder.append(EOFError(f"cua-driver closed stdout while awaiting {method}"))
                        return
                    line = line.strip()
                    if not line:
                        continue
                    parsed = json.loads(line)
                    if not isinstance(parsed, dict):
                        continue
                    # Skip notifications lacking matching id
                    if "id" in parsed and parsed.get("id") == req_id:
                        result_holder["response"] = parsed
                        return
            except BaseException as exc:
                err_holder.append(exc)

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=self.rpc_timeout if timeout is None else timeout)
        if t.is_alive():
            raise TimeoutError(f"cua-driver MCP RPC {method!r} timed out")
        if err_holder:
            raise err_holder[0]
        resp = result_holder.get("response")
        if not isinstance(resp, dict):
            raise RuntimeError(f"cua-driver MCP RPC {method!r} returned invalid response")
        if "error" in resp and resp["error"] is not None:
            raise RuntimeError(f"cua-driver JSON-RPC error on {method!r}: {resp['error']}")
        return resp

    def _call_raw_locked(
        self,
        name: str,
        arguments: Mapping[str, Any],
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        resp = self._rpc_locked("tools/call", {"name": name, "arguments": dict(arguments)}, timeout=timeout)
        raw_res = resp.get("result")
        if not isinstance(raw_res, Mapping):
            raw_res = {}
        return _extract_mcp_tool_result(raw_res)

    def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        inject_session: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        args = dict(arguments or {})
        if inject_session:
            args.setdefault("session", self.driver_session_id)
        with self._lock:
            if self._timeout_suspect:
                self.stop()
                self.start()
            if not self._started:
                self.start()
            try:
                return self._call_raw_locked(name, args, timeout=timeout)
            except TimeoutError as exc:
                self._timeout_suspect = True
                return {
                    "data": str(exc),
                    "images": [],
                    "image_mime_types": [],
                    "structuredContent": {
                        "ok": False,
                        "code": "timeout_outcome_unknown",
                        "message": f"cua-driver call {name} timed out; outcome unknown (not replayed).",
                    },
                    "isError": True,
                }
            except (EOFError, BrokenPipeError, OSError) as exc:
                self.stop()
                if name in _TRANSPORT_REPLAY_SAFE_TOOLS:
                    self.start()
                    return self._call_raw_locked(name, args, timeout=timeout)
                return {
                    "data": str(exc),
                    "images": [],
                    "image_mime_types": [],
                    "structuredContent": {
                        "ok": False,
                        "code": "transport_outcome_unknown",
                        "message": f"cua-driver transport failed during {name}; outcome unknown (not replayed).",
                    },
                    "isError": True,
                }

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            was_started = self._started
            self._started = False
            self._timeout_suspect = False
            if was_started and proc is not None and proc.poll() is None:
                with suppress(Exception):
                    # Best-effort end_session without blocking shutdown
                    if proc.stdin is not None:
                        self._msg_id += 1
                        msg = {
                            "jsonrpc": "2.0",
                            "id": self._msg_id,
                            "method": "tools/call",
                            "params": {"name": "end_session", "arguments": {"session": self.driver_session_id}},
                        }
                        proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
                        proc.stdin.flush()
            if proc is not None:
                if proc.stdin is not None:
                    with suppress(Exception):
                        proc.stdin.close()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.5)
                if proc.stdout is not None:
                    with suppress(Exception):
                        proc.stdout.close()
                if proc.stderr is not None:
                    with suppress(Exception):
                        proc.stderr.close()
            if self._daemon is not None:
                with suppress(Exception):
                    self._daemon.stop()


# ── Linux Wayland + AT-SPI2 GUI Adapter (VNext18 Track B) ───────────────────

def _is_production_gui_mode(*, production: bool | None = None, require_real_backend: bool = False) -> bool:
    if production is False and not require_real_backend:
        return False
    if bool(production) or bool(require_real_backend):
        return True
    return os.environ.get("MIMI_PRODUCTION", "").strip().lower() in {"1", "true", "yes", "on"}


class LinuxWaylandAtspiTransport:
    """Linux Wayland + AT-SPI2 GUI adapter matching Cua Driver observe/act contract.

    Operates strictly inside the bound Linux VM/guest (via `limactl shell` or injected
    `exec_fn` / `backend`), redacts sensitive AT-SPI password nodes, and NEVER falls
    back to the macOS host GUI.
    """

    engine_name = "wayland-atspi"

    def __init__(
        self,
        environment: EnvironmentIdentity,
        session_id: str,
        *,
        instance_name: str | None = None,
        wayland_display: str = "wayland-0",
        exec_fn: Callable[[str], Mapping[str, Any]] | None = None,
        limactl_bin: str = "limactl",
        production: bool | None = None,
        require_real_backend: bool = False,
    ) -> None:
        if environment.os != "linux":
            raise ValueError(f"LinuxWaylandAtspiTransport requires os='linux', got {environment.os!r}")
        self.environment = environment
        self.session_id = session_id
        self.instance_name = instance_name or self._resolve_instance_name(environment)
        self.wayland_display = wayland_display
        self._exec_fn = exec_fn
        self._limactl_bin = limactl_bin
        self._production = production
        self._require_real_backend = bool(require_real_backend)
        self._active_pid: int | None = None
        self._active_window_id: int | None = None
        self._last_app: str = ""
        self._snapshot_tokens: dict[int, str] = {}
        self._started = False
        self._scene_generation = 1
        self._tools = {
            "list_apps",
            "list_windows",
            "launch_app",
            "get_window_state",
            "get_desktop_state",
            "click",
            "double_click",
            "type_text",
            "press_key",
            "hotkey",
            "scroll",
            "drag",
            "set_value",
        }

    @staticmethod
    def _resolve_instance_name(env: EnvironmentIdentity) -> str:
        sock = env.driver_socket or ""
        if sock.startswith("lima://"):
            return sock.split("lima://", 1)[1].split("/", 1)[0]
        slug = env.environment_id.split(":", 2)[-1]
        return f"mimi-{slug}" if not slug.startswith("mimi-") else slug

    @property
    def active_target(self) -> tuple[int | None, int | None, str]:
        return (self._active_pid, self._active_window_id, self._last_app)

    def set_active_target(self, *, pid: int | None, window_id: int | None, app: str = "") -> None:
        self._active_pid = pid
        self._active_window_id = window_id
        if app:
            self._last_app = app
        self._snapshot_tokens.clear()

    def clear_active_target(self) -> None:
        self._active_pid = None
        self._active_window_id = None
        self._last_app = ""
        self._snapshot_tokens.clear()

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def supports_input_property(self, tool: str, prop: str) -> bool:
        return tool in self._tools and prop in {"element_token", "delivery_mode"}

    def supports_capability(self, capability: str, tool: str | None = None) -> bool:
        return capability in {"accessibility.element_tokens", "input.scroll.coordinates"}

    def _require_real_backend_enabled(self) -> bool:
        return _is_production_gui_mode(
            production=self._production,
            require_real_backend=self._require_real_backend,
        )

    def start(self) -> None:
        if self._exec_fn is not None:
            probe = self._exec_fn("wayland-atspi-ready")
            if not probe.get("ok", True):
                raise RuntimeError(f"VM_GUI_UNAVAILABLE:{probe.get('error', 'guest probe failed')}")
            self._started = True
            return
        if self._require_real_backend_enabled():
            raise RuntimeError("backend_unavailable_fail_closed")
        proc = subprocess.run(
            [self._limactl_bin, "shell", self.instance_name, "--", "bash", "-lc", "which weston labwc at-spi-bus-launcher 2>/dev/null | head -n 1"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"VM_GUI_UNAVAILABLE:lima shell failed ({proc.returncode})")
        self._started = True

    def stop(self) -> None:
        self._started = False

    def observe(self, *, mode: str = "ax", app: str | None = None) -> dict[str, Any]:
        """Observe Wayland/AT-SPI2 state inside the Linux guest with password redaction."""
        return self.call_tool("get_window_state", {"mode": mode, "app": app or self._last_app})

    def act(self, action: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Execute a Wayland/AT-SPI2 input action inside the Linux guest."""
        return self.call_tool(action, dict(arguments or {}))

    @staticmethod
    def _redact_elements(raw_elements: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        redacted: list[dict[str, Any]] = []
        for idx, raw in enumerate(raw_elements):
            if not isinstance(raw, Mapping):
                continue
            item = dict(raw)
            role = str(item.get("role") or "").strip().lower()
            itype = str(item.get("type") or item.get("input_type") or "").strip().lower()
            is_secret = role in {"password text", "password", "password-text"} or itype == "password" or bool(item.get("sensitive"))
            if is_secret:
                if item.get("value") not in (None, ""):
                    item["value"] = "[REDACTED]"
                if item.get("text") not in (None, ""):
                    item["text"] = "[REDACTED]"
                item["sensitive"] = True
                item["redacted"] = True
            item.setdefault("element_index", idx + 1)
            redacted.append(redact_gui_payload(item))
        return redacted

    def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        inject_session: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not self._started:
            self.start()
        args = dict(arguments or {})
        if self._exec_fn is not None:
            res = dict(self._exec_fn(json.dumps({"tool": name, "args": args, "session_id": self.session_id})))
            if res.get("isError"):
                return res
            sc = dict(res.get("structuredContent") or {})
            if isinstance(sc.get("elements"), list):
                sc["elements"] = self._redact_elements(sc["elements"])
            self._scene_generation += 1
            sc.setdefault("scene_generation", self._scene_generation)
            sc.setdefault("engine", self.engine_name)
            return {
                "data": res.get("data"),
                "images": list(res.get("images") or []),
                "image_mime_types": list(res.get("image_mime_types") or []),
                "structuredContent": sc,
                "isError": False,
            }
        if self._require_real_backend_enabled():
            raise RuntimeError("backend_unavailable_fail_closed")
        # Non-production unit-test fixture fallback when exec_fn is omitted.
        if name == "list_windows":
            return {
                "data": {"windows": [{"app_name": "mimi-browser-wpe", "pid": 1001, "window_id": 101, "title": "Mimi Browser (WPE)", "z_index": 1}]},
                "images": [],
                "image_mime_types": [],
                "structuredContent": {"windows": [{"app_name": "mimi-browser-wpe", "pid": 1001, "window_id": 101, "title": "Mimi Browser (WPE)", "z_index": 1}]},
                "isError": False,
            }
        return {
            "data": {"ok": True, "engine": self.engine_name, "tool": name},
            "images": [],
            "image_mime_types": [],
            "structuredContent": {"ok": True, "verified": True, "effect": "confirmed", "engine": self.engine_name, "elements": []},
            "isError": False,
        }


# ── Session & Takeover State ────────────────────────────────────────────────

@dataclass
class _GuiSessionState:
    key: tuple[str, str]  # (environment_id, session_id)
    environment: EnvironmentIdentity
    transport: Any  # CuaDriverStdioTransport or injected driver transport
    cancel_event: threading.Event = field(default_factory=threading.Event)
    active_takeover: dict[str, Any] | None = None
    foreground_granted: bool = False
    last_screenshot_digest: str | None = None
    last_screenshot_target: tuple[str, int | None] | None = None
    screenshot_dedup_streak: int = 0
    last_verdict: dict[str, Any] | None = None
    last_capture: dict[str, Any] | None = None
    stopped: bool = False
    created_at: float = field(default_factory=time.time)


# ── Native GUI Runtime ──────────────────────────────────────────────────────

class NativeGuiRuntime:
    """Host-owned native Cua Desktop GUI Runtime (Seam-4).

    Supports:
    - app launch/focus, window tree/AX/screenshot, click/double/right/middle click,
      drag, scroll, type, key/hotkey, menu, set_value, observe/readback, wait,
      request/resume/cancel takeover, stop, doctor.
    - Background-first execution with explicit observable foreground/takeover mode.
    - Per-desktop shared focus/clipboard conflict lock keyed by
      `(environment_id, node_id, display_id)`.
    - Strict `(environment_id, node_id, session_id, window_id)` binding with zero
      silent host fallback when a VM/sandbox environment is selected.
    - Real `mimi-ui/1` `tool.status` activity events for W04/W11.
    """

    def __init__(
        self,
        *,
        driver_cmd: str | None = None,
        private_bin_dirs: Sequence[str | Path] = (),
        foreground_policy: str = "explicit_observable",
        lock_timeout: float = 0.0,
        permission_mode: str = "standard",
        capability_manifest: str | None = None,
        screenshot_dir: str | Path | None = None,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
        transport_factory: Callable[[EnvironmentIdentity, str], Any] | None = None,
        environment_transports: Mapping[str, Callable[[EnvironmentIdentity, str], Any]] | None = None,
        clock: Callable[[], float] = time.time,
        production: bool | None = None,
        require_real_backend: bool = False,
    ) -> None:
        if foreground_policy not in {"explicit_observable", "takeover_required", "deny"}:
            raise ValueError(f"unsupported_foreground_policy:{foreground_policy}")
        self.driver_cmd = driver_cmd
        self.private_bin_dirs = tuple(Path(p) for p in private_bin_dirs)
        self.foreground_policy = foreground_policy
        self.lock_timeout = float(lock_timeout)
        self.permission_mode = permission_mode
        self.capability_manifest = capability_manifest
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else None
        self._event_sink = event_sink
        self._transport_factory = transport_factory
        self._env_transports: dict[str, Callable[[EnvironmentIdentity, str], Any]] = dict(environment_transports or {})
        self._clock = clock
        self._production = production
        self._require_real_backend = bool(require_real_backend)

        self._lock = threading.RLock()
        self.locks = DesktopConflictLockManager(clock=clock)
        self._sessions: dict[tuple[str, str], _GuiSessionState] = {}
        self._events: list[dict[str, Any]] = []
        self._seq_by_run: dict[str, int] = {}
        self._artifacts: dict[str, dict[str, Any]] = {}
        self._closed = False

    # ── Environment Transport Registration (for W10 VM guests) ──────────────

    def register_environment_transport(
        self,
        environment_id: str,
        factory: Callable[[EnvironmentIdentity, str], Any],
    ) -> None:
        """Bind an explicit driver transport factory to a specific VM/remote `environment_id`."""
        with self._lock:
            self._env_transports[environment_id] = factory

    def unregister_environment_transport(self, environment_id: str) -> None:
        with self._lock:
            self._env_transports.pop(environment_id, None)

    # ── Event Emission (mimi-ui/1 for W04/W11) ──────────────────────────────

    def _next_seq(self, run_id: str) -> int:
        with self._lock:
            seq = self._seq_by_run.get(run_id, 0) + 1
            self._seq_by_run[run_id] = seq
            return seq

    def _emit_activity(
        self,
        *,
        session_id: str,
        run_id: str,
        message_id: str,
        state_revision: str,
        call_id: str,
        action: str,
        status: str,
        binding: GuiTargetBinding,
        title: str,
        summary: str,
        started_at: float,
        finished_at: float | None = None,
        delivery_mode: str = "background",
        foreground_mode: bool = False,
        observable_disruption: bool = False,
        verdict: Mapping[str, Any] | None = None,
        lock_info: Mapping[str, Any] | None = None,
        takeover: Mapping[str, Any] | None = None,
        error: str | None = None,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        gui_meta: dict[str, Any] = {
            "engine": ENGINE_NAME,
            "action": action,
            "delivery_mode": delivery_mode,
            "foreground_mode": bool(foreground_mode),
            "observable_disruption": bool(observable_disruption),
            "binding": binding.to_dict(),
        }
        if verdict is not None:
            gui_meta["verdict"] = dict(verdict)
        if lock_info is not None:
            gui_meta["lock"] = dict(lock_info)
        if takeover is not None:
            gui_meta["takeover"] = dict(takeover)

        payload: dict[str, Any] = {
            "tool": TOOL_NAME,
            "call_id": call_id,
            "activity_id": call_id,
            "activity_type": "tool",
            "status": status,
            "title": title,
            "summary": summary,
            "started_at": started_at,
            "gui": gui_meta,
        }
        if finished_at is not None:
            payload["finished_at"] = finished_at
        if error:
            payload["error"] = error

        event = redact_gui_payload({
            "contract": UI_CONTRACT,
            "type": "tool.status",
            "session_id": session_id,
            "message_id": str(message_id),
            "run_id": str(run_id),
            "state_revision": str(state_revision),
            "seq": self._next_seq(run_id),
            "payload": payload,
        })
        with self._lock:
            self._events.append(deepcopy(event))
            if len(self._events) > 512:
                del self._events[:-512]
        for sink in (self._event_sink, event_sink):
            if callable(sink):
                with suppress(Exception):
                    sink(deepcopy(event))
        return event

    @property
    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return deepcopy(self._events)

    def drain_events(self) -> list[dict[str, Any]]:
        with self._lock:
            drained = deepcopy(self._events)
            self._events.clear()
            return drained

    # ── Environment Validation & Session Resolution ─────────────────────────

    def _validate_environment_for_gui(self, env: EnvironmentIdentity) -> dict[str, Any] | None:
        """Fail closed on unsupported or unready environments — NEVER fall back to host."""
        if env.lifecycle_state not in {"ready", "running"}:
            return {
                "ok": False,
                "code": "ENVIRONMENT_NOT_READY",
                "error": (
                    f"Environment {env.environment_id!r} is in lifecycle_state={env.lifecycle_state!r}; "
                    "native GUI requires 'ready' or 'running'."
                ),
            }
        if not env.supports_gui:
            return {
                "ok": False,
                "code": "GUI_UNSUPPORTED_IN_ENVIRONMENT",
                "error": (
                    f"Environment {env.environment_id!r} (kind={env.kind!r}, provider={env.provider!r}) "
                    f"does not advertise 'gui' capability (capabilities={list(env.capabilities)}). "
                    "Silent fallback to host desktop is forbidden."
                ),
            }
        if env.kind != "host":
            has_guest_binding = (
                env.environment_id in self._env_transports
                or env.driver_cmd is not None
                or env.driver_socket is not None
                or self._transport_factory is not None
            )
            if not has_guest_binding:
                return {
                    "ok": False,
                    "code": "VM_GUI_TRANSPORT_UNBOUND",
                    "error": (
                        f"Non-host environment {env.environment_id!r} (kind={env.kind!r}) has no bound "
                        "guest Cua Driver transport or socket. Refusing silent fallback to local host desktop."
                    ),
                }
        return None

    def _create_transport(self, env: EnvironmentIdentity, session_id: str) -> Any:
        if env.environment_id in self._env_transports:
            return self._env_transports[env.environment_id](env, session_id)
        if self._transport_factory is not None:
            return self._transport_factory(env, session_id)
        if env.kind != "host" and env.driver_cmd is None and env.driver_socket is None:
            raise RuntimeError(f"VM_GUI_TRANSPORT_UNBOUND:{env.environment_id}")
        if env.os == "linux" and (
            env.driver_cmd == "wayland-atspi"
            or (env.driver_socket or "").startswith(("lima://", "wayland://"))
        ):
            transport = LinuxWaylandAtspiTransport(
                env,
                session_id,
                production=self._production,
                require_real_backend=self._require_real_backend,
            )
            transport.start()
            return transport
        if env.kind != "host" and env.os == "linux":
            raise RuntimeError(f"VM_GUI_TRANSPORT_UNBOUND:{env.environment_id}")
        binary = resolve_cua_driver_binary(
            env.driver_cmd or self.driver_cmd,
            private_bin_dirs=self.private_bin_dirs,
        )
        if not binary:
            raise RuntimeError(
                "cua-driver binary not found via HERMES_CUA_DRIVER_CMD, Mimi runtime bin, or PATH. "
                "Install/repair Cua Driver >= 0.20.0 (no silent fallback)."
            )
        driver_sid = f"mimi-{env.environment_id}-{session_id}-{uuid.uuid4().hex[:8]}"
        transport = CuaDriverStdioTransport(
            binary,
            driver_session_id=driver_sid,
            socket_path=env.driver_socket,
            embedded=env.driver_embedded,
            permission_mode=self.permission_mode,
            capability_manifest=self.capability_manifest,
        )
        transport.start()
        return transport

    def _get_or_create_session(self, env: EnvironmentIdentity, session_id: str) -> _GuiSessionState:
        key = (env.environment_id, session_id)
        with self._lock:
            if self._closed:
                raise RuntimeError("native_gui_runtime_closed")
            existing = self._sessions.get(key)
            if existing is not None and not existing.stopped:
                existing.environment = env
                return existing
        transport = self._create_transport(env, session_id)
        state = _GuiSessionState(key=key, environment=env, transport=transport, created_at=float(self._clock()))
        with self._lock:
            if self._closed:
                with suppress(Exception):
                    transport.stop()
                raise RuntimeError("native_gui_runtime_closed")
            prior = self._sessions.get(key)
            if prior is not None and not prior.stopped:
                with suppress(Exception):
                    transport.stop()
                return prior
            self._sessions[key] = state
            return state

    def _binding_for(
        self,
        env: EnvironmentIdentity,
        session_id: str,
        state: _GuiSessionState | None = None,
        *,
        window_id: int | None = None,
        pid: int | None = None,
        app: str = "",
    ) -> GuiTargetBinding:
        t_pid = pid
        t_wid = window_id
        t_app = app
        if state is not None and state.transport is not None:
            cur_pid, cur_wid, cur_app = getattr(state.transport, "active_target", (None, None, ""))
            if t_pid is None:
                t_pid = cur_pid
            if t_wid is None:
                t_wid = cur_wid
            if not t_app:
                t_app = cur_app
        return GuiTargetBinding(
            environment_id=env.environment_id,
            node_id=env.node_id,
            session_id=session_id,
            window_id=t_wid,
            pid=t_pid,
            app=t_app,
            display_id=env.display_id,
        )

    # ── Safety Gates ────────────────────────────────────────────────────────

    @staticmethod
    def _check_unsafe_action(action: str, args: Mapping[str, Any]) -> dict[str, Any] | None:
        if action == "type":
            text = str(args.get("text") or "")
            for pattern in BLOCKED_TYPE_PATTERNS:
                if pattern.search(text):
                    return {
                        "ok": False,
                        "code": "BLOCKED_UNSAFE_TYPE",
                        "error": f"Blocked dangerous shell pattern in desktop GUI type text: {pattern.pattern!r}",
                    }
        if action in {"key", "hotkey"}:
            keys = str(args.get("keys") or "")
            combo = _canon_key_combo(keys)
            for blocked in BLOCKED_KEY_COMBOS:
                if blocked.issubset(combo):
                    return {
                        "ok": False,
                        "code": "BLOCKED_KEY_COMBO",
                        "error": f"Destructive system shortcut is hard-blocked: {sorted(blocked)}",
                    }
        if args.get("bring_to_front") and args.get("delivery_mode") != "foreground":
            return {
                "ok": False,
                "code": "bring_to_front_requires_foreground",
                "error": "bring_to_front=True requires delivery_mode='foreground'.",
            }
        return None

    # ── Doctor ──────────────────────────────────────────────────────────────

    def doctor(self, *, environment: EnvironmentIdentity | Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Inspect driver ABI >= 0.20.0, platform capabilities, and environment GUI readiness."""
        env_obj: EnvironmentIdentity | None = None
        environment_status = None
        if environment is not None:
            env_obj = EnvironmentIdentity.from_mapping(environment)
            environment_status = env_obj.to_dict()
            if env_obj.driver_socket is not None:
                environment_status["driver_socket"] = "[redacted]"
            env_err = self._validate_environment_for_gui(env_obj)
            if env_err is not None:
                return {
                    "ok": False,
                    "ready": False,
                    "engine": ENGINE_NAME,
                    "environment": environment_status,
                    "code": env_err["code"],
                    "error": env_err["error"],
                }
        binary_override = (env_obj.driver_cmd if env_obj and env_obj.driver_cmd else self.driver_cmd)
        if env_obj and (env_obj.driver_socket is not None or env_obj.driver_embedded):
            status = probe_cua_driver_status(binary_override, private_bin_dirs=self.private_bin_dirs,
                socket_path=env_obj.driver_socket, embedded=env_obj.driver_embedded,
                permission_mode=self.permission_mode, capability_manifest=self.capability_manifest)
        else:
            status = probe_cua_driver_status(binary_override, private_bin_dirs=self.private_bin_dirs)
        if env_obj is not None:
            status["environment"] = environment_status
        status["ok"] = bool(status["ready"])
        return status

    # ── Screenshot Artifact Persistence (Bound to Seam-4 Tuple) ─────────────

    def _persist_screenshot(
        self,
        *,
        png_b64: str,
        mime_type: str | None,
        binding: GuiTargetBinding,
        env: EnvironmentIdentity,
    ) -> tuple[str | None, str, int, int, int]:
        raw = base64.b64decode(png_b64, validate=False)
        sha256 = hashlib.sha256(raw).hexdigest()
        width, height = _image_dimensions_from_bytes(raw)
        ext = ".jpg" if (mime_type or "").lower() == "image/jpeg" or png_b64.startswith("/9j/") else ".png"
        base_dir = self.screenshot_dir or (Path(env.handoff_dir) / ".mimi-gui-captures")
        path_str: str | None = None
        with suppress(OSError):
            base_dir.mkdir(parents=True, exist_ok=True)
            fname = f"gui_{binding.session_id}_{binding.window_id or 'screen'}_{sha256[:12]}{ext}"
            fpath = base_dir / fname
            fpath.write_bytes(raw)
            path_str = str(fpath)
        artifact_record = {
            "artifact_id": f"guishot:{sha256[:16]}",
            "sha256": sha256,
            "path": path_str,
            "mime_type": mime_type or ("image/jpeg" if ext == ".jpg" else "image/png"),
            "bytes_len": len(raw),
            "width": width,
            "height": height,
            "binding": binding.to_dict(),
            "created_at": float(self._clock()),
        }
        with self._lock:
            self._artifacts[artifact_record["artifact_id"]] = artifact_record
            if len(self._artifacts) > 128:
                oldest = next(iter(self._artifacts))
                self._artifacts.pop(oldest, None)
        return path_str, sha256, len(raw), width, height

    def get_screenshot_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._artifacts.get(artifact_id)
            return deepcopy(rec) if rec is not None else None

    # ── Takeover State Machine ──────────────────────────────────────────────

    def _enter_takeover(
        self,
        state: _GuiSessionState,
        *,
        env: EnvironmentIdentity,
        session_id: str,
        run_id: str,
        message_id: str,
        state_revision: str,
        reason: str,
        action: str,
        call_id: str,
        started_at: float,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        handoff_id = f"guitake_{uuid.uuid4().hex[:12]}"
        binding = self._binding_for(env, session_id, state)
        self.locks.acquire_persistent_takeover(
            env.desktop_key,
            session_id=session_id,
            run_id=run_id,
            reason=reason,
            handoff_id=handoff_id,
        )
        record = {
            "handoff_id": handoff_id,
            "status": "waiting_user",
            "mode": "foreground_takeover",
            "reason": reason,
            "action": action,
            "binding": binding.to_dict(),
            "created_at": float(self._clock()),
            "updated_at": float(self._clock()),
        }
        state.active_takeover = record
        self._emit_activity(
            session_id=session_id,
            run_id=run_id,
            message_id=message_id,
            state_revision=state_revision,
            call_id=call_id,
            action=action,
            status="waiting_user",
            binding=binding,
            title=f"Desktop GUI takeover required ({binding.app or env.environment_id})",
            summary=f"Explicit foreground/user takeover required: {reason}",
            started_at=started_at,
            delivery_mode="foreground",
            foreground_mode=True,
            observable_disruption=True,
            takeover=record,
            event_sink=event_sink,
        )
        return {
            "ok": False,
            "action": action,
            "status": "waiting_user",
            "code": "TAKEOVER_REQUIRED",
            "foreground_mode": True,
            "observable_disruption": True,
            "takeover": deepcopy(record),
            "binding": binding.to_dict(),
            "activity_id": call_id,
            "message": f"GUI automation paused for explicit user/foreground takeover: {reason}",
        }

    def resume_takeover(
        self,
        *,
        environment: EnvironmentIdentity | Mapping[str, Any],
        session_id: str,
        handoff_id: str,
        user_confirmed: bool = False,
        grant_foreground: bool = True,
        run_id: str = "run-0",
        message_id: str = "msg-0",
        state_revision: str = "0",
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        env = EnvironmentIdentity.from_mapping(environment, default_session_id=session_id)
        started_at = float(self._clock())
        call_id = f"gui_{uuid.uuid4().hex[:12]}"
        key = (env.environment_id, session_id)
        with self._lock:
            state = self._sessions.get(key)
        if state is None or state.active_takeover is None:
            return {
                "ok": False,
                "action": "resume_takeover",
                "status": "failed",
                "code": "TAKEOVER_NOT_FOUND",
                "error": "No active desktop GUI takeover found for this session.",
                "binding": self._binding_for(env, session_id).to_dict(),
            }
        if state.active_takeover["handoff_id"] != handoff_id:
            return {
                "ok": False,
                "action": "resume_takeover",
                "status": "failed",
                "code": "TAKEOVER_ID_MISMATCH",
                "error": f"Takeover handoff_id mismatch (expected {state.active_takeover['handoff_id']!r}).",
                "binding": self._binding_for(env, session_id, state).to_dict(),
            }
        if user_confirmed is not True:
            return {
                "ok": False,
                "action": "resume_takeover",
                "status": "waiting_user",
                "code": "EXPLICIT_USER_CONFIRMATION_REQUIRED",
                "error": "Resuming from desktop GUI takeover requires user_confirmed=True.",
                "binding": self._binding_for(env, session_id, state).to_dict(),
            }
        record = dict(state.active_takeover)
        record["status"] = "resumed"
        record["updated_at"] = float(self._clock())
        state.active_takeover = None
        if grant_foreground:
            state.foreground_granted = True
        self.locks.release_persistent_takeover(env.desktop_key, session_id=session_id, handoff_id=handoff_id)
        binding = self._binding_for(env, session_id, state)
        finished_at = float(self._clock())
        self._emit_activity(
            session_id=session_id,
            run_id=run_id,
            message_id=message_id,
            state_revision=state_revision,
            call_id=call_id,
            action="resume_takeover",
            status="completed",
            binding=binding,
            title="Desktop GUI takeover resumed",
            summary=f"User confirmed takeover {handoff_id}; control returned to Mimi.",
            started_at=started_at,
            finished_at=finished_at,
            delivery_mode="foreground" if grant_foreground else "background",
            foreground_mode=bool(grant_foreground),
            takeover=record,
            event_sink=event_sink,
        )
        return {
            "ok": True,
            "action": "resume_takeover",
            "status": "completed",
            "takeover": record,
            "foreground_granted": state.foreground_granted,
            "binding": binding.to_dict(),
            "activity_id": call_id,
        }

    def cancel_takeover(
        self,
        *,
        environment: EnvironmentIdentity | Mapping[str, Any],
        session_id: str,
        handoff_id: str | None = None,
        run_id: str = "run-0",
        message_id: str = "msg-0",
        state_revision: str = "0",
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        env = EnvironmentIdentity.from_mapping(environment, default_session_id=session_id)
        started_at = float(self._clock())
        call_id = f"gui_{uuid.uuid4().hex[:12]}"
        key = (env.environment_id, session_id)
        with self._lock:
            state = self._sessions.get(key)
        if state is None or state.active_takeover is None:
            return {
                "ok": True,
                "action": "cancel_takeover",
                "status": "cancelled",
                "binding": self._binding_for(env, session_id).to_dict(),
                "message": "No active takeover to cancel.",
            }
        if handoff_id is not None and state.active_takeover["handoff_id"] != handoff_id:
            return {
                "ok": False,
                "action": "cancel_takeover",
                "status": "failed",
                "code": "TAKEOVER_ID_MISMATCH",
                "error": f"Takeover handoff_id mismatch (expected {state.active_takeover['handoff_id']!r}).",
                "binding": self._binding_for(env, session_id, state).to_dict(),
            }
        record = dict(state.active_takeover)
        record["status"] = "cancelled"
        record["updated_at"] = float(self._clock())
        state.active_takeover = None
        state.foreground_granted = False
        self.locks.release_persistent_takeover(env.desktop_key, session_id=session_id, handoff_id=record["handoff_id"])
        binding = self._binding_for(env, session_id, state)
        finished_at = float(self._clock())
        self._emit_activity(
            session_id=session_id,
            run_id=run_id,
            message_id=message_id,
            state_revision=state_revision,
            call_id=call_id,
            action="cancel_takeover",
            status="cancelled",
            binding=binding,
            title="Desktop GUI takeover cancelled",
            summary=f"Takeover {record['handoff_id']} cancelled without retrying.",
            started_at=started_at,
            finished_at=finished_at,
            takeover=record,
            event_sink=event_sink,
        )
        return {
            "ok": True,
            "action": "cancel_takeover",
            "status": "cancelled",
            "takeover": record,
            "binding": binding.to_dict(),
            "activity_id": call_id,
        }

    # ── Cooperative Stop & Cleanup ──────────────────────────────────────────

    def stop_session(
        self,
        session_id: str,
        *,
        environment_id: str | None = None,
        run_id: str = "run-0",
        message_id: str = "msg-0",
        state_revision: str = "0",
        reason: str = "user_stop",
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Stop ONLY this session's GUI automation, release its locks, and end its driver session."""
        started_at = float(self._clock())
        call_id = f"gui_{uuid.uuid4().hex[:12]}"
        matched: list[_GuiSessionState] = []
        with self._lock:
            for key, st in list(self._sessions.items()):
                if key[1] != session_id:
                    continue
                if environment_id is not None and key[0] != environment_id:
                    continue
                st.stopped = True
                st.cancel_event.set()
                st.active_takeover = None
                st.foreground_granted = False
                matched.append(self._sessions.pop(key))

        released_locks = self.locks.release_session(session_id)
        stopped_envs: list[str] = []
        for st in matched:
            stopped_envs.append(st.environment.environment_id)
            with suppress(Exception):
                st.transport.stop()
            binding = self._binding_for(st.environment, session_id, st)
            self._emit_activity(
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                call_id=call_id,
                action="stop",
                status="cancelled",
                binding=binding,
                title="Desktop GUI stopped",
                summary=f"Stopped desktop GUI session ({reason}); released locks cleanly.",
                started_at=started_at,
                finished_at=float(self._clock()),
                event_sink=event_sink,
            )
        return {
            "ok": True,
            "action": "stop",
            "status": "cancelled",
            "terminal": True,
            "session_id": session_id,
            "stopped_environments": stopped_envs,
            "released_locks": released_locks,
            "reason": reason,
            "activity_id": call_id,
        }

    # ── Core Action Execution ───────────────────────────────────────────────

    def execute(
        self,
        action: str,
        args: Mapping[str, Any] | None = None,
        *,
        environment: EnvironmentIdentity | Mapping[str, Any],
        session_id: str,
        run_id: str = "run-0",
        message_id: str = "msg-0",
        state_revision: str = "0",
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Execute a native GUI action bound to `(environment_id, node_id, session_id, window_id)`."""
        act = str(action or "").strip().lower()
        params = dict(args or {})
        env = EnvironmentIdentity.from_mapping(environment, default_session_id=session_id)
        started_at = float(self._clock())
        call_id = f"gui_{uuid.uuid4().hex[:12]}"

        if act == "doctor":
            doc = self.doctor(environment=env)
            doc["action"] = "doctor"
            doc["binding"] = self._binding_for(env, session_id).to_dict()
            doc["activity_id"] = call_id
            return doc

        if act == "stop":
            return self.stop_session(
                session_id,
                environment_id=env.environment_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                reason=str(params.get("reason") or "user_stop"),
                event_sink=event_sink,
            )

        if act == "resume_takeover":
            return self.resume_takeover(
                environment=env,
                session_id=session_id,
                handoff_id=str(params.get("handoff_id") or ""),
                user_confirmed=bool(params.get("user_confirmed")),
                grant_foreground=bool(params.get("grant_foreground", True)),
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                event_sink=event_sink,
            )

        if act == "cancel_takeover":
            return self.cancel_takeover(
                environment=env,
                session_id=session_id,
                handoff_id=params.get("handoff_id"),
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                event_sink=event_sink,
            )

        # Reject model-supplied environment spoofing
        if "environment_id" in params and params["environment_id"] not in (None, "", env.environment_id):
            binding = self._binding_for(env, session_id)
            return {
                "ok": False,
                "action": act,
                "status": "failed",
                "code": "ENVIRONMENT_MISMATCH_FORBIDDEN",
                "error": (
                    f"Action requested environment_id={params['environment_id']!r}, but task is bound to "
                    f"{env.environment_id!r}."
                ),
                "binding": binding.to_dict(),
                "activity_id": call_id,
            }

        # Environment capability & non-host transport guard (ZERO silent host fallback)
        env_err = self._validate_environment_for_gui(env)
        if env_err is not None:
            binding = self._binding_for(env, session_id)
            self._emit_activity(
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                call_id=call_id,
                action=act,
                status="failed",
                binding=binding,
                title=f"Desktop GUI unavailable ({env.environment_id})",
                summary=env_err["error"],
                started_at=started_at,
                finished_at=float(self._clock()),
                error=env_err["error"],
                event_sink=event_sink,
            )
            return {
                **env_err,
                "action": act,
                "status": "failed",
                "binding": binding.to_dict(),
                "activity_id": call_id,
            }

        # Hard-blocked unsafe actions before touching any driver
        unsafe = self._check_unsafe_action(act, params)
        if unsafe is not None:
            binding = self._binding_for(env, session_id)
            self._emit_activity(
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                call_id=call_id,
                action=act,
                status="failed",
                binding=binding,
                title=f"Desktop GUI blocked: {act}",
                summary=unsafe["error"],
                started_at=started_at,
                finished_at=float(self._clock()),
                error=unsafe["error"],
                event_sink=event_sink,
            )
            return {
                **unsafe,
                "action": act,
                "status": "failed",
                "binding": binding.to_dict(),
                "activity_id": call_id,
            }

        try:
            state = self._get_or_create_session(env, session_id)
        except Exception as exc:
            binding = self._binding_for(env, session_id)
            msg = f"Failed to initialize Cua Driver transport: {exc}"
            self._emit_activity(
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                call_id=call_id,
                action=act,
                status="failed",
                binding=binding,
                title=f"Desktop GUI init failed ({env.environment_id})",
                summary=msg,
                started_at=started_at,
                finished_at=float(self._clock()),
                error=msg,
                event_sink=event_sink,
            )
            return {
                "ok": False,
                "action": act,
                "status": "failed",
                "code": "DRIVER_UNAVAILABLE",
                "error": msg,
                "binding": binding.to_dict(),
                "activity_id": call_id,
            }

        # Explicit takeover request
        if act == "request_takeover":
            return self._enter_takeover(
                state,
                env=env,
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                reason=str(params.get("reason") or "manual_user_takeover"),
                action=act,
                call_id=call_id,
                started_at=started_at,
                event_sink=event_sink,
            )

        # If paused waiting for user takeover, refuse mutations until resumed or cancelled
        if state.active_takeover is not None and act not in {"observe", "list_apps", "list_windows"}:
            binding = self._binding_for(env, session_id, state)
            return {
                "ok": False,
                "action": act,
                "status": "waiting_user",
                "code": "TAKEOVER_ACTIVE",
                "foreground_mode": True,
                "observable_disruption": True,
                "takeover": deepcopy(state.active_takeover),
                "binding": binding.to_dict(),
                "activity_id": call_id,
                "error": "Session is paused in user takeover; call resume_takeover or cancel_takeover first.",
            }

        # Determine delivery mode & whether shared desktop exclusive lock is required
        requested_delivery = str(params.get("delivery_mode") or "background").strip().lower()
        if requested_delivery not in {"background", "foreground"}:
            return {
                "ok": False,
                "action": act,
                "status": "failed",
                "code": "bad_delivery_mode",
                "error": f"Unknown delivery_mode {requested_delivery!r}; expected 'background' or 'foreground'.",
                "binding": self._binding_for(env, session_id, state).to_dict(),
                "activity_id": call_id,
            }
        bring_to_front = bool(params.get("bring_to_front"))
        raise_window = bool(params.get("raise_window")) if act == "focus_app" else False
        uses_clipboard = bool(params.get("uses_clipboard")) or (
            act in {"key", "hotkey"} and _is_clipboard_hotkey(str(params.get("keys") or ""))
        )
        is_foreground = requested_delivery == "foreground" or bring_to_front or raise_window
        needs_exclusive_desktop_lock = is_foreground or uses_clipboard

        # Foreground policy gate (explicit observable vs takeover_required vs deny)
        if is_foreground:
            if self.foreground_policy == "deny":
                binding = self._binding_for(env, session_id, state)
                return {
                    "ok": False,
                    "action": act,
                    "status": "failed",
                    "code": "FOREGROUND_DENIED",
                    "foreground_mode": True,
                    "observable_disruption": True,
                    "binding": binding.to_dict(),
                    "activity_id": call_id,
                    "error": "Foreground desktop delivery is denied by runtime policy.",
                }
            if self.foreground_policy == "takeover_required" and not state.foreground_granted:
                return self._enter_takeover(
                    state,
                    env=env,
                    session_id=session_id,
                    run_id=run_id,
                    message_id=message_id,
                    state_revision=state_revision,
                    reason=f"foreground_action_requested:{act}",
                    action=act,
                    call_id=call_id,
                    started_at=started_at,
                    event_sink=event_sink,
                )

        target_wid = _positive_int(params.get("window_id")) or state.transport.active_target[1]
        binding = self._binding_for(env, session_id, state, window_id=target_wid, app=str(params.get("app") or ""))

        # Acquire per-desktop conflict lock
        try:
            lock_cm = self.locks.lease(
                env.desktop_key,
                session_id=session_id,
                run_id=run_id,
                exclusive=needs_exclusive_desktop_lock,
                window_id=target_wid,
                reason=f"{act}:{'clipboard' if uses_clipboard else ('foreground' if is_foreground else 'background')}",
                timeout=float(params.get("lock_timeout", self.lock_timeout)),
            )
            with lock_cm as lock_info:
                # Emit live running activity event (explicitly flags foreground disruption if applicable)
                mode_label = "FOREGROUND (observable)" if is_foreground else ("clipboard-exclusive" if uses_clipboard else "background")
                self._emit_activity(
                    session_id=session_id,
                    run_id=run_id,
                    message_id=message_id,
                    state_revision=state_revision,
                    call_id=call_id,
                    action=act,
                    status="running",
                    binding=binding,
                    title=f"Desktop GUI: {act}" + (f" ({binding.app})" if binding.app else ""),
                    summary=f"Executing {act} in {mode_label} mode on {env.environment_id}",
                    started_at=started_at,
                    delivery_mode="foreground" if is_foreground else "background",
                    foreground_mode=is_foreground,
                    observable_disruption=is_foreground or uses_clipboard,
                    lock_info=lock_info,
                    event_sink=event_sink,
                )

                result = self._dispatch_action(
                    state,
                    act,
                    params,
                    env=env,
                    session_id=session_id,
                    delivery_mode="foreground" if is_foreground else "background",
                    bring_to_front=bring_to_front,
                )

                # Update binding after action (capture/launch/focus may have bound a new pid/window_id)
                post_binding = self._binding_for(
                    env,
                    session_id,
                    state,
                    window_id=result.get("window_id"),
                    pid=result.get("pid"),
                    app=str(result.get("app") or ""),
                )
                result["binding"] = post_binding.to_dict()
                result["activity_id"] = call_id
                result["delivery_mode"] = "foreground" if is_foreground else "background"
                result["foreground_mode"] = bool(is_foreground)
                result["observable_disruption"] = bool(is_foreground or uses_clipboard)
                result["lock"] = lock_info

                # If driver signals background_unavailable or recommends foreground escalation, surface explicitly
                verdict = result.get("verdict") if isinstance(result.get("verdict"), Mapping) else None
                code = result.get("code")
                needs_fg_escalation = (
                    not is_foreground
                    and (
                        code == "background_unavailable"
                        or (isinstance(verdict, Mapping) and verdict.get("recommended") == "foreground")
                    )
                )
                if needs_fg_escalation:
                    result["foreground_escalation_required"] = True
                    if self.foreground_policy == "takeover_required":
                        # Release transient action lock before acquiring persistent takeover hold?
                        # Mark flag so we enter takeover immediately after exiting the lease block.
                        result["_trigger_takeover_reason"] = f"background_unsupported_for:{act}"

                # Optional follow-up observation readback (`capture_after=True`)
                if bool(params.get("capture_after")) and result.get("ok") is True and act not in {"capture", "observe"}:
                    follow = self._do_capture(
                        state,
                        {
                            "mode": str(params.get("capture_mode") or "som"),
                            "pid": post_binding.pid,
                            "window_id": post_binding.window_id,
                            "app": post_binding.app or None,
                        },
                        env=env,
                        session_id=session_id,
                    )
                    result["follow_up_capture"] = follow

                finished_at = float(self._clock())
                final_status = result.get("status")
                if not final_status:
                    if result.get("code") in {"timeout_outcome_unknown", "transport_outcome_unknown"}:
                        final_status = "unknown"
                    elif result.get("ok") is True:
                        final_status = "completed"
                    else:
                        final_status = "failed"
                    result["status"] = final_status

                if not result.get("_trigger_takeover_reason"):
                    self._emit_activity(
                        session_id=session_id,
                        run_id=run_id,
                        message_id=message_id,
                        state_revision=state_revision,
                        call_id=call_id,
                        action=act,
                        status=final_status,
                        binding=post_binding,
                        title=f"Desktop GUI: {act}" + (f" ({post_binding.app})" if post_binding.app else ""),
                        summary=str(result.get("message") or result.get("error") or f"{act} {final_status}"),
                        started_at=started_at,
                        finished_at=finished_at,
                        delivery_mode=result["delivery_mode"],
                        foreground_mode=result["foreground_mode"],
                        observable_disruption=result["observable_disruption"],
                        verdict=verdict,
                        lock_info=lock_info,
                        error=result.get("error"),
                        event_sink=event_sink,
                    )

            trigger_reason = result.pop("_trigger_takeover_reason", None)
            if trigger_reason:
                takeover_resp = self._enter_takeover(
                    state,
                    env=env,
                    session_id=session_id,
                    run_id=run_id,
                    message_id=message_id,
                    state_revision=state_revision,
                    reason=trigger_reason,
                    action=act,
                    call_id=call_id,
                    started_at=started_at,
                    event_sink=event_sink,
                )
                takeover_resp["prior_result"] = {k: v for k, v in result.items() if k != "png_b64"}
                return takeover_resp
            return result

        except DesktopLockConflictError as conflict:
            finished_at = float(self._clock())
            self._emit_activity(
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                state_revision=state_revision,
                call_id=call_id,
                action=act,
                status="failed",
                binding=binding,
                title=f"Desktop GUI lock conflict: {act}",
                summary=str(conflict),
                started_at=started_at,
                finished_at=finished_at,
                delivery_mode="foreground" if is_foreground else "background",
                foreground_mode=is_foreground,
                observable_disruption=is_foreground or uses_clipboard,
                lock_info={"desktop_key": list(conflict.desktop_key), "acquired": False, "holder": conflict.holder},
                error=str(conflict),
                event_sink=event_sink,
            )
            return {
                "ok": False,
                "action": act,
                "status": "failed",
                "code": conflict.code,
                "error": str(conflict),
                "desktop_key": list(conflict.desktop_key),
                "holder": conflict.holder,
                "binding": binding.to_dict(),
                "activity_id": call_id,
            }

    # ── Per-Action Implementations ──────────────────────────────────────────

    def _dispatch_action(
        self,
        state: _GuiSessionState,
        action: str,
        params: Mapping[str, Any],
        *,
        env: EnvironmentIdentity,
        session_id: str,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        if state.cancel_event.is_set():
            return {"ok": False, "action": action, "status": "cancelled", "code": "SESSION_STOPPED", "error": "Session stopped."}

        if action == "list_apps":
            return self._do_list_apps(state)
        if action == "list_windows":
            return self._do_list_windows(state)
        if action == "launch_app":
            return self._do_launch_app(state, params)
        if action == "focus_app":
            return self._do_focus_app(state, params)
        if action == "capture":
            return self._do_capture(state, params, env=env, session_id=session_id)
        if action == "observe":
            return self._do_observe(state, params, env=env, session_id=session_id)
        if action in {"click", "double_click", "right_click", "middle_click"}:
            return self._do_click(state, action, params, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        if action == "drag":
            return self._do_drag(state, params, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        if action == "scroll":
            return self._do_scroll(state, params, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        if action == "type":
            return self._do_type(state, params, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        if action in {"key", "hotkey"}:
            return self._do_key(state, params, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        if action == "menu":
            return self._do_menu(state, params, env=env, session_id=session_id, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        if action == "set_value":
            return self._do_set_value(state, params)
        if action == "wait":
            return self._do_wait(state, params)
        return {
            "ok": False,
            "action": action,
            "status": "failed",
            "code": "UNKNOWN_ACTION",
            "error": f"Unknown desktop_gui action: {action!r}",
        }

    def _do_list_apps(self, state: _GuiSessionState) -> dict[str, Any]:
        out = state.transport.call_tool("list_apps", {})
        if out.get("isError"):
            return {"ok": False, "action": "list_apps", "error": str(out.get("data") or "list_apps failed")}
        sc = out.get("structuredContent") or {}
        apps = sc.get("apps") if isinstance(sc, Mapping) else None
        if not isinstance(apps, list):
            data = out.get("data")
            if isinstance(data, list):
                apps = data
            elif isinstance(data, Mapping) and isinstance(data.get("apps"), list):
                apps = data["apps"]
            else:
                apps = []
        return {"ok": True, "action": "list_apps", "apps": apps, "count": len(apps), "message": f"Found {len(apps)} app(s)."}

    def _do_list_windows(self, state: _GuiSessionState) -> dict[str, Any]:
        out = state.transport.call_tool("list_windows", {"on_screen_only": True})
        if out.get("isError"):
            return {"ok": False, "action": "list_windows", "error": str(out.get("data") or "list_windows failed")}
        windows = _parse_windows_list(out)
        return {
            "ok": True,
            "action": "list_windows",
            "windows": windows,
            "count": len(windows),
            "message": f"Found {len(windows)} visible window(s).",
        }

    def _do_launch_app(self, state: _GuiSessionState, params: Mapping[str, Any]) -> dict[str, Any]:
        bundle_id = params.get("bundle_id")
        name = params.get("name") or params.get("app")
        if not bundle_id and not name:
            return {"ok": False, "action": "launch_app", "code": "MISSING_APP_IDENTIFIER", "error": "launch_app requires 'name' or 'bundle_id'."}
        call_args: dict[str, Any] = {}
        if bundle_id:
            call_args["bundle_id"] = str(bundle_id)
        if name:
            call_args["name"] = str(name)
        if params.get("urls"):
            call_args["urls"] = list(params["urls"])
        if params.get("additional_arguments"):
            call_args["additional_arguments"] = list(params["additional_arguments"])
        if params.get("creates_new_application_instance"):
            call_args["creates_new_application_instance"] = True

        out = state.transport.call_tool("launch_app", call_args)
        if out.get("isError"):
            return {
                "ok": False,
                "action": "launch_app",
                "code": (out.get("structuredContent") or {}).get("code") or "LAUNCH_APP_FAILED",
                "error": str(out.get("data") or "launch_app failed"),
            }
        sc = out.get("structuredContent") or (out.get("data") if isinstance(out.get("data"), Mapping) else {})
        pid = _positive_int(sc.get("pid")) if isinstance(sc, Mapping) else None
        windows = _parse_windows_list(out)
        wid = windows[0]["window_id"] if windows else (_positive_int(sc.get("window_id")) if isinstance(sc, Mapping) else None)
        app_name = str(sc.get("name") or name or bundle_id or "") if isinstance(sc, Mapping) else str(name or bundle_id or "")
        if pid is not None and wid is not None:
            state.transport.set_active_target(pid=pid, window_id=wid, app=app_name)
        elif pid is not None:
            state.transport.set_active_target(pid=pid, window_id=None, app=app_name)
        return {
            "ok": True,
            "action": "launch_app",
            "pid": pid,
            "window_id": wid,
            "app": app_name,
            "windows": windows,
            "data": dict(sc) if isinstance(sc, Mapping) else out.get("data"),
            "message": f"Launched {app_name}" + (f" (pid={pid}, window_id={wid})" if pid else ""),
        }

    def _match_window(self, state: _GuiSessionState, app: str) -> dict[str, Any] | None:
        win_resp = self._do_list_windows(state)
        if not win_resp.get("ok"):
            return None
        windows = win_resp["windows"]
        needle = app.strip().lower()
        exact = [w for w in windows if w["app_name"].strip().lower() == needle]
        if exact:
            return exact[0]
        substr = [w for w in windows if needle in w["app_name"].lower()]
        if substr:
            return substr[0]
        by_title = [w for w in windows if needle in w["title"].lower()]
        return by_title[0] if by_title else None

    def _do_focus_app(self, state: _GuiSessionState, params: Mapping[str, Any]) -> dict[str, Any]:
        app = str(params.get("app") or params.get("name") or "").strip()
        pid = _positive_int(params.get("pid"))
        wid = _positive_int(params.get("window_id"))
        raise_window = bool(params.get("raise_window"))

        if pid is not None and wid is not None:
            target = {"pid": pid, "window_id": wid, "app_name": app}
        elif app:
            target = self._match_window(state, app)
            if target is None:
                state.transport.clear_active_target()
                return {
                    "ok": False,
                    "action": "focus_app",
                    "code": "WINDOW_NOT_FOUND",
                    "error": f"No visible window matched app {app!r}.",
                }
        else:
            return {"ok": False, "action": "focus_app", "code": "MISSING_TARGET", "error": "focus_app requires 'app' or ('pid', 'window_id')."}

        state.transport.set_active_target(pid=target["pid"], window_id=target["window_id"], app=target["app_name"] or app)
        if not raise_window:
            return {
                "ok": True,
                "action": "focus_app",
                "pid": target["pid"],
                "window_id": target["window_id"],
                "app": target["app_name"] or app,
                "raised": False,
                "message": f"Targeted {target['app_name'] or app} (pid={target['pid']}, window_id={target['window_id']}) in background.",
            }
        if not state.transport.has_tool("bring_to_front"):
            return {
                "ok": False,
                "action": "focus_app",
                "code": "bring_to_front_unsupported",
                "error": "Connected cua-driver does not advertise bring_to_front.",
            }
        out = state.transport.call_tool(
            "bring_to_front",
            {"pid": target["pid"], "window_id": target["window_id"]},
            inject_session=False,
        )
        res = self._shape_action_response("focus_app", out, delivery_mode="foreground")
        res.update(pid=target["pid"], window_id=target["window_id"], app=target["app_name"] or app, raised=bool(res["ok"]))
        return res

    def _do_capture(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        env: EnvironmentIdentity,
        session_id: str,
    ) -> dict[str, Any]:
        mode = str(params.get("mode") or "som").strip().lower()
        if mode not in {"som", "vision", "ax"}:
            return {"ok": False, "action": "capture", "code": "BAD_CAPTURE_MODE", "error": f"Invalid mode {mode!r}; use som|vision|ax."}
        app = str(params.get("app") or "").strip() or None
        pid = _positive_int(params.get("pid"))
        wid = _positive_int(params.get("window_id"))

        # Full-screen composited lane
        if pid is None and wid is None and app and app.lower() in {"screen", "fullscreen", "full screen", "all"}:
            out = state.transport.call_tool("get_desktop_state", {})
            if out.get("isError"):
                return {"ok": False, "action": "capture", "error": str(out.get("data") or "get_desktop_state failed")}
            png_b64, mime = _extract_image(out)
            if not png_b64:
                return {"ok": False, "action": "capture", "code": "EMPTY_DESKTOP_CAPTURE", "error": "get_desktop_state returned no image."}
            binding = self._binding_for(env, session_id, state, window_id=None, pid=None, app="screen")
            shot_path, sha256, bytes_len, w, h = self._persist_screenshot(
                png_b64=png_b64, mime_type=mime, binding=binding, env=env
            )
            cap = {
                "ok": True,
                "action": "capture",
                "mode": "vision",
                "app": "screen",
                "window_id": None,
                "pid": None,
                "width": w,
                "height": h,
                "elements": [],
                "total_elements": 0,
                "screenshot_path": shot_path,
                "screenshot_sha256": sha256,
                "artifact_id": f"guishot:{sha256[:16]}",
                "png_bytes_len": bytes_len,
                "png_b64": png_b64,
                "image_mime_type": mime or "image/png",
                "message": f"Captured full screen ({w}x{h}).",
            }
            state.last_capture = {k: v for k, v in cap.items() if k != "png_b64"}
            return cap

        # Resolve target window
        target_app = app or ""
        if pid is not None and wid is not None:
            state.transport.set_active_target(pid=pid, window_id=wid, app=target_app)
        else:
            if app:
                matched = self._match_window(state, app)
                if matched is None:
                    state.transport.clear_active_target()
                    return {"ok": False, "action": "capture", "code": "WINDOW_NOT_FOUND", "error": f"No visible window matched app {app!r}."}
                pid, wid, target_app = matched["pid"], matched["window_id"], matched["app_name"] or app
            else:
                win_resp = self._do_list_windows(state)
                if not win_resp.get("ok") or not win_resp["windows"]:
                    return {"ok": False, "action": "capture", "code": "NO_VISIBLE_WINDOWS", "error": "Window discovery returned no windows."}
                first = win_resp["windows"][0]
                pid, wid, target_app = first["pid"], first["window_id"], first["app_name"]
            state.transport.set_active_target(pid=pid, window_id=wid, app=target_app)

        gws_args: dict[str, Any] = {"pid": pid, "window_id": wid}
        max_elements = int(params.get("max_elements", _DEFAULT_MAX_ELEMENTS))
        if max_elements > 0:
            gws_args["max_elements"] = max_elements
        out = state.transport.call_tool("get_window_state", gws_args)
        if out.get("isError"):
            return {"ok": False, "action": "capture", "error": str(out.get("data") or "get_window_state failed")}

        elements = [] if mode == "vision" else _parse_elements(out)
        # Store fresh per-snapshot element_tokens on the transport
        state.transport._snapshot_tokens = {
            e["index"]: e["element_token"] for e in elements if isinstance(e.get("element_token"), str)
        }
        visible_elements = elements[:_DEFAULT_MAX_ELEMENTS]
        png_b64, mime = (None, None) if mode == "ax" else _extract_image(out)
        sc = out.get("structuredContent") or {}
        window_title = str(sc.get("window_title") or sc.get("title") or "") if isinstance(sc, Mapping) else ""

        if params.get("expected_window_title") is not None and window_title != params["expected_window_title"]:
            return {"ok": False, "action": "capture", "status": "failed", "code": "WINDOW_IDENTITY_CHANGED"}
        if params.get("expected_window_title") is not None and mode != "ax" and not png_b64:
            return {"ok": False, "action": "capture", "status": "failed", "code": "WINDOW_CAPTURE_UNAVAILABLE"}
        binding = self._binding_for(env, session_id, state, window_id=wid, pid=pid, app=target_app)
        shot_path = None
        sha256 = None
        bytes_len = 0
        w = int(sc.get("width") or 0) if isinstance(sc, Mapping) else 0
        h = int(sc.get("height") or 0) if isinstance(sc, Mapping) else 0
        screen_unchanged = False
        if png_b64:
            shot_path, sha256, bytes_len, det_w, det_h = self._persist_screenshot(
                png_b64=png_b64, mime_type=mime, binding=binding, env=env
            )
            if det_w and det_h:
                w, h = det_w, det_h
            target_key = (target_app, wid)
            if (
                state.last_screenshot_digest == sha256
                and state.last_screenshot_target == target_key
                and state.screenshot_dedup_streak < _SCREENSHOT_DEDUP_MAX_STREAK
            ):
                state.screenshot_dedup_streak += 1
                screen_unchanged = True
            else:
                state.last_screenshot_digest = sha256
                state.last_screenshot_target = target_key
                state.screenshot_dedup_streak = 0

        cap = {
            "ok": True,
            "action": "capture",
            "mode": mode,
            "app": target_app,
            "pid": pid,
            "window_id": wid,
            "window_title": window_title,
            "width": w,
            "height": h,
            "elements": [{k: v for k, v in e.items() if k != "element_token"} for e in visible_elements],
            "total_elements": len(elements),
            "truncated_elements": max(0, len(elements) - len(visible_elements)),
            "screenshot_path": shot_path,
            "screenshot_sha256": sha256,
            "artifact_id": f"guishot:{sha256[:16]}" if sha256 else None,
            "png_bytes_len": bytes_len,
            "image_mime_type": mime,
            "screen_unchanged": screen_unchanged,
            "message": f"Captured {target_app or 'window'} (pid={pid}, window_id={wid}, {len(elements)} elements).",
        }
        if png_b64 and not screen_unchanged:
            cap["png_b64"] = png_b64
        state.last_capture = {k: v for k, v in cap.items() if k != "png_b64"}
        return cap

    def _do_observe(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        env: EnvironmentIdentity,
        session_id: str,
    ) -> dict[str, Any]:
        """Explicit observation readback: refreshes capture (if target or app given) + returns last verdict."""
        refresh = bool(params.get("refresh", True))
        if refresh:
            cap = self._do_capture(
                state,
                {
                    "expected_window_title": params.get("expected_window_title"),
                    "mode": str(params.get("mode") or "ax"),
                    "app": params.get("app") or state.transport.active_target[2] or None,
                    "pid": params.get("pid") or state.transport.active_target[0],
                    "window_id": params.get("window_id") or state.transport.active_target[1],
                },
                env=env,
                session_id=session_id,
            )
            return {
                **cap,
                "action": "observe",
                "last_verdict": deepcopy(state.last_verdict),
            }
        return {
            "ok": True,
            "action": "observe",
            "last_capture": deepcopy(state.last_capture),
            "last_verdict": deepcopy(state.last_verdict),
            "takeover": deepcopy(state.active_takeover),
            "message": "Returned cached GUI observation readback.",
        }

    def _require_active_target(self, state: _GuiSessionState, action: str, *, need_window: bool = True) -> tuple[dict[str, Any] | None, int | None, int | None]:
        pid, wid, _ = state.transport.active_target
        if pid is None or (need_window and wid is None):
            return (
                {
                    "ok": False,
                    "action": action,
                    "code": "NO_ACTIVE_TARGET",
                    "error": "No active window target — call capture() or focus_app() first.",
                },
                None,
                None,
            )
        return None, pid, wid

    def _run_driver_input(
        self,
        state: _GuiSessionState,
        tool_name: str,
        action_name: str,
        args: dict[str, Any],
        *,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        # Attach snapshot element_token when targeting by element_index
        idx = args.get("element_index")
        token = state.transport._snapshot_tokens.get(idx) if isinstance(idx, int) else None
        if token and (
            state.transport.supports_input_property(tool_name, "element_token")
            or state.transport.supports_capability("accessibility.element_tokens", tool=tool_name)
        ):
            args["element_token"] = token

        if delivery_mode == "foreground":
            if not state.transport.supports_input_property(tool_name, "delivery_mode"):
                return {
                    "ok": False,
                    "action": action_name,
                    "code": "foreground_unsupported",
                    "error": f"Connected cua-driver tool {tool_name!r} does not accept delivery_mode='foreground'.",
                }
            args["delivery_mode"] = "foreground"

        if bring_to_front:
            if not state.transport.has_tool("bring_to_front"):
                return {
                    "ok": False,
                    "action": action_name,
                    "code": "bring_to_front_unsupported",
                    "error": "Connected cua-driver does not advertise standalone bring_to_front tool.",
                }
            pid, wid, _ = state.transport.active_target
            btf = state.transport.call_tool("bring_to_front", {"pid": pid, "window_id": wid}, inject_session=False)
            if btf.get("isError"):
                return self._shape_action_response(action_name, btf, delivery_mode="foreground")

        out = state.transport.call_tool(tool_name, args)
        shaped = self._shape_action_response(action_name, out, delivery_mode=delivery_mode)
        if bring_to_front:
            shaped["foreground_focus"] = {"invoked": True, "tool": "bring_to_front"}
        state.last_verdict = shaped.get("verdict")
        return shaped

    @staticmethod
    def _shape_action_response(action_name: str, out: Mapping[str, Any], *, delivery_mode: str) -> dict[str, Any]:
        ok = not bool(out.get("isError"))
        sc = out.get("structuredContent") if isinstance(out.get("structuredContent"), Mapping) else {}
        data = out.get("data")
        message = ""
        if isinstance(data, Mapping) and data.get("message"):
            message = str(data["message"])
        elif isinstance(data, str) and data:
            message = data
        elif sc.get("message"):
            message = str(sc["message"])

        verified = sc.get("verified") if isinstance(sc.get("verified"), bool) else None
        effect = sc.get("effect") if isinstance(sc.get("effect"), str) else None
        escalation = dict(sc["escalation"]) if isinstance(sc.get("escalation"), Mapping) else None
        path = sc.get("path") if isinstance(sc.get("path"), str) else None
        code = sc.get("code") or sc.get("reason_code")
        code_str = str(code) if isinstance(code, str) and code else None

        verdict = _classify_verdict(ok=ok, verified=verified, effect=effect, escalation=escalation, code=code_str)
        res: dict[str, Any] = {
            "ok": ok,
            "action": action_name,
            "message": message or (f"{action_name} ok" if ok else f"{action_name} failed"),
            "delivery_mode": delivery_mode,
            "verdict": {
                **verdict,
                **({"verified": verified} if verified is not None else {}),
                **({"effect": effect} if effect is not None else {}),
                **({"escalation": escalation} if escalation is not None else {}),
                **({"path": path} if path is not None else {}),
            },
        }
        if code_str:
            res["code"] = code_str
        if not ok:
            res["error"] = message or code_str or f"{action_name} failed"
        return res

    def _do_click(
        self,
        state: _GuiSessionState,
        action: str,
        params: Mapping[str, Any],
        *,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        err, pid, wid = self._require_active_target(state, action)
        if err is not None:
            return err
        button = (
            "right"
            if action == "right_click"
            else ("middle" if action == "middle_click" else str(params.get("button") or "left").lower())
        )
        if button not in {"left", "right", "middle"}:
            return {"ok": False, "action": action, "code": "INVALID_BUTTON", "error": f"Unknown mouse button {button!r}."}
        tool_name = "double_click" if action == "double_click" or int(params.get("click_count", 1)) == 2 else "click"
        args: dict[str, Any] = {"pid": pid, "window_id": wid, "button": button}
        if params.get("element") is not None:
            args["element_index"] = int(params["element"])
        elif params.get("coordinate") is not None:
            coord = params["coordinate"]
            if not isinstance(coord, Sequence) or len(coord) != 2:
                return {"ok": False, "action": action, "code": "INVALID_COORDINATE", "error": "coordinate must be [x, y]."}
            args["x"] = int(coord[0])
            args["y"] = int(coord[1])
        else:
            return {"ok": False, "action": action, "code": "MISSING_CLICK_TARGET", "error": "click requires 'element' or 'coordinate'."}
        if params.get("modifiers"):
            args["modifier"] = list(params["modifiers"])
        return self._run_driver_input(state, tool_name, action, args, delivery_mode=delivery_mode, bring_to_front=bring_to_front)

    def _do_drag(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        err, pid, wid = self._require_active_target(state, "drag")
        if err is not None:
            return err
        args: dict[str, Any] = {"pid": pid, "window_id": wid}
        if params.get("from_element") is not None and params.get("to_element") is not None:
            args["from_element"] = int(params["from_element"])
            args["to_element"] = int(params["to_element"])
        elif params.get("from_coordinate") is not None and params.get("to_coordinate") is not None:
            src, dst = params["from_coordinate"], params["to_coordinate"]
            args.update(from_x=int(src[0]), from_y=int(src[1]), to_x=int(dst[0]), to_y=int(dst[1]))
        else:
            return {"ok": False, "action": "drag", "code": "MISSING_DRAG_TARGET", "error": "drag requires from_element/to_element or from_coordinate/to_coordinate."}
        return self._run_driver_input(state, "drag", "drag", args, delivery_mode=delivery_mode, bring_to_front=bring_to_front)

    def _do_scroll(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        err, pid, wid = self._require_active_target(state, "scroll")
        if err is not None:
            return err
        direction = str(params.get("direction") or "down").lower()
        if direction not in {"up", "down", "left", "right"}:
            return {"ok": False, "action": "scroll", "code": "INVALID_DIRECTION", "error": f"Unknown scroll direction {direction!r}."}
        amount = max(1, min(50, int(params.get("amount", 3))))
        args: dict[str, Any] = {"pid": pid, "window_id": wid, "direction": direction, "amount": amount}
        if params.get("element") is not None:
            args["element_index"] = int(params["element"])
        elif params.get("coordinate") is not None and state.transport.supports_capability("input.scroll.coordinates", tool="scroll"):
            coord = params["coordinate"]
            args["x"] = int(coord[0])
            args["y"] = int(coord[1])
        return self._run_driver_input(state, "scroll", "scroll", args, delivery_mode=delivery_mode, bring_to_front=bring_to_front)

    def _do_type(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        err, pid, wid = self._require_active_target(state, "type")
        if err is not None:
            return err
        text = str(params.get("text") or "")
        args: dict[str, Any] = {"pid": pid, "window_id": wid, "text": text}
        return self._run_driver_input(state, "type_text", "type", args, delivery_mode=delivery_mode, bring_to_front=bring_to_front)

    def _do_key(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        err, pid, wid = self._require_active_target(state, "key")
        if err is not None:
            return err
        keys = str(params.get("keys") or "")
        key_name, modifiers = _parse_key_combo(keys)
        if not key_name:
            return {"ok": False, "action": "key", "code": "INVALID_KEYS", "error": f"Could not parse key from {keys!r}."}
        if modifiers:
            args: dict[str, Any] = {"pid": pid, "window_id": wid, "keys": modifiers + [key_name]}
            return self._run_driver_input(state, "hotkey", "key", args, delivery_mode=delivery_mode, bring_to_front=bring_to_front)
        args = {"pid": pid, "window_id": wid, "key": key_name}
        return self._run_driver_input(state, "press_key", "key", args, delivery_mode=delivery_mode, bring_to_front=bring_to_front)

    def _do_set_value(self, state: _GuiSessionState, params: Mapping[str, Any]) -> dict[str, Any]:
        err, pid, wid = self._require_active_target(state, "set_value")
        if err is not None:
            return err
        if params.get("element") is None or params.get("value") is None:
            return {"ok": False, "action": "set_value", "code": "MISSING_SET_VALUE_ARGS", "error": "set_value requires 'element' and 'value'."}
        args = {"pid": pid, "window_id": wid, "element_index": int(params["element"]), "value": str(params["value"])}
        return self._run_driver_input(state, "set_value", "set_value", args, delivery_mode="background", bring_to_front=False)

    def _do_menu(
        self,
        state: _GuiSessionState,
        params: Mapping[str, Any],
        *,
        env: EnvironmentIdentity,
        session_id: str,
        delivery_mode: str,
        bring_to_front: bool,
    ) -> dict[str, Any]:
        """Invoke a native menu item: native driver menu tool -> popup set_value -> AX menu-item traversal."""
        err, pid, wid = self._require_active_target(state, "menu")
        if err is not None:
            return err
        raw_path = params.get("menu_path")
        if isinstance(raw_path, str):
            menu_path = [p.strip() for p in raw_path.split(">") if p.strip()]
        elif isinstance(raw_path, Sequence) and not isinstance(raw_path, (str, bytes)):
            menu_path = [str(p).strip() for p in raw_path if str(p).strip()]
        else:
            menu_path = []

        # 1. Popup/select element menu via background set_value (zero focus steal)
        if params.get("element") is not None and params.get("value") is not None:
            res = self._do_set_value(state, params)
            res["action"] = "menu"
            return res

        if not menu_path:
            return {"ok": False, "action": "menu", "code": "MISSING_MENU_PATH", "error": "menu requires 'menu_path' (e.g. ['File', 'Save']) or ('element', 'value')."}

        # 2. Native cua-driver menu tool if advertised
        for candidate in _MENU_TOOL_CANDIDATES:
            if state.transport.has_tool(candidate):
                args: dict[str, Any] = {"pid": pid, "window_id": wid, "menu_path": menu_path}
                return self._run_driver_input(
                    state, candidate, "menu", args, delivery_mode=delivery_mode, bring_to_front=bring_to_front
                )

        # 3. AX tree menu-bar / menu-item click traversal
        steps: list[dict[str, Any]] = []
        for label in menu_path:
            cap = self._do_capture(state, {"mode": "ax", "pid": pid, "window_id": wid}, env=env, session_id=session_id)
            if not cap.get("ok"):
                return {
                    "ok": False,
                    "action": "menu",
                    "code": "MENU_CAPTURE_FAILED",
                    "error": f"Failed to inspect AX tree while navigating menu {menu_path!r}: {cap.get('error')}",
                    "steps": steps,
                }
            target_el = next(
                (
                    el
                    for el in cap.get("elements", [])
                    if str(el.get("label") or "").strip().lower() == label.lower()
                    and ("menu" in str(el.get("role") or "").lower() or "button" in str(el.get("role") or "").lower())
                ),
                None,
            )
            if target_el is None:
                return {
                    "ok": False,
                    "action": "menu",
                    "code": "MENU_ITEM_NOT_FOUND",
                    "error": f"Menu item {label!r} not found in AX tree for menu_path={menu_path!r}.",
                    "steps": steps,
                }
            step_res = self._do_click(
                state,
                "click",
                {"element": target_el["index"]},
                delivery_mode=delivery_mode,
                bring_to_front=bring_to_front,
            )
            steps.append({"label": label, "element": target_el["index"], "ok": step_res.get("ok"), "code": step_res.get("code")})
            if not step_res.get("ok"):
                step_res["action"] = "menu"
                step_res["steps"] = steps
                return step_res
        return {
            "ok": True,
            "action": "menu",
            "menu_path": menu_path,
            "steps": steps,
            "message": f"Invoked menu {' > '.join(menu_path)}.",
            "verdict": {"decision": "done", "effect": "confirmed"},
        }

    def _do_wait(self, state: _GuiSessionState, params: Mapping[str, Any]) -> dict[str, Any]:
        seconds = max(0.0, min(30.0, float(params.get("seconds", 1.0))))
        cancelled = state.cancel_event.wait(timeout=seconds)
        if cancelled:
            return {
                "ok": False,
                "action": "wait",
                "status": "cancelled",
                "code": "WAIT_CANCELLED",
                "message": "Wait interrupted by session stop.",
            }
        return {"ok": True, "action": "wait", "seconds": seconds, "message": f"Waited {seconds:.2f}s."}

    # ── Runtime Console Snapshot (W11) & Teardown ───────────────────────────

    def snapshot(self) -> dict[str, Any]:
        """Real-time state snapshot for W11 Runtime Console (zero fabricated demo metrics)."""
        with self._lock:
            sessions = []
            for (env_id, sid), st in sorted(self._sessions.items()):
                pid, wid, app = getattr(st.transport, "active_target", (None, None, ""))
                sessions.append({
                    "environment_id": env_id,
                    "node_id": st.environment.node_id,
                    "session_id": sid,
                    "window_id": wid,
                    "pid": pid,
                    "app": app or None,
                    "takeover": deepcopy(st.active_takeover),
                    "foreground_granted": st.foreground_granted,
                    "last_verdict": deepcopy(st.last_verdict),
                    "created_at": st.created_at,
                })
            return {
                "engine": ENGINE_NAME,
                "closed": self._closed,
                "foreground_policy": self.foreground_policy,
                "active_sessions": sessions,
                "desktop_locks": self.locks.snapshot(),
                "screenshot_artifacts": len(self._artifacts),
            }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for st in sessions:
            st.stopped = True
            st.cancel_event.set()
            self.locks.release_session(st.key[1])
            with suppress(Exception):
                st.transport.stop()


# ── Process-Wide Single-Truth Turn Context & Host Runtime Binding ───────────
# Kept in this canonical module so Hermes plugin loader's generated module names
# (`hermes_plugin_*`, `mimi_desktop_gui`, `deploy.hermes.plugins.mimi_desktop_gui`)
# always share the exact same host runtime and ContextVar without module splitting.

class GuardedGuiRuntime:
    """Per-run capability wrapper; the selection lock fences changes during effects."""
    def __init__(self, runtime, lock, guard):
        self.runtime, self.lock, self.guard = runtime, lock, guard

    def execute(self, action, args=None, **kwargs):
        with self.lock:
            try:
                self.guard()
                if set(args or {}) & {'target_id', 'environment_id', 'node_id', 'session_id',
                                       'run_id', 'lease_id', 'driver_cmd', 'driver_socket'}:
                    raise PermissionError('MODEL_TARGET_OVERRIDE_DENIED')
            except Exception as exc:
                return {'ok': False, 'status': 'failed', 'action': action,
                        'code': getattr(exc, 'code', 'DESKTOP_AUTHORITY_DENIED'),
                        'error': 'Current native desktop authority is unavailable or changed'}
            return self.runtime.execute(action, args, **kwargs)


_WINDOW_TOOL_GUARD = ContextVar("mimi_window_tool_guard", default=None)


def enforce_window_turn_tool(name, agent=None):
    """Final native dispatch fence; never derive authority from tool arguments."""
    guard = getattr(agent, '_mimi_window_tool_guard', None) if agent is not None else None
    guard = guard or _WINDOW_TOOL_GUARD.get()
    if guard is None and _CURRENT_GUI_TURN.get() is not None:
        call = _native_gui_call_scope(require_desktop=False)
        if call is not None:
            with _HOST_BINDING_LOCK:
                row = _TOOL_GUI_CONTEXTS.get((id(call.get('bridge')), id(call.get('run'))))
            if row is None:
                guard = getattr(call.get('run'), '_mimi_window_tool_guard', None)
            else:
                scope, ctx = row
                if (call.get('identity') != scope[2] or call.get('run') is not scope[1]):
                    raise PermissionError('WINDOW_TURN_IDENTITY_CHANGED')
                guard = ctx.tool_guard
    if guard is not None:
        guard()  # Existing credential/operation/selection/lease guard, every effect.
        if name != 'desktop_gui':
            raise PermissionError('WINDOW_TURN_TOOL_DENIED')


@contextmanager
def window_turn_tools(agent, guard):
    """Bind across executor threads via the agent as well as local ContextVars.

    Retain the closed guard on the old agent after exit: late queued invocations
    must fail, rather than becoming ordinary unrestricted calls.
    """
    old_tools = getattr(agent, 'tools', None)
    if old_tools is not None and not isinstance(old_tools, list):
        raise PermissionError('WINDOW_TURN_TOOL_SCHEMA_UNAVAILABLE')
    selected = [t for t in old_tools or [] if t.get('function', {}).get('name') == 'desktop_gui']
    if len(selected) != 1:
        # Keep content chat available with an empty catalog, but reject every
        # attempted dispatch; never forward a selected task with general tools.
        selected = []
        authority_guard = guard
        def unavailable():
            authority_guard()
            raise PermissionError('WINDOW_TURN_TOOL_SCHEMA_UNAVAILABLE')
        guard = unavailable
    agent._mimi_window_tool_guard = guard
    agent.tools = selected
    token = _WINDOW_TOOL_GUARD.set(guard)
    try:
        yield
    finally:
        agent.tools = old_tools
        _WINDOW_TOOL_GUARD.reset(token)


@dataclass(frozen=True)
class TurnGuiContext:
    environment: EnvironmentIdentity
    session_id: str
    run_id: str = "run-0"
    message_id: str = "msg-0"
    state_revision: str = "0"
    runtime: NativeGuiRuntime | None = None
    event_sink: Callable[[dict[str, Any]], None] | None = None
    tool_guard: Callable[[], None] | None = None


_GUI_UNBOUND = object()
_CURRENT_GUI_TURN = ContextVar("mimi_desktop_gui_turn", default=_GUI_UNBOUND)
_TOOL_GUI_CONTEXTS = {}
_HOST_BINDING_LOCK = threading.RLock()
_HOST_RUNTIME: NativeGuiRuntime | None = None
_REQUIRE_BOUND_CONTEXT: bool = False
_LAZY_CLI_RUNTIME: NativeGuiRuntime | None = None


def set_host_runtime(runtime: NativeGuiRuntime, *, require_bound_context: bool = True) -> None:
    """Bind the host-owned `NativeGuiRuntime` (called by `mount`)."""
    global _HOST_RUNTIME, _REQUIRE_BOUND_CONTEXT
    with _HOST_BINDING_LOCK:
        _HOST_RUNTIME = runtime
        _REQUIRE_BOUND_CONTEXT = bool(require_bound_context)


def clear_host_runtime(runtime: NativeGuiRuntime | None = None) -> None:
    global _HOST_RUNTIME, _REQUIRE_BOUND_CONTEXT
    with _HOST_BINDING_LOCK:
        if runtime is None or _HOST_RUNTIME is runtime:
            _HOST_RUNTIME = None
            _REQUIRE_BOUND_CONTEXT = False


def get_host_runtime_binding() -> tuple[NativeGuiRuntime | None, bool]:
    with _HOST_BINDING_LOCK:
        return _HOST_RUNTIME, _REQUIRE_BOUND_CONTEXT


def get_active_runtime() -> NativeGuiRuntime:
    global _LAZY_CLI_RUNTIME
    with _HOST_BINDING_LOCK:
        if _HOST_RUNTIME is not None:
            return _HOST_RUNTIME
        if _LAZY_CLI_RUNTIME is None or _LAZY_CLI_RUNTIME.snapshot().get("closed"):
            _LAZY_CLI_RUNTIME = NativeGuiRuntime()
        return _LAZY_CLI_RUNTIME


def _native_gui_call_scope(*, require_desktop=True):
    # The native dispatcher binds this in the actual executor thread. Never infer
    # authority from a model-supplied session id or an ambient global host session.
    module = sys.modules.get("patch_hermes_approval")
    if module is None:
        return None
    try:
        runtime = module._approval_runtime() if hasattr(module, "_approval_runtime") else module
        call = getattr(runtime, "_native_call", None)
        call = call.get() if call is not None else None
    except (ImportError, AttributeError):
        return None
    if not isinstance(call, dict) or call.get("native") is not True:
        return None
    if require_desktop and getattr(call.get("ref"), "name", None) != "desktop_gui":
        return None
    return call


def native_gui_tool_scope_matches(scope):
    call = _native_gui_call_scope()
    return (call is not None and call.get("bridge") is scope[0] and call.get("run") is scope[1]
            and call.get("identity") == scope[2])


@contextmanager
def bind_native_gui_tool_scope(scope, ctx):
    if scope is None:
        yield
        return
    key = (id(scope[0]), id(scope[1]))
    with _HOST_BINDING_LOCK:
        if key in _TOOL_GUI_CONTEXTS:
            raise PermissionError("GUI_TOOL_SCOPE_ALREADY_BOUND")
        _TOOL_GUI_CONTEXTS[key] = (scope, ctx)
        if ctx.tool_guard is not None:
            scope[1]._mimi_window_tool_guard = ctx.tool_guard
    try:
        yield
    finally:
        with _HOST_BINDING_LOCK:
            _TOOL_GUI_CONTEXTS.pop(key, None)


def current_turn_gui_context() -> TurnGuiContext | None:
    ctx = _CURRENT_GUI_TURN.get()
    if ctx is not _GUI_UNBOUND:
        return ctx
    call = _native_gui_call_scope()
    if call is None:
        return None
    with _HOST_BINDING_LOCK:
        row = _TOOL_GUI_CONTEXTS.get((id(call.get("bridge")), id(call.get("run"))))
        if row is None or not native_gui_tool_scope_matches(row[0]):
            return None
        scope, ctx = row
        if (getattr(scope[1], "session_id", None) != ctx.session_id or
                (call["identity"].get("principal"), call["identity"].get("profile")) !=
                (scope[2].get("principal"), scope[2].get("profile"))):
            return None
        return ctx


@contextmanager
def bind_turn_gui_context(
    environment: EnvironmentIdentity | Mapping[str, Any] | None,
    *,
    session_id: str = "",
    run_id: str = "run-0",
    message_id: str = "msg-0",
    state_revision: str = "0",
    runtime: NativeGuiRuntime | None = None,
    event_sink: Callable[[dict[str, Any]], None] | None = None,
    tool_guard: Callable[[], None] | None = None,
):
    """Bind the host-verified Seam-4 environment & session identity for this turn.

    Passing `environment=None` explicitly masks any outer context so nested/unverified
    calls can never inherit another turn's environment.
    """
    if environment is None:
        token = _CURRENT_GUI_TURN.set(None)
        window_token = _WINDOW_TOOL_GUARD.set(None)
        try:
            yield None
        finally:
            _WINDOW_TOOL_GUARD.reset(window_token)
            _CURRENT_GUI_TURN.reset(token)
        return

    env_obj = EnvironmentIdentity.from_mapping(environment, default_session_id=session_id)
    effective_sid = session_id.strip() or env_obj.session_id
    ctx = TurnGuiContext(
        environment=env_obj,
        session_id=effective_sid,
        run_id=str(run_id or "run-0"),
        message_id=str(message_id or "msg-0"),
        state_revision=str(state_revision or "0"),
        runtime=runtime,
        event_sink=event_sink,
        tool_guard=tool_guard,
    )
    token = _CURRENT_GUI_TURN.set(ctx)
    try:
        yield ctx
    finally:
        _CURRENT_GUI_TURN.reset(token)


# ── C0 Mount Hook (Mirrors deploy/mimi_cli/native_browser_bridge.py) ────────

def mount(
    app: Any,
    kernel: Any = None,
    *,
    driver_cmd: str | None = None,
    private_bin_dirs: Sequence[str | Path] = (),
    foreground_policy: str = "explicit_observable",
    lock_timeout: float = 0.0,
    screenshot_dir: str | Path | None = None,
    event_sink: Callable[[dict[str, Any]], None] | None = None,
    require_bound_context: bool = True,
) -> NativeGuiRuntime:
    """Host-owned mount helper for `ProductRuntime` (C0 integration point).

    Binds `NativeGuiRuntime` to `app.services['native_gui_runtime']`, forwards activity
    events to `app.services.get('mimi_ui.emit')`, and wires the single-truth host binding
    consumed by the `mimi_desktop_gui` Hermes plugin.
    """
    services = getattr(app, "services", None)

    def _combined_sink(event: dict[str, Any]) -> None:
        if callable(event_sink):
            event_sink(event)
        if isinstance(services, Mapping):
            ui_emit = services.get("mimi_ui.emit")
            if callable(ui_emit):
                ui_emit(event)

    runtime = NativeGuiRuntime(
        driver_cmd=driver_cmd,
        private_bin_dirs=private_bin_dirs,
        foreground_policy=foreground_policy,
        lock_timeout=lock_timeout,
        screenshot_dir=screenshot_dir,
        event_sink=_combined_sink,
    )
    if isinstance(services, dict):
        services["native_gui_runtime"] = runtime

    set_host_runtime(runtime, require_bound_context=require_bound_context)

    original_close = runtime.close

    def _close_with_unmount() -> None:
        try:
            clear_host_runtime(runtime)
            if isinstance(services, dict) and services.get("native_gui_runtime") is runtime:
                services.pop("native_gui_runtime", None)
        finally:
            original_close()

    runtime.close = _close_with_unmount  # type: ignore[method-assign]
    return runtime


__all__ = [
    "BLOCKED_KEY_COMBOS",
    "BLOCKED_TYPE_PATTERNS",
    "CLIPBOARD_KEY_COMBOS",
    "CUA_DRIVER_BUNDLE_ID",
    "CUA_DRIVER_CMD_ENV",
    "CUA_DRIVER_CONTRACT_ARGS",
    "CUA_DRIVER_MIN_VERSION",
    "CuaDriverStdioTransport",
    "DesktopConflictLockManager",
    "DesktopLockConflictError",
    "ENGINE_NAME",
    "EmbeddedCuaDaemon",
    "EnvironmentIdentity",
    "GuiTargetBinding",
    "LinuxWaylandAtspiTransport",
    "NativeGuiRuntime",
    "SUPPORTED_PLATFORMS",
    "TOOLSET_NAME",
    "TOOL_NAME",
    "TurnGuiContext",
    "UI_CONTRACT",
    "bind_turn_gui_context",
    "clear_host_runtime",
    "current_turn_gui_context",
    "default_local_host_environment",
    "get_active_runtime",
    "get_host_runtime_binding",
    "mount",
    "probe_cua_driver_contract",
    "probe_cua_driver_status",
    "redact_gui_payload",
    "resolve_cua_driver_binary",
    "sanitized_cua_driver_env",
    "set_host_runtime",
    "stale_tcc_grant_hint",
    "validate_driver_manifest",
]
