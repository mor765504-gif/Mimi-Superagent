"""Transport protocol, capability matrix, and test double for Android Phone Agent."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from .policy import SurfaceMetadata


# Upstream Mika documents Android 12+ (API 31) and recommends Android 14+ (API 34).
MIN_SUPPORTED_API_LEVEL: int = 31
RECOMMENDED_API_LEVEL: int = 34


@dataclass(frozen=True)
class DeviceCapabilities:
    """Explicit Android device and API-version capability matrix (A10)."""

    device_id: str
    hardware_model: str
    android_version: str
    api_level: int
    virtual_display_supported: bool
    accessibility_bridge_ready: bool
    os_intents_supported: tuple[str, ...] = ("alarm.set", "calendar.create_event", "file.pick_native")
    transport_mode: str = "unconnected"
    unsupported_reasons: tuple[str, ...] = ()

    @classmethod
    def evaluate(
        cls,
        *,
        device_id: str,
        hardware_model: str,
        android_version: str,
        api_level: int,
        accessibility_bridge_ready: bool,
        oem_virtual_display_capable: bool = True,
        transport_mode: str = "local_bridge",
    ) -> "DeviceCapabilities":
        reasons: list[str] = []
        vd_ok = oem_virtual_display_capable and api_level >= MIN_SUPPORTED_API_LEVEL
        if api_level < MIN_SUPPORTED_API_LEVEL:
            reasons.append(
                f"android_api_{api_level}_below_minimum_{MIN_SUPPORTED_API_LEVEL}_virtual_display_unsupported"
            )
        elif not oem_virtual_display_capable:
            reasons.append("oem_virtual_display_unavailable")
        if not accessibility_bridge_ready:
            reasons.append("accessibility_service_not_enabled")
        return cls(
            device_id=device_id,
            hardware_model=hardware_model,
            android_version=android_version,
            api_level=api_level,
            virtual_display_supported=vd_ok,
            accessibility_bridge_ready=accessibility_bridge_ready,
            transport_mode=transport_mode,
            unsupported_reasons=tuple(reasons),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "hardware_model": self.hardware_model,
            "android_version": self.android_version,
            "api_level": self.api_level,
            "min_supported_api_level": MIN_SUPPORTED_API_LEVEL,
            "recommended_api_level": RECOMMENDED_API_LEVEL,
            "recommended_tier": self.api_level >= RECOMMENDED_API_LEVEL,
            "virtual_display_supported": self.virtual_display_supported,
            "accessibility_bridge_ready": self.accessibility_bridge_ready,
            "os_intents_supported": list(self.os_intents_supported),
            "transport_mode": self.transport_mode,
            "unsupported_reasons": list(self.unsupported_reasons),
        }


@dataclass(frozen=True)
class UiObservation:
    """Structured UI tree observation + optional authorized screenshot digest."""

    display_id: int
    surface: SurfaceMetadata
    ui_nodes: tuple[Mapping[str, Any], ...]
    screenshot_sha256: str | None = None
    screenshot_mime: str | None = None
    world_state_hash: str = ""


class AndroidDeviceTransport(Protocol):
    """Narrow bridge contract between Mimi Core adapter and the Android host."""

    def get_capabilities(self, device_id: str) -> DeviceCapabilities: ...

    def list_installed_packages(self, device_id: str) -> tuple[str, ...]: ...

    def create_virtual_display(self, device_id: str, *, width: int, height: int, dpi: int) -> int: ...

    def destroy_virtual_display(self, device_id: str, display_id: int) -> None: ...

    def launch_app(self, device_id: str, display_id: int, package_name: str) -> SurfaceMetadata: ...

    def observe_ui(
        self, device_id: str, display_id: int, *, include_screenshot: bool
    ) -> UiObservation: ...

    def perform_ui_action(
        self,
        device_id: str,
        display_id: int,
        action: str,
        params: Mapping[str, Any],
    ) -> UiObservation: ...

    def dispatch_os_intent(
        self,
        device_id: str,
        intent_name: str,
        params: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


class FakeLocalAndroidTransport:
    """Deterministic in-memory test double for unit/policy testing.

    Explicitly tagged transport_mode='in_memory_test_double'. NEVER represents
    physical-phone acceptance (A01-A12 remain NOT_RUN / WAIT_HOST without real hardware).
    """

    def __init__(
        self,
        *,
        device_id: str = "pixel-test-01",
        hardware_model: str = "SimulatedTestDouble",
        android_version: str = "14",
        api_level: int = 34,
        installed_packages: tuple[str, ...] = (
            "com.example.notes",
            "com.example.maps",
            "com.tencent.mobileqq",
            "com.tencent.mm",
            "com.android.settings.password",
        ),
        accessibility_bridge_ready: bool = True,
        oem_virtual_display_capable: bool = True,
    ) -> None:
        self.device_id = device_id
        self._caps = DeviceCapabilities.evaluate(
            device_id=device_id,
            hardware_model=hardware_model,
            android_version=android_version,
            api_level=api_level,
            accessibility_bridge_ready=accessibility_bridge_ready,
            oem_virtual_display_capable=oem_virtual_display_capable,
            transport_mode="in_memory_test_double",
        )
        self._installed = tuple(installed_packages)
        self._next_display_id = 100
        self.active_displays: dict[int, SurfaceMetadata] = {}
        self.action_log: list[dict[str, Any]] = []
        self.intent_log: list[dict[str, Any]] = []
        self.forced_surface: SurfaceMetadata | None = None
        self.disconnected: bool = False
        self.fail_next_action: bool = False
        self._world_version = 0

    def _ensure_connected(self, device_id: str) -> None:
        if device_id != self.device_id:
            raise KeyError(f"Unknown device_id: {device_id}")
        if self.disconnected:
            raise ConnectionError("Android bridge connection lost")

    def get_capabilities(self, device_id: str) -> DeviceCapabilities:
        self._ensure_connected(device_id)
        return self._caps

    def list_installed_packages(self, device_id: str) -> tuple[str, ...]:
        self._ensure_connected(device_id)
        return self._installed

    def create_virtual_display(self, device_id: str, *, width: int, height: int, dpi: int) -> int:
        self._ensure_connected(device_id)
        if not self._caps.virtual_display_supported:
            raise RuntimeError("Virtual display unsupported on this device/API level")
        did = self._next_display_id
        self._next_display_id += 1
        self.active_displays[did] = SurfaceMetadata(package_name="com.mimi.android.agent.idle")
        return did

    def destroy_virtual_display(self, device_id: str, display_id: int) -> None:
        self.active_displays.pop(display_id, None)

    def launch_app(self, device_id: str, display_id: int, package_name: str) -> SurfaceMetadata:
        self._ensure_connected(device_id)
        if display_id not in self.active_displays:
            raise RuntimeError(f"Virtual display {display_id} not active")
        surface = self.forced_surface or SurfaceMetadata(
            package_name=package_name,
            activity_name=f"{package_name}.MainActivity",
        )
        self.active_displays[display_id] = surface
        self._world_version += 1
        self.action_log.append({
            "kind": "launch_app",
            "device_id": device_id,
            "display_id": display_id,
            "package_name": package_name,
        })
        return surface

    def observe_ui(
        self, device_id: str, display_id: int, *, include_screenshot: bool
    ) -> UiObservation:
        self._ensure_connected(device_id)
        if display_id not in self.active_displays:
            raise RuntimeError(f"Virtual display {display_id} not active")
        surface = self.forced_surface or self.active_displays[display_id]
        # Never return screenshot bytes/digest on protected surfaces even in transport layer.
        screenshot_sha = None
        screenshot_mime = None
        if include_screenshot and not surface.is_protected:
            screenshot_sha = f"{self._world_version:064x}"
            screenshot_mime = "image/png"
        nodes = (
            {
                "node_id": "n1",
                "class": "android.widget.TextView",
                "text": "[REDACTED]" if surface.is_protected else f"{surface.package_name}:v{self._world_version}",
                "bounds": [0, 0, 1080, 120],
                "clickable": False,
            },
            {
                "node_id": "n2",
                "class": "android.widget.Button",
                "text": "Confirm",
                "bounds": [400, 900, 680, 1020],
                "clickable": True,
            },
        )
        return UiObservation(
            display_id=display_id,
            surface=surface,
            ui_nodes=nodes,
            screenshot_sha256=screenshot_sha,
            screenshot_mime=screenshot_mime,
            world_state_hash=f"ws-{surface.package_name}-{self._world_version}",
        )

    def perform_ui_action(
        self,
        device_id: str,
        display_id: int,
        action: str,
        params: Mapping[str, Any],
    ) -> UiObservation:
        self._ensure_connected(device_id)
        if display_id not in self.active_displays:
            raise RuntimeError(f"Virtual display {display_id} not active")
        if self.fail_next_action:
            self.fail_next_action = False
            raise RuntimeError("Simulated target app crash during action")
        self._world_version += 1
        self.action_log.append({
            "kind": action,
            "device_id": device_id,
            "display_id": display_id,
            "params": dict(params),
        })
        return self.observe_ui(device_id, display_id, include_screenshot=False)

    def dispatch_os_intent(
        self,
        device_id: str,
        intent_name: str,
        params: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._ensure_connected(device_id)
        self._world_version += 1
        entry = {
            "device_id": device_id,
            "intent_name": intent_name,
            "params": dict(params),
            "world_version": self._world_version,
        }
        self.intent_log.append(entry)
        return {"dispatched": True, "intent_name": intent_name, "world_state_hash": f"intent-{self._world_version}"}
