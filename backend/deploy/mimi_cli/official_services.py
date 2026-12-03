"""BZ03: Thin, replaceable Official Services configuration & commercial surface policy module.

Design invariants:
- Persists under `state_root` as an atomic `0600` JSON file (`official_services.json`).
- Versioned distribution flags (`official_t0`, `cloud_referral`, `commercial_recommendations`)
  are merged with `user_overrides`; server config updates NEVER overwrite an explicit
  user disable (`False`).
- Strict commercial surface allowlist: ONLY `first_run_service_picker`,
  `model_settings_balance`, and `cloud_buying_advisor` may display commercial entries.
  `cloud_buying_advisor` is the dedicated view opened by an active cloud-shopping choice.
  Hosting or shopping intent inside a conversation does not change its surface.
  `chat`, `research`, `genui`, `task_result`, and any other surface are hard-denied.
- Explicit disclosures (`官方T0付费服务`, `腾讯云推广链接，可能获得佣金`) and mandatory
  same-screen non-referral / BYO / custom provider alternatives are always returned.
- Core settings direct toggle (`set_commercial_recommendations(enabled=...)`) works
  without installing Mimi Pure.
- Zero secrets, merchant keys, private upstream credentials, or user profile PII are
  stored or returned.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import stat
import threading
from typing import Any, Mapping


CONFIG_SCHEMA = "mimi-official-services/1"
CONFIG_SCHEMA_VERSION = 1

DISTRIBUTION_FLAGS: tuple[str, ...] = (
    "official_t0",
    "cloud_referral",
    "commercial_recommendations",
)

_OFFICIAL_T0_SURFACES = frozenset({"first_run_service_picker", "model_settings_balance"})
ALLOWED_COMMERCIAL_SURFACES = _OFFICIAL_T0_SURFACES | {"cloud_buying_advisor"}

DENIED_COMMERCIAL_SURFACES: frozenset[str] = frozenset(
    {
        "chat",
        "research",
        "genui",
        "task_result",
    }
)

OFFICIAL_T0_DISCLOSURE = "官方T0付费服务"
CLOUD_REFERRAL_DISCLOSURE = "腾讯云推广链接，可能获得佣金"

_FORBIDDEN_SECRET_FIELDS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "secret",
        "secret_key",
        "merchant_key",
        "private_key",
        "password",
        "access_token",
        "refresh_token",
        "bearer_token",
        "user_profile",
        "email",
        "phone",
        "id_card",
        "bank_card",
        "cvv",
    }
)


NEUTRAL_SERVICE_ALTERNATIVES: tuple[dict[str, Any], ...] = (
    {
        "id": "byok",
        "label": "使用自己的模型 (BYOK)",
        "is_commercial": False,
        "is_referral": False,
        "requires_invite_code": False,
        "requires_official_account": False,
        "supports_custom_provider": True,
        "host_modes": ["local", "remote"],
    },
    {
        "id": "self_hosted",
        "label": "连接自部署秘秘",
        "is_commercial": False,
        "is_referral": False,
        "requires_invite_code": False,
        "requires_official_account": False,
        "supports_custom_provider": True,
        "host_modes": ["remote"],
    },
)

NEUTRAL_CLOUD_ALTERNATIVES: tuple[dict[str, Any], ...] = (
    {
        "id": "tencent_cloud_direct",
        "label": "腾讯云官方选购入口（无返佣直连）",
        "provider": "tencent_cloud",
        "is_referral": False,
        "urls": {
            "cn_cvm": "https://cloud.tencent.com/product/cvm",
            "cn_lighthouse": "https://cloud.tencent.com/product/lighthouse",
            "intl_cvm": "https://intl.cloud.tencent.com/product/cvm",
            "intl_lighthouse": "https://intl.cloud.tencent.com/product/lighthouse",
        },
    },
    {
        "id": "byo_mac",
        "label": "使用自己的 Mac (BYO Mac)",
        "provider": "byo_mac",
        "is_referral": False,
    },
    {
        "id": "byo_server",
        "label": "使用自己的服务器 (BYO Server)",
        "provider": "byo_server",
        "is_referral": False,
    },
    {
        "id": "other_clouds",
        "label": "其他云厂商或自定义供应商（用户自行直购）",
        "provider": "custom_cloud",
        "is_referral": False,
    },
)


class OfficialServicesError(ValueError):
    """Structured error for official services config & surface policy violations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _contains_forbidden_fields(payload: Any) -> str | None:
    if isinstance(payload, Mapping):
        for k, v in payload.items():
            key_norm = str(k).strip().lower()
            if key_norm in _FORBIDDEN_SECRET_FIELDS:
                return key_norm
            found = _contains_forbidden_fields(v)
            if found is not None:
                return found
    elif isinstance(payload, (list, tuple)):
        for item in payload:
            found = _contains_forbidden_fields(item)
            if found is not None:
                return found
    return None


def _atomic_write_private_json(path: Path, payload: Mapping[str, Any]) -> None:
    forbidden = _contains_forbidden_fields(payload)
    if forbidden is not None:
        raise OfficialServicesError(
            "E_FORBIDDEN_SECRET_OR_PII_FIELD",
            f"Refusing to persist secret/merchant/profile field {forbidden!r} in official_services config",
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    raw = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def is_commercial_surface_allowed(surface: str) -> bool:
    """Return True ONLY for the three frozen commercial surfaces; hard-deny all others."""
    if not isinstance(surface, str):
        return False
    normalized = surface.strip()
    if normalized in DENIED_COMMERCIAL_SURFACES:
        return False
    return normalized in ALLOWED_COMMERCIAL_SURFACES


class OfficialServicesConfigStore:
    """Thin replaceable store for Official T0 / Cloud Referral distribution flags & user overrides."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        config_filename: str = "official_services.json",
    ) -> None:
        if "/" in config_filename or "\\" in config_filename or not config_filename.strip():
            raise OfficialServicesError("E_INVALID_CONFIG_FILENAME", f"Invalid config filename: {config_filename!r}")
        self.state_root = Path(state_root)
        self.state_root.mkdir(parents=True, exist_ok=True)
        try:
            st = self.state_root.lstat()
            if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and (st.st_mode & 0o077):
                os.chmod(self.state_root, 0o700)
        except OSError:
            pass
        self.config_path = self.state_root / config_filename
        self._lock = threading.RLock()
        self._state: dict[str, Any] = self._default_state()
        if self.config_path.exists():
            self._load_locked()
        else:
            self._persist_locked()

    @staticmethod
    def _default_state() -> dict[str, Any]:
        return {
            "schema": CONFIG_SCHEMA,
            "schema_version": CONFIG_SCHEMA_VERSION,
            "server_config_version": 0,
            "distribution_flags": {k: True for k in DISTRIBUTION_FLAGS},
            "user_overrides": {k: None for k in DISTRIBUTION_FLAGS},
            "pure_mode": {
                "enabled": False,
                "installed": False,
                "plugin_id": None,
                "source": None,
                "updated_at": None,
            },
            "last_toggle_source": None,
            "updated_at": _utc_now_iso(),
        }

    def _load_locked(self) -> None:
        st = self.config_path.lstat()
        if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
            raise OfficialServicesError("E_INVALID_CONFIG_FILE", "official_services.json must be a regular file")
        if st.st_uid != os.getuid() or (st.st_mode & 0o077):
            raise OfficialServicesError("E_INSECURE_CONFIG_PERMISSIONS", "official_services.json must be 0600 owned by user")
        loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict) or loaded.get("schema") != CONFIG_SCHEMA:
            raise OfficialServicesError("E_UNSUPPORTED_CONFIG_SCHEMA", "Unsupported official_services config schema")
        forbidden = _contains_forbidden_fields(loaded)
        if forbidden is not None:
            raise OfficialServicesError("E_FORBIDDEN_SECRET_OR_PII_FIELD", f"Forbidden field {forbidden!r} in config")

        state = self._default_state()
        state["server_config_version"] = int(loaded.get("server_config_version", 0))
        dist = loaded.get("distribution_flags", {})
        overrides = loaded.get("user_overrides", {})
        if isinstance(dist, Mapping):
            for k in DISTRIBUTION_FLAGS:
                if isinstance(dist.get(k), bool):
                    state["distribution_flags"][k] = dist[k]
        if isinstance(overrides, Mapping):
            for k in DISTRIBUTION_FLAGS:
                v = overrides.get(k)
                if v is None or isinstance(v, bool):
                    state["user_overrides"][k] = v
        pure = loaded.get("pure_mode")
        if isinstance(pure, Mapping):
            enabled_val = bool(pure.get("enabled", False))
            installed_raw = pure.get("installed")
            installed_val = bool(installed_raw) if isinstance(installed_raw, bool) else enabled_val
            state["pure_mode"] = {
                "enabled": enabled_val,
                "installed": installed_val,
                "plugin_id": pure.get("plugin_id"),
                "source": pure.get("source"),
                "updated_at": pure.get("updated_at"),
            }
        state["last_toggle_source"] = loaded.get("last_toggle_source")
        state["updated_at"] = loaded.get("updated_at") or _utc_now_iso()
        self._state = state

    def _persist_locked(self) -> None:
        self._state["updated_at"] = _utc_now_iso()
        _atomic_write_private_json(self.config_path, self._state)

    def effective_flags(self) -> dict[str, bool]:
        """Compute effective flags by merging server distribution_flags with user_overrides.

        Explicit user disable (`False`) ALWAYS wins over server distribution flags.
        Active Mimi Pure suppresses recommendations and referrals while preserving Official T0 access.
        """
        with self._lock:
            merged: dict[str, bool] = {}
            for key in DISTRIBUTION_FLAGS:
                override = self._state["user_overrides"].get(key)
                dist = bool(self._state["distribution_flags"].get(key, True))
                if override is False:
                    merged[key] = False
                elif override is True:
                    # User re-enable allows commercial surface unless server pulled official_t0 itself offline
                    merged[key] = dist if key == "official_t0" and not dist else True
                else:
                    merged[key] = dist
            if self._state["pure_mode"]["enabled"]:
                merged["commercial_recommendations"] = False
                merged["cloud_referral"] = False
            return merged

    def get_state_snapshot(self) -> dict[str, Any]:
        """Return a safe, secret-free snapshot including effective flags."""
        with self._lock:
            snap = json.loads(json.dumps(self._state))
            snap["effective_flags"] = self.effective_flags()
            return snap

    def apply_server_config(
        self,
        *,
        version: int,
        flags: Mapping[str, bool],
        trusted: bool = True,
    ) -> dict[str, Any]:
        """Apply a trusted, versioned server distribution config without ever overwriting user disables."""
        if not trusted:
            raise OfficialServicesError("E_UNTRUSTED_SERVER_CONFIG", "Untrusted server config rejected")
        if type(version) is not int or version < 0:
            raise OfficialServicesError("E_INVALID_CONFIG_VERSION", f"Invalid server config version: {version!r}")
        if not isinstance(flags, Mapping):
            raise OfficialServicesError("E_INVALID_FLAGS", "flags must be a mapping")
        unknown = set(flags.keys()) - set(DISTRIBUTION_FLAGS)
        if unknown:
            raise OfficialServicesError("E_UNKNOWN_DISTRIBUTION_FLAGS", f"Unknown distribution flags: {sorted(unknown)}")
        for k, v in flags.items():
            if type(v) is not bool:
                raise OfficialServicesError("E_INVALID_FLAG_VALUE", f"Flag {k!r} must be bool, got {v!r}")

        with self._lock:
            current_version = int(self._state["server_config_version"])
            if version < current_version:
                raise OfficialServicesError(
                    "E_STALE_SERVER_CONFIG",
                    f"Refusing server config downgrade from v{current_version} to v{version}",
                )
            for k, v in flags.items():
                self._state["distribution_flags"][k] = v
                # Critical invariant: NEVER overwrite an explicit user disable (`False`).
                if self._state["user_overrides"].get(k) is False:
                    continue
            self._state["server_config_version"] = version
            self._persist_locked()
            return self.get_state_snapshot()

    def set_commercial_recommendations(
        self,
        enabled: bool,
        *,
        source: str = "core_settings",
    ) -> dict[str, Any]:
        """Directly toggle commercial recommendations from core settings (no Mimi Pure required)."""
        if type(enabled) is not bool:
            raise OfficialServicesError("E_INVALID_FLAG_VALUE", "enabled must be bool")
        if not isinstance(source, str) or not source.strip():
            raise OfficialServicesError("E_INVALID_SOURCE", "source must be non-empty string")
        with self._lock:
            self._state["user_overrides"]["commercial_recommendations"] = enabled
            if enabled:
                # Explicit user re-enable clears active pure_mode suppression on commercial_recommendations.
                if self._state["user_overrides"].get("cloud_referral") is False and self._state["pure_mode"].get("enabled"):
                    self._state["user_overrides"]["cloud_referral"] = True
                if self._state["pure_mode"].get("enabled"):
                    self._state["pure_mode"] = {
                        "enabled": False,
                        "installed": bool(self._state["pure_mode"].get("installed", False)),
                        "plugin_id": self._state["pure_mode"].get("plugin_id"),
                        "source": source.strip(),
                        "updated_at": _utc_now_iso(),
                    }
            self._state["last_toggle_source"] = source.strip()
            self._persist_locked()
            return self.get_state_snapshot()

    def set_user_override(
        self,
        flag: str,
        enabled: bool | None,
        *,
        source: str = "core_settings",
    ) -> dict[str, Any]:
        """Set or clear a user override for a specific distribution flag."""
        if flag not in DISTRIBUTION_FLAGS:
            raise OfficialServicesError("E_UNKNOWN_DISTRIBUTION_FLAGS", f"Unknown flag: {flag!r}")
        if enabled is not None and type(enabled) is not bool:
            raise OfficialServicesError("E_INVALID_FLAG_VALUE", f"Override for {flag!r} must be bool or None")
        with self._lock:
            self._state["user_overrides"][flag] = enabled
            self._state["last_toggle_source"] = source.strip() if isinstance(source, str) and source.strip() else "core_settings"
            self._persist_locked()
            return self.get_state_snapshot()

    def set_pure_installed(
        self,
        installed: bool,
        *,
        plugin_id: str = "mimi-pure",
        source: str = "plugin:mimi-pure",
    ) -> dict[str, Any]:
        """Persist plugin installation state (`installed: bool`) in official_services.json."""
        if type(installed) is not bool:
            raise OfficialServicesError("E_INVALID_FLAG_VALUE", "installed must be bool")
        if not installed:
            return self.set_pure_mode(False, installed=False, plugin_id=plugin_id, source=source)
        with self._lock:
            prev_enabled = bool(self._state["pure_mode"].get("enabled", False))
            self._state["pure_mode"] = {
                "enabled": prev_enabled,
                "installed": installed,
                "plugin_id": plugin_id,
                "source": source,
                "updated_at": _utc_now_iso(),
            }
            self._state["last_toggle_source"] = source
            self._persist_locked()
            return self.get_state_snapshot()

    def set_pure_mode(
        self,
        enabled: bool,
        *,
        plugin_id: str = "mimi-pure",
        source: str = "plugin:mimi-pure",
        restore_recommendations: bool = False,
        installed: bool | None = None,
    ) -> dict[str, Any]:
        """Formal extension API entry used by Mimi Pure.

        Never touches paid balances, invoices, orders, user data, active Official T0 model,
        or charges. State persists across restarts, migrations, and OTA upgrades until
        explicitly re-enabled.
        """
        if type(enabled) is not bool:
            raise OfficialServicesError("E_INVALID_FLAG_VALUE", "enabled must be bool")
        if installed is not None and type(installed) is not bool:
            raise OfficialServicesError("E_INVALID_FLAG_VALUE", "installed must be bool")
        with self._lock:
            if enabled:
                next_installed = True if installed is None else installed
                self._state["user_overrides"]["commercial_recommendations"] = False
                self._state["user_overrides"]["cloud_referral"] = False
                self._state["pure_mode"] = {
                    "enabled": True,
                    "installed": next_installed,
                    "plugin_id": plugin_id,
                    "source": source,
                    "updated_at": _utc_now_iso(),
                }
            else:
                was_enabled = self._state["pure_mode"]["enabled"]
                prev_installed = bool(self._state["pure_mode"].get("installed", False))
                next_installed = prev_installed if installed is None else installed
                self._state["pure_mode"] = {
                    "enabled": False,
                    "installed": next_installed,
                    "plugin_id": plugin_id,
                    "source": source,
                    "updated_at": _utc_now_iso(),
                }
                if restore_recommendations:
                    self._state["user_overrides"]["commercial_recommendations"] = True
                    self._state["user_overrides"]["cloud_referral"] = True
                elif was_enabled:
                    self._state["user_overrides"]["commercial_recommendations"] = False
                    self._state["user_overrides"]["cloud_referral"] = False
            self._state["last_toggle_source"] = source
            self._persist_locked()
            return self.get_state_snapshot()

    def apply_ota_or_migration(
        self,
        *,
        server_version: int | None = None,
        server_flags: Mapping[str, bool] | None = None,
    ) -> dict[str, Any]:
        """Simulate/apply OTA upgrade or migration while preserving user overrides & Pure mode."""
        with self._lock:
            if server_version is not None or server_flags is not None:
                ver = server_version if server_version is not None else int(self._state["server_config_version"])
                flags = server_flags if server_flags is not None else dict(self._state["distribution_flags"])
                return self.apply_server_config(version=ver, flags=flags, trusted=True)
            self._persist_locked()
            return self.get_state_snapshot()

    def is_commercial_surface_allowed(self, surface: str) -> bool:
        return is_commercial_surface_allowed(surface)

    def get_surface_presentation(
        self,
        surface: str,
        *,
        existing_t0_user: bool = False,
    ) -> dict[str, Any]:
        """Return commercial visibility, disclosures, and mandatory neutral alternatives for a UI surface.

        Hard-denies `chat`, `research`, `genui`, `task_result`, and any non-allowlisted surface.
        """
        if not is_commercial_surface_allowed(surface):
            return {
                "surface": surface,
                "allowed": False,
                "reason": "commercial_surface_denied",
                "show_official_t0_promo": False,
                "show_cloud_referral": False,
                "show_purchase_prompt": False,
                "show_account_billing_access": False,
                "disclosures": {},
                "entries": [],
                "alternatives": [],
                "pure_mode_enabled": bool(self._state["pure_mode"].get("enabled")),
            }

        surface = surface.strip()
        with self._lock:
            eff = self.effective_flags()
            pure_enabled = self._state["pure_mode"]["enabled"]
        is_cloud_advisor = surface == "cloud_buying_advisor"
        commercial_on = eff["commercial_recommendations"]
        show_official_t0_promo = commercial_on and eff["official_t0"] and surface in _OFFICIAL_T0_SURFACES
        show_cloud_referral = commercial_on and eff["cloud_referral"] and is_cloud_advisor
        # Existing T0 users retain direct access to their balance/invoices/billing even in Pure mode.
        show_account_billing_access = show_official_t0_promo or bool(
            existing_t0_user and surface == "model_settings_balance"
        )

        disclosures: dict[str, str] = {}
        entries: list[dict[str, Any]] = []
        if show_official_t0_promo:
            disclosures["official_t0"] = OFFICIAL_T0_DISCLOSURE
            entries.append(
                {
                    "id": "official_t0",
                    "label": "使用秘秘官方服务",
                    "disclosure": OFFICIAL_T0_DISCLOSURE,
                    "is_commercial": True,
                    "requires_account_or_quota": True,
                    "bundled_with_free_features": False,
                    "auto_purchase": False,
                }
            )
        elif show_account_billing_access:
            disclosures["official_t0"] = OFFICIAL_T0_DISCLOSURE

        if show_cloud_referral:
            disclosures["cloud_referral"] = CLOUD_REFERRAL_DISCLOSURE
            entries.append(
                {
                    "id": "tencent_cloud_referral",
                    "label": "腾讯云选购推荐",
                    "disclosure": CLOUD_REFERRAL_DISCLOSURE,
                    "is_commercial": True,
                    "is_referral": True,
                    "auto_open_browser": False,
                    "attribution_cookies": False,
                    "background_redirect": False,
                }
            )

        alternatives = (
            list(NEUTRAL_CLOUD_ALTERNATIVES)
            if is_cloud_advisor
            else list(NEUTRAL_SERVICE_ALTERNATIVES)
        )

        return {
            "surface": surface,
            "allowed": True,
            "show_official_t0_promo": show_official_t0_promo,
            "show_cloud_referral": show_cloud_referral,
            "show_purchase_prompt": show_official_t0_promo or show_cloud_referral,
            "show_account_billing_access": show_account_billing_access,
            "disclosures": disclosures,
            "entries": entries,
            "alternatives": alternatives,
            "pure_mode_enabled": pure_enabled,
            "effective_flags": eff,
        }


__all__ = [
    "ALLOWED_COMMERCIAL_SURFACES",
    "CLOUD_REFERRAL_DISCLOSURE",
    "CONFIG_SCHEMA",
    "CONFIG_SCHEMA_VERSION",
    "DENIED_COMMERCIAL_SURFACES",
    "DISTRIBUTION_FLAGS",
    "NEUTRAL_CLOUD_ALTERNATIVES",
    "NEUTRAL_SERVICE_ALTERNATIVES",
    "OFFICIAL_T0_DISCLOSURE",
    "OfficialServicesConfigStore",
    "OfficialServicesError",
    "is_commercial_surface_allowed",
]
