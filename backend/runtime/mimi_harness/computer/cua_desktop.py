"""MIT Cua Driver Desktop Adapter (Linux X11/XWayland + AT-SPI 2) & XFCE/TigerVNC/noVNC Takeover Lock.

Integrates standalone `cua-driver` (MIT, zero Cua Spaces / Cua Agent framework)
with persistent Linux XFCE + TigerVNC + noVNC session control.
When the user takes over the live noVNC desktop, agent input actions are
deterministically blocked until control is handed back.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import secrets
import threading
import time
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class DesktopActionResult:
    action: str
    ok: bool
    backend: str
    data: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    timestamp: float = field(default_factory=time.time)


class UserTakeoverActiveError(PermissionError):
    """Raised when the agent tries to inject mouse/keyboard input during human noVNC takeover."""


class VncTakeoverSession:
    """Manages XFCE + TigerVNC + noVNC session metadata & strict human-takeover handoff lock."""

    def __init__(
        self,
        *,
        display: str = ":1",
        vnc_port: int = 5901,
        novnc_port: int = 6080,
        session_id: Optional[str] = None,
    ) -> None:
        self.display = display
        self.vnc_port = vnc_port
        self.novnc_port = novnc_port
        self.session_id = session_id or ("vm_" + secrets.token_hex(6))
        self._lock = threading.RLock()
        self._takeover_active = False
        self._takeover_owner: Optional[str] = None
        self._takeover_since: Optional[float] = None
        self._view_token = secrets.token_urlsafe(24)

    @property
    def takeover_active(self) -> bool:
        with self._lock:
            return self._takeover_active

    def begin_user_takeover(self, owner: str) -> dict[str, Any]:
        with self._lock:
            self._takeover_active = True
            self._takeover_owner = owner
            self._takeover_since = time.time()
            return self.status()

    def release_user_takeover(self, owner: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            if owner is not None and self._takeover_owner is not None and owner != self._takeover_owner:
                raise PermissionError("takeover_owner_mismatch")
            self._takeover_active = False
            self._takeover_owner = None
            self._takeover_since = None
            return self.status()

    def assert_agent_input_allowed(self) -> None:
        with self._lock:
            if self._takeover_active:
                raise UserTakeoverActiveError(
                    f"USER_TAKEOVER_ACTIVE: human operator '{self._takeover_owner}' controls noVNC session {self.session_id}"
                )

    def frontend_novnc_descriptor(self) -> dict[str, Any]:
        """Localhost-only noVNC viewer descriptor for frontend live view & takeover."""
        with self._lock:
            return {
                "session_id": self.session_id,
                "display": self.display,
                "novnc_ws_url": f"ws://127.0.0.1:{self.novnc_port}/websockify",
                "read_only": not self._takeover_active,
                "takeover_active": self._takeover_active,
                "view_token_hint": self._view_token[:6] + "...",
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "session_id": self.session_id,
                "display": self.display,
                "vnc_bind": f"127.0.0.1:{self.vnc_port}",
                "novnc_bind": f"127.0.0.1:{self.novnc_port}",
                "takeover_active": self._takeover_active,
                "takeover_owner": self._takeover_owner,
                "takeover_since": self._takeover_since,
            }


class CuaDesktopAdapter:
    """Standalone MIT Cua Driver adapter (Linux X11/XWayland + AT-SPI 2, no Cua Spaces/Agent)."""

    def __init__(
        self,
        *,
        vnc_session: Optional[VncTakeoverSession] = None,
        driver_rpc: Optional[Callable[[str, dict[str, Any]], dict[str, Any]]] = None,
        backend_label: str = "cua-driver-linux-x11-atspi2",
    ) -> None:
        self.vnc_session = vnc_session or VncTakeoverSession()
        self._driver_rpc = driver_rpc
        self.backend_label = backend_label

    def _call(self, method: str, params: dict[str, Any], *, is_input_mutation: bool) -> DesktopActionResult:
        if is_input_mutation:
            self.vnc_session.assert_agent_input_allowed()
        if self._driver_rpc is None:
            return DesktopActionResult(
                action=method,
                ok=False,
                backend=self.backend_label,
                error="cua_driver_rpc_not_connected",
            )
        data = self._driver_rpc(method, params)
        return DesktopActionResult(action=method, ok=True, backend=self.backend_label, data=dict(data))

    def screenshot(self) -> DesktopActionResult:
        return self._call("screenshot", {"display": self.vnc_session.display}, is_input_mutation=False)

    def accessibility_tree(self, *, max_depth: int = 5) -> DesktopActionResult:
        return self._call(
            "accessibility_tree",
            {"display": self.vnc_session.display, "protocol": "at-spi2", "max_depth": max_depth},
            is_input_mutation=False,
        )

    def click(self, x: int, y: int, *, button: str = "left") -> DesktopActionResult:
        return self._call("mouse_click", {"x": int(x), "y": int(y), "button": button}, is_input_mutation=True)

    def type_text(self, text: str) -> DesktopActionResult:
        return self._call("keyboard_type", {"text": str(text)}, is_input_mutation=True)

    def hotkey(self, keys: list[str]) -> DesktopActionResult:
        return self._call("keyboard_hotkey", {"keys": [str(k) for k in keys]}, is_input_mutation=True)


def render_linux_desktop_dockerfile() -> str:
    """Reproducible Linux Persistent Desktop VM spec (XFCE + TigerVNC + noVNC + Chromium + AT-SPI 2 + Cua Driver)."""
    return """# Mimi Persistent Linux Desktop VM (P1-B: XFCE + TigerVNC + noVNC + Chromium + AT-SPI2 + Cua Driver)
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive DISPLAY=:1
RUN apt-get update && apt-get install -y --no-install-recommends \\
    xfce4 xfce4-terminal tigervnc-standalone-server novnc websockify \\
    at-spi2-core dbus-x11 xdotool python3 python3-pip ca-certificates curl \\
    && rm -rf /var/lib/apt/lists/*
# Chromium is launched ON DEMAND via Playwright Persistent Context (NOT resident at boot)
RUN pip3 install --break-system-packages playwright && playwright install chromium
# Bind TigerVNC (:1) and noVNC (6080) strictly to 127.0.0.1 for host-authenticated forwarding
EXPOSE 6080
CMD ["bash", "-lc", "dbus-launch vncserver :1 -localhost yes -geometry 1440x900 -depth 24 && websockify --web=/usr/share/novnc 127.0.0.1:6080 127.0.0.1:5901"]
"""
