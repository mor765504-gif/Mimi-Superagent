"""MIT Cua Driver Desktop Adapter (Linux X11/XWayland + AT-SPI 2) & XFCE/TigerVNC/noVNC Takeover Lock.

Integrates standalone `cua-driver` (MIT, zero Cua Spaces / Cua Agent framework)
with persistent Linux XFCE + TigerVNC + noVNC session control.
When the user takes over the live noVNC desktop, agent input actions are
deterministically blocked until control is handed back.
"""
from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, field
import ipaddress
import json
import secrets
import struct
import threading
import time
from typing import Any, Callable, Mapping, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request as UrlRequest, urlopen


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


class _BridgeApiError(RuntimeError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _is_loopback_host(hostname: str) -> bool:
    host = (hostname or "").strip().lower().strip("[]")
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class HttpCuaDriverRpc:
    """Loopback/TLS HTTP JSON RPC client for `cua_desktop_daemon.py` running inside Linux VM."""

    def __init__(
        self,
        base_url: str,
        *,
        bearer_token: Optional[str] = None,
        timeout: float = 25.0,
        allow_non_loopback: bool = False,
    ) -> None:
        raw = str(base_url or "").strip().rstrip("/")
        parsed = urlsplit(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid Cua RPC base_url: {base_url!r}")
        if parsed.scheme == "http" and not allow_non_loopback and not _is_loopback_host(parsed.hostname or ""):
            raise ValueError("Refusing plain HTTP Cua RPC connection to non-loopback host; use SSH tunnel to 127.0.0.1")
        self.base_url = raw
        self._bearer_token = (bearer_token or "").strip() or None
        self.timeout = float(timeout)

    def _headers(self) -> dict[str, str]:
        hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._bearer_token:
            hdrs["Authorization"] = f"Bearer {self._bearer_token}"
        return hdrs

    def health(self) -> dict[str, Any]:
        req = UrlRequest(f"{self.base_url}/health", headers={"Accept": "application/json"}, method="GET")
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                return dict(json.loads(resp.read().decode("utf-8")))
        except (HTTPError, URLError, OSError, ValueError) as exc:
            raise RuntimeError(f"cua_rpc_health_failed: {exc}") from exc

    def __call__(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps({"method": method, "params": dict(params)}, ensure_ascii=False).encode("utf-8")
        req = UrlRequest(f"{self.base_url}/rpc", data=body, headers=self._headers(), method="POST")
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
            raise RuntimeError(f"cua_rpc_http_{exc.code}: {detail}") from exc
        except (URLError, OSError, ValueError) as exc:
            raise RuntimeError(f"cua_rpc_transport_error: {exc}") from exc
        if not isinstance(payload, dict) or not payload.get("ok"):
            raise RuntimeError(str((payload or {}).get("error") or "cua_rpc_failed"))
        data = payload.get("data")
        return dict(data) if isinstance(data, dict) else {}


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
        on_pointer_event: Optional[Callable[[str, dict[str, Any]], None]] = None,
    ) -> None:
        self.vnc_session = vnc_session or VncTakeoverSession()
        self._driver_rpc = driver_rpc
        self.backend_label = backend_label
        self._listeners_lock = threading.Lock()
        self._pointer_listeners: list[Callable[[str, dict[str, Any]], None]] = []
        if on_pointer_event is not None:
            self._pointer_listeners.append(on_pointer_event)

    def add_pointer_listener(self, cb: Callable[[str, dict[str, Any]], None]) -> None:
        with self._listeners_lock:
            if cb not in self._pointer_listeners:
                self._pointer_listeners.append(cb)

    def _emit_pointer(self, method: str, params: dict[str, Any]) -> None:
        with self._listeners_lock:
            listeners = list(self._pointer_listeners)
        for cb in listeners:
            try:
                cb(method, params)
            except Exception:
                pass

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
        try:
            data = self._driver_rpc(method, params)
        except Exception as exc:
            return DesktopActionResult(
                action=method,
                ok=False,
                backend=self.backend_label,
                error=str(exc),
            )
        if method in ("mouse_move", "mouse_click", "mouse_down", "mouse_up", "mouse_drag", "scroll"):
            self._emit_pointer(method, params)
        return DesktopActionResult(action=method, ok=True, backend=self.backend_label, data=dict(data))

    def screenshot(self) -> DesktopActionResult:
        return self._call("screenshot", {"display": self.vnc_session.display}, is_input_mutation=False)

    def accessibility_tree(self, *, max_depth: int = 5) -> DesktopActionResult:
        return self._call(
            "accessibility_tree",
            {"display": self.vnc_session.display, "protocol": "at-spi2", "max_depth": max_depth},
            is_input_mutation=False,
        )

    def move(self, x: int, y: int) -> DesktopActionResult:
        return self._call("mouse_move", {"x": int(x), "y": int(y)}, is_input_mutation=True)

    def click(self, x: int, y: int, *, button: str = "left") -> DesktopActionResult:
        return self._call("mouse_click", {"x": int(x), "y": int(y), "button": button}, is_input_mutation=True)

    def mouse_down(self, x: int, y: int, *, button: str = "left") -> DesktopActionResult:
        return self._call("mouse_down", {"x": int(x), "y": int(y), "button": button}, is_input_mutation=True)

    def mouse_up(self, x: int, y: int, *, button: str = "left") -> DesktopActionResult:
        return self._call("mouse_up", {"x": int(x), "y": int(y), "button": button}, is_input_mutation=True)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> DesktopActionResult:
        return self._call("mouse_drag", {"x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2)}, is_input_mutation=True)

    def scroll(self, dx: int = 0, dy: int = 0, *, x: int = 640, y: int = 400) -> DesktopActionResult:
        return self._call("scroll", {"dx": int(dx), "dy": int(dy), "x": int(x), "y": int(y)}, is_input_mutation=True)

    def type_text(self, text: str) -> DesktopActionResult:
        return self._call("keyboard_type", {"text": str(text)}, is_input_mutation=True)

    def hotkey(self, keys: list[str]) -> DesktopActionResult:
        return self._call("keyboard_hotkey", {"keys": [str(k) for k in keys]}, is_input_mutation=True)

    def import_profile_state(
        self,
        storage_state: Mapping[str, Any],
        indexed_db: Optional[Mapping[str, Any]] = None,
    ) -> DesktopActionResult:
        return self._call(
            "profile_import",
            {"storage_state": dict(storage_state), "indexed_db": dict(indexed_db or {})},
            is_input_mutation=False,
        )

    def playwright_browse(self, url: str) -> DesktopActionResult:
        return self._call("playwright_browse", {"url": str(url)}, is_input_mutation=False)


class _PointerSubscription:
    def __init__(self, cond: threading.Condition) -> None:
        self._cond = cond
        self.closed = False

    def wait(self, timeout: float) -> bool:
        with self._cond:
            if self.closed:
                return False
            return self._cond.wait(timeout=max(0.01, float(timeout)))

    def close(self) -> None:
        with self._cond:
            self.closed = True
            self._cond.notify_all()


class CuaBrowserRuntimeBridge:
    """Host-service bridge exposing `CuaDesktopAdapter` via `browser_runtime` + V4.5 optical pointer endpoints."""

    def __init__(
        self,
        *,
        cua_desktop: CuaDesktopAdapter,
        default_viewport: tuple[int, int] = (1280, 800),
    ) -> None:
        self.cua_desktop = cua_desktop
        self.service = self
        self._default_viewport = {"width": int(default_viewport[0]), "height": int(default_viewport[1])}
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._handles: dict[str, dict[str, Any]] = {}
        self._session_handles: dict[str, str] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=1024)
        self._seq = 0
        self._mono_base = time.monotonic()
        self._last_pointer: dict[str, Any] = {
            "x": 640.0,
            "y": 400.0,
            "state": "idle",
            "button_down": False,
            "drag_origin": None,
            "action_id": None,
            "confirmed": True,
        }
        self._last_ts_ms = int(time.time() * 1000)
        self._scene_gen = 1
        self._window_gen = 1
        cua_desktop.add_pointer_listener(self._on_cua_pointer)

    def _now_mono_ms(self) -> float:
        return round((time.monotonic() - self._mono_base) * 1000.0, 3)

    def _on_cua_pointer(self, method: str, params: dict[str, Any]) -> None:
        with self._cond:
            x = float(params.get("x", params.get("x2", self._last_pointer["x"])))
            y = float(params.get("y", params.get("y2", self._last_pointer["y"])))
            drag_origin = None
            button_down = False
            state = "move"
            if method == "mouse_click":
                state = "click"
            elif method == "mouse_down":
                state = "drag_start"
                button_down = True
                drag_origin = {"x": x, "y": y}
            elif method == "mouse_up":
                state = "drag_end"
            elif method == "mouse_drag":
                state = "drag_end"
                drag_origin = {"x": float(params.get("x1", x)), "y": float(params.get("y1", y))}
            elif method == "scroll":
                state = "stationary"
            self._append_event_locked(
                x=x,
                y=y,
                state=state,
                button_down=button_down,
                drag_origin=drag_origin,
                action_id=f"cua_{method}",
                source_kind="observed_execution",
            )

    def _append_event_locked(
        self,
        *,
        x: float,
        y: float,
        state: str,
        button_down: bool,
        drag_origin: Optional[dict[str, float]],
        action_id: Optional[str],
        source_kind: str,
    ) -> dict[str, Any]:
        self._seq += 1
        now_ms = int(time.time() * 1000)
        if now_ms < self._last_ts_ms:
            now_ms = self._last_ts_ms
        self._last_ts_ms = now_ms
        mono_ms = self._now_mono_ms()
        if self._events and mono_ms < self._events[-1]["monotonic_ms"]:
            mono_ms = self._events[-1]["monotonic_ms"]
        ev = {
            "seq": self._seq,
            "monotonic_ms": mono_ms,
            "timestamp_ms": now_ms,
            "scene_generation": self._scene_gen,
            "window_generation": self._window_gen,
            "source_kind": source_kind,
            "x": x,
            "y": y,
            "state": state,
            "button_down": bool(button_down),
            "drag_origin": drag_origin,
            "action_id": action_id,
            "confirmed": True,
        }
        self._last_pointer = {
            "x": x,
            "y": y,
            "state": state,
            "button_down": bool(button_down),
            "drag_origin": drag_origin,
            "action_id": action_id,
            "confirmed": True,
        }
        self._events.append(ev)
        self._cond.notify_all()
        return ev

    def _state_dict(self, rec: dict[str, Any]) -> dict[str, Any]:
        if rec["closed"]:
            control = "agent"
            status = "closed"
        elif self.cua_desktop.vnc_session.takeover_active:
            control = "self"
            status = "confirmed"
        else:
            control = "agent"
            status = "confirmed"
        return {
            "version": "browser-ui/1",
            "handle": rec["handle"],
            "generation": rec["generation"],
            "control": control,
            "status": status,
            "viewport": dict(rec["viewport"]),
        }

    def _require_handle_locked(self, payload: Mapping[str, Any], *, check_gen: bool = True) -> dict[str, Any]:
        handle = str(payload.get("handle") or "")
        rec = self._handles.get(handle)
        if rec is None or rec["closed"]:
            raise _BridgeApiError(410, "BROWSER_HANDLE_EXPIRED", "Browser handle expired")
        if check_gen and int(payload.get("generation") or 0) != rec["generation"]:
            raise _BridgeApiError(409, "BROWSER_STALE", "Browser generation stale")
        return rec

    def _pointer_snapshot_locked(self, rec: dict[str, Any]) -> dict[str, Any]:
        connected = not rec["closed"]
        if not connected:
            owner = "none"
        elif self.cua_desktop.vnc_session.takeover_active:
            owner = "human"
        else:
            owner = "agent"
        return {
            "version": "browser-pointer/1",
            "handle": rec["handle"],
            "generation": rec["generation"],
            "scene_generation": self._scene_gen,
            "window_generation": self._window_gen,
            "owner": owner,
            "connected": connected,
            "mode": "normal",
            "viewport": dict(rec["viewport"]),
            "guest_cursor_suppressed": bool(owner == "agent" and connected),
            "event_seq": self._seq,
            "timestamp_ms": self._last_ts_ms,
            "pointer": dict(self._last_pointer),
        }

    def pointer_state(self, payload: Mapping[str, Any], _auth: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            rec = self._require_handle_locked(payload, check_gen=True)
            return self._pointer_snapshot_locked(rec)

    def get_pointer_events(
        self,
        *,
        handle: str,
        generation: int,
        since_seq: int = 0,
        identity: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._require_handle_locked({"handle": handle, "generation": generation}, check_gen=True)
            events = [dict(ev) for ev in self._events if ev["seq"] > since_seq][:256]
            mono_ms = self._now_mono_ms()
            if events and mono_ms < events[-1]["monotonic_ms"]:
                mono_ms = events[-1]["monotonic_ms"]
            snap = self._pointer_snapshot_locked(rec)
            snap["version"] = "browser-pointer-batch/1"
            if events:
                last_ev = events[-1]
                snap["event_seq"] = last_ev["seq"]
                snap["timestamp_ms"] = last_ev["timestamp_ms"]
                snap["scene_generation"] = last_ev["scene_generation"]
                snap["window_generation"] = last_ev["window_generation"]
                snap["pointer"] = {
                    "x": last_ev["x"],
                    "y": last_ev["y"],
                    "state": last_ev["state"],
                    "button_down": last_ev["button_down"],
                    "drag_origin": last_ev["drag_origin"],
                    "action_id": last_ev["action_id"],
                    "confirmed": last_ev["confirmed"],
                }
            snap["monotonic_ms"] = mono_ms
            snap["dropped_move_count"] = 0
            snap["events"] = events
            return snap

    def subscribe_pointer(
        self,
        *,
        handle: str,
        generation: int,
        since_seq: int = 0,
        identity: Any = None,
    ):
        with self._lock:
            self._require_handle_locked({"handle": handle, "generation": generation}, check_gen=True)
            sub = _PointerSubscription(self._cond)
            initial = self.get_pointer_events(handle=handle, generation=generation, since_seq=since_seq, identity=identity)
        read = lambda cur: self.get_pointer_events(handle=handle, generation=generation, since_seq=cur, identity=identity)
        terminal = lambda batch: (not batch["connected"]) or batch["owner"] != "agent" or batch["pointer"]["state"] in ("paused", "disconnected")
        return initial, sub, read, terminal

    def call(self, op: str, payload: Mapping[str, Any], auth: Mapping[str, Any]) -> dict[str, Any]:
        if op == "context":
            return {"version": "browser-ui/1", "session_id": str(payload["session_id"]), "availability": "available"}

        if op == "open":
            sid = str(payload["session_id"])
            with self._lock:
                existing = self._session_handles.get(sid)
                if existing and existing in self._handles and not self._handles[existing]["closed"]:
                    return self._state_dict(self._handles[existing])
                handle = secrets.token_hex(16)
                rec = {
                    "handle": handle,
                    "session_id": sid,
                    "generation": 1,
                    "viewport": dict(self._default_viewport),
                    "closed": False,
                }
                self._handles[handle] = rec
                self._session_handles[sid] = handle
                return self._state_dict(rec)

        if op == "status":
            with self._lock:
                rec = self._handles.get(str(payload.get("handle") or ""))
                if rec is None:
                    raise _BridgeApiError(410, "BROWSER_HANDLE_EXPIRED", "Browser handle expired")
                return self._state_dict(rec)

        if op == "renew":
            with self._lock:
                rec = self._require_handle_locked(payload, check_gen=True)
                return self._state_dict(rec)

        if op == "takeover":
            with self._cond:
                rec = self._require_handle_locked(payload, check_gen=True)
                self.cua_desktop.vnc_session.begin_user_takeover(str(auth.get("principal") or "owner"))
                rec["generation"] += 1
                self._append_event_locked(
                    x=self._last_pointer["x"],
                    y=self._last_pointer["y"],
                    state="paused",
                    button_down=False,
                    drag_origin=None,
                    action_id="takeover",
                    source_kind="lifecycle",
                )
                return self._state_dict(rec)

        if op == "release":
            with self._cond:
                rec = self._require_handle_locked(payload, check_gen=True)
                self.cua_desktop.vnc_session.release_user_takeover(owner=None)
                rec["generation"] += 1
                self._append_event_locked(
                    x=self._last_pointer["x"],
                    y=self._last_pointer["y"],
                    state="stationary",
                    button_down=False,
                    drag_origin=None,
                    action_id="release",
                    source_kind="lifecycle",
                )
                return self._state_dict(rec)

        if op == "disconnect":
            with self._cond:
                rec = self._require_handle_locked(payload, check_gen=True)
                rec["closed"] = True
                self._append_event_locked(
                    x=self._last_pointer["x"],
                    y=self._last_pointer["y"],
                    state="disconnected",
                    button_down=False,
                    drag_origin=None,
                    action_id="disconnect",
                    source_kind="lifecycle",
                )
                return {"released": True}

        if op == "frame":
            with self._lock:
                rec = self._require_handle_locked(payload, check_gen=True)
            ss = self.cua_desktop.screenshot()
            if not ss.ok or not ss.data.get("data_base64"):
                raise _BridgeApiError(503, "VM_TRANSPORT_UNAVAILABLE", ss.error or "Failed to capture desktop frame")
            raw = base64.b64decode(str(ss.data["data_base64"]))
            if len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[8:16] == b"\x00\x00\x00\rIHDR":
                w, h = struct.unpack(">II", raw[16:24])
            else:
                w = int(ss.data.get("width") or rec["viewport"]["width"])
                h = int(ss.data.get("height") or rec["viewport"]["height"])
            with self._lock:
                rec["viewport"] = {"width": int(w), "height": int(h)}
                self._scene_gen += 1
                st = self._state_dict(rec)
            return {
                "state": st,
                "frame": {
                    "mime": "image/png",
                    "data_base64": str(ss.data["data_base64"]),
                    "width": int(w),
                    "height": int(h),
                },
            }

        if op == "navigate":
            with self._lock:
                rec = self._require_handle_locked(payload, check_gen=True)
            res = self.cua_desktop.playwright_browse(str(payload["url"]))
            if not res.ok:
                raise _BridgeApiError(503, "VM_TRANSPORT_UNAVAILABLE", res.error or "Navigation failed")
            with self._lock:
                self._scene_gen += 1
                return self._state_dict(rec)

        if op == "input":
            with self._lock:
                rec = self._require_handle_locked(payload, check_gen=True)
            kind = str(payload.get("kind") or "")
            human_active = self.cua_desktop.vnc_session.takeover_active
            if human_active:
                # Human preview clicks/keys bypass the agent lock directly to the RPC driver.
                if self.cua_desktop._driver_rpc is None:
                    raise _BridgeApiError(503, "VM_TRANSPORT_UNAVAILABLE", "cua_driver_rpc_not_connected")
                method_map = {
                    "click": ("mouse_click", {"x": payload.get("x"), "y": payload.get("y"), "button": "left"}),
                    "move": ("mouse_move", {"x": payload.get("x"), "y": payload.get("y")}),
                    "mouse_down": ("mouse_down", {"x": payload.get("x"), "y": payload.get("y"), "button": payload.get("button", "left")}),
                    "mouse_up": ("mouse_up", {"x": payload.get("x"), "y": payload.get("y"), "button": payload.get("button", "left")}),
                    "drag": ("mouse_drag", {"x1": payload.get("x1"), "y1": payload.get("y1"), "x2": payload.get("x2"), "y2": payload.get("y2")}),
                    "key": ("keyboard_hotkey", {"keys": [p for p in str(payload.get("key") or "").split("+") if p]}),
                    "type_text": ("keyboard_type", {"text": str(payload.get("text") or "")}),
                    "scroll": ("scroll", {"dx": int(payload.get("dx") or 0), "dy": int(payload.get("dy") or 0)}),
                }
                if kind not in method_map:
                    raise _BridgeApiError(400, "BROWSER_BAD_REQUEST", f"Unsupported input kind: {kind}")
                rpc_method, rpc_params = method_map[kind]
                try:
                    self.cua_desktop._driver_rpc(rpc_method, rpc_params)
                except Exception as exc:
                    raise _BridgeApiError(503, "VM_TRANSPORT_UNAVAILABLE", str(exc)) from exc
            else:
                if kind == "click":
                    res = self.cua_desktop.click(int(payload["x"]), int(payload["y"]))
                elif kind == "move":
                    res = self.cua_desktop.move(int(payload["x"]), int(payload["y"]))
                elif kind == "mouse_down":
                    res = self.cua_desktop.mouse_down(int(payload["x"]), int(payload["y"]), button=str(payload.get("button") or "left"))
                elif kind == "mouse_up":
                    res = self.cua_desktop.mouse_up(int(payload["x"]), int(payload["y"]), button=str(payload.get("button") or "left"))
                elif kind == "drag":
                    res = self.cua_desktop.drag(int(payload["x1"]), int(payload["y1"]), int(payload["x2"]), int(payload["y2"]))
                elif kind == "key":
                    res = self.cua_desktop.hotkey([p for p in str(payload.get("key") or "").split("+") if p])
                elif kind == "type_text":
                    res = self.cua_desktop.type_text(str(payload.get("text") or ""))
                elif kind == "scroll":
                    res = self.cua_desktop.scroll(int(payload.get("dx") or 0), int(payload.get("dy") or 0))
                else:
                    raise _BridgeApiError(400, "BROWSER_BAD_REQUEST", f"Unsupported input kind: {kind}")
                if not res.ok:
                    raise _BridgeApiError(503, "VM_TRANSPORT_UNAVAILABLE", res.error or "Input execution failed")
            with self._lock:
                self._scene_gen += 1
                return self._state_dict(rec)

        raise _BridgeApiError(400, "BROWSER_BAD_REQUEST", f"Unsupported op: {op}")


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
