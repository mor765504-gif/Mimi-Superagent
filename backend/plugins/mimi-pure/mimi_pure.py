"""Mimi Pure (MIT): Open-source plugin to disable commercial recommendations via formal API.

Invariants:
- Minimal permissions only (`settings:commercial_recommendations:write`).
- Zero network access, zero telemetry, zero content access, zero secret access.
- Zero DOM injection, zero source patching, zero network interception.
- Never deletes paid balances, invoices, orders, or user data.
- Never silently changes an active Official T0 model or triggers charges.
- Persists disabled commercial state across restarts, migrations, and OTA upgrades
  until explicitly re-enabled by the user.
"""
from __future__ import annotations

from inspect import signature
import json
from pathlib import Path
from typing import Any, Mapping, Protocol, runtime_checkable


PLUGIN_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = PLUGIN_DIR / "manifest.json"
REQUIRED_PERMISSION = "settings:commercial_recommendations:write"


class MimiPureManifestError(ValueError):
    """Raised when manifest.json fails minimal-permission audit checks."""


@runtime_checkable
class CommercialSettingsAPI(Protocol):
    """Formal settings / extension API surface accepted by Mimi Pure."""

    def set_pure_mode(
        self,
        enabled: bool,
        *,
        plugin_id: str = "mimi-pure",
        source: str = "plugin:mimi-pure",
        restore_recommendations: bool = False,
    ) -> Mapping[str, Any]:
        ...

    def get_state_snapshot(self) -> Mapping[str, Any]:
        ...


def load_manifest(manifest_path: str | Path = MANIFEST_PATH) -> dict[str, Any]:
    """Load and audit the minimal-permission Mimi Pure manifest."""
    path = Path(manifest_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise MimiPureManifestError("manifest must be a JSON object")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise MimiPureManifestError("unsupported manifest schema")
    if data.get("standalone_package") is not True or data.get("entrypoints") != {
        "python": "mimi_pure.py", "esm": "index.mjs",
    }:
        raise MimiPureManifestError("manifest must use the bundled standalone entrypoints")
    if not isinstance(data.get("version"), str) or not data["version"].strip():
        raise MimiPureManifestError("manifest version is required")
    if data.get("id") != "mimi-pure":
        raise MimiPureManifestError(f"unexpected plugin id: {data.get('id')!r}")
    if data.get("license") != "MIT":
        raise MimiPureManifestError(f"unexpected license: {data.get('license')!r}")
    perms = data.get("permissions")
    if perms != [REQUIRED_PERMISSION]:
        raise MimiPureManifestError(f"unexpected permissions: {perms!r}")
    for flag in ("network_access", "telemetry", "content_access", "secret_access"):
        if data.get(flag) is not False:
            raise MimiPureManifestError(f"manifest audit failed: {flag} must be false")
    return data


class MimiPurePlugin:
    """Self-contained MIT plugin controlling commercial recommendation flags via formal API."""

    plugin_id: str = "mimi-pure"

    def __init__(self, manifest_path: str | Path = MANIFEST_PATH) -> None:
        self.manifest = load_manifest(manifest_path)

    def install(self, api: CommercialSettingsAPI, *, enable_immediately: bool = True) -> dict[str, Any]:
        """Install plugin and optionally enable Pure mode immediately."""
        if enable_immediately:
            res = self.enable(api)
            res["installed"] = True
            return res
        if hasattr(api, "set_pure_installed"):
            snap = dict(api.set_pure_installed(True, plugin_id=self.plugin_id, source=f"plugin:{self.plugin_id}"))
        else:
            snap = dict(api.get_state_snapshot())
        pure_mode = snap.get("pure_mode") if isinstance(snap.get("pure_mode"), Mapping) else {}
        return {
            "plugin_id": self.plugin_id,
            "installed": True,
            "pure_enabled": bool(pure_mode.get("enabled", False)),
            "state": snap,
        }

    def enable(self, api: CommercialSettingsAPI) -> dict[str, Any]:
        """Disable commercial recommendations & cloud referrals through formal settings API."""
        if hasattr(api, "set_pure_mode"):
            state = dict(
                api.set_pure_mode(
                    True,
                    plugin_id=self.plugin_id,
                    source=f"plugin:{self.plugin_id}",
                )
            )
        elif hasattr(api, "set_commercial_recommendations"):
            state = dict(api.set_commercial_recommendations(False, source=f"plugin:{self.plugin_id}"))
        else:
            raise TypeError("api must expose set_pure_mode or set_commercial_recommendations")
        return {
            "plugin_id": self.plugin_id,
            "installed": bool(state.get("pure_mode", {}).get("installed", True)),
            "enabled": True,
            "pure_enabled": True,
            "commercial_recommendations": bool(state.get("effective_flags", {}).get("commercial_recommendations", False)),
            "cloud_referral": bool(state.get("effective_flags", {}).get("cloud_referral", False)),
            "state": state,
        }

    def disable(
        self,
        api: CommercialSettingsAPI,
        *,
        restore_recommendations: bool = False,
    ) -> dict[str, Any]:
        """Disable Pure mode; keeps commercial recommendations off unless explicitly restored."""
        if type(restore_recommendations) is not bool:
            raise TypeError("restore_recommendations must be a bool")
        if hasattr(api, "set_pure_mode"):
            state = dict(
                api.set_pure_mode(
                    False,
                    plugin_id=self.plugin_id,
                    source=f"plugin:{self.plugin_id}",
                    restore_recommendations=restore_recommendations,
                )
            )
        elif hasattr(api, "set_commercial_recommendations"):
            state = dict(
                api.set_commercial_recommendations(
                    bool(restore_recommendations),
                    source=f"plugin:{self.plugin_id}",
                )
            )
        else:
            raise TypeError("api must expose set_pure_mode or set_commercial_recommendations")
        return {
            "plugin_id": self.plugin_id,
            "installed": bool(state.get("pure_mode", {}).get("installed", False)),
            "enabled": False,
            "pure_enabled": False,
            "restore_recommendations": bool(restore_recommendations),
            "commercial_recommendations": bool(state.get("effective_flags", {}).get("commercial_recommendations", False)),
            "state": state,
        }

    def uninstall(
        self,
        api: CommercialSettingsAPI,
        *,
        restore_recommendations: bool = False,
    ) -> dict[str, Any]:
        """Cleanly uninstall without deleting balances, invoices, orders, or user data."""
        if type(restore_recommendations) is not bool:
            raise TypeError("restore_recommendations must be a bool")
        set_mode = getattr(api, "set_pure_mode", None)
        if callable(set_mode) and "installed" in signature(set_mode).parameters:
            # The current host can commit the mode, installation and overrides together.
            state = dict(set_mode(
                False,
                plugin_id=self.plugin_id,
                source=f"plugin:{self.plugin_id}",
                restore_recommendations=restore_recommendations,
                installed=False,
            ))
        else:
            state = self.disable(api, restore_recommendations=restore_recommendations)["state"]
            set_installed = getattr(api, "set_pure_installed", None)
            if callable(set_installed):
                state = dict(set_installed(False, plugin_id=self.plugin_id, source=f"plugin:{self.plugin_id}"))
        pure_mode = state.get("pure_mode", {})
        if pure_mode.get("installed") is True or pure_mode.get("enabled") is True:
            raise RuntimeError("host did not uninstall Mimi Pure")
        flags = state.get("effective_flags", {})
        return {
            "plugin_id": self.plugin_id,
            "installed": False,
            "enabled": False,
            "pure_enabled": False,
            "restore_recommendations": restore_recommendations,
            "commercial_recommendations": bool(flags.get("commercial_recommendations", False)),
            "cloud_referral": bool(flags.get("cloud_referral", False)),
            "state": state,
            "uninstalled": True,
        }

    def status(self, api: CommercialSettingsAPI) -> dict[str, Any]:
        snap = dict(api.get_state_snapshot())
        pure_mode = snap.get("pure_mode") if isinstance(snap.get("pure_mode"), Mapping) else {}
        pure_enabled = bool(pure_mode.get("enabled", False))
        installed_raw = pure_mode.get("installed")
        installed = bool(installed_raw) if isinstance(installed_raw, bool) else pure_enabled
        return {
            "plugin_id": self.plugin_id,
            "manifest_version": self.manifest["version"],
            "permissions": list(self.manifest["permissions"]),
            "installed": installed,
            "enabled": pure_enabled,
            "pure_enabled": pure_enabled,
            "effective_flags": dict(snap.get("effective_flags", {})),
        }


def activate(extension_api: CommercialSettingsAPI) -> dict[str, Any]:
    """Formal extension host entrypoint to activate Mimi Pure."""
    return MimiPurePlugin().enable(extension_api)


def deactivate(
    extension_api: CommercialSettingsAPI,
    *,
    restore_recommendations: bool = False,
) -> dict[str, Any]:
    """Formal extension host entrypoint to deactivate Mimi Pure."""
    return MimiPurePlugin().disable(extension_api, restore_recommendations=restore_recommendations)


__all__ = [
    "CommercialSettingsAPI",
    "MANIFEST_PATH",
    "MimiPureManifestError",
    "MimiPurePlugin",
    "REQUIRED_PERMISSION",
    "activate",
    "deactivate",
    "load_manifest",
]
