"""Unified Plugin Gateway (V17P-W06).

Single logical control plane seam coordinating:
- W08 `MarketClient` (format-1 discovery, search, inspect, compatibility)
- W03 `InstallerCliBridge` (`plan-install/update/remove`, `apply-plan`, `rollback`, `reconcile`)
- W04 `CordisWorkerBridge` (OS-isolated Node/Cordis host over 0600 UDS / NDJSON `v17p-ipc/1`)
- W05 `CanonicalMcpManager` (stdio & Streamable HTTP MCP with single runtime owner)
- W07 `HostAuthorityAdapter` + `CredentialBroker` + `RevocationFence` + `os_isolation`
- Pluggable `hermes-native` & `external-agent` adapters (NEVER mutating Core `NAMED_TOOLS`)

Security & lifecycle guarantees:
- Separate explicit approvals (`install_approved`, `build_script_approved`, `grant_approved`).
- Per-plugin operation serialization via per-plugin RLock.
- Monotonic ABA host generation & installation generation fencing.
- Pre-transport revocation/disable/schema/authority gating (transport counter delta == 0 on denial).
- Immediate retirement of tool visibility on disable, revoke, remove, or crash.
- Confined MCP Apps `ui/initialize` / `ui/action` -> `ui/tool_result` / `ui/dispose` broker.
- Honest readiness via `evaluate_readiness` (never READY from persisted metadata alone).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import secrets
import sys
import threading
import time
import uuid
from typing import Any

from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    CapabilityGrant,
    HostIdentityRef,
    InstallPlan,
    MCP_APP_PROTOCOL_VERSION,
    MIMI_UI_CONTRACT,
    McpAppBridgeMessage,
    McpAppScope,
    PluginCapabilityBinding,
    PluginContractError,
    PluginDescriptor,
    ReadinessEvidence,
    assert_no_model_authority_claims,
    assert_runtime_state_consistent,
    contains_secret_literal,
    evaluate_readiness,
    make_error_envelope,
    sanitize_error_message,
    strip_plugin_model_bindings,
    validate_mcp_app_bridge_message,
    validate_plan_for_apply,
    validate_plugin_descriptor,
    validate_plugin_id,
)
from adapters.plugin_gateway.contracts.errors import has_path_traversal
from adapters.plugin_gateway.contracts.manifest import CREDENTIAL_REF_ID_RE, UI_RESOURCE_URI_RE
from adapters.plugin_gateway.inventory import (
    CatalogCapabilityEntry,
    CatalogPluginEntry,
    PluginInventory,
)
from adapters.plugin_gateway.ipc_bridge import CordisWorkerBridge, InstallerCliBridge
from adapters.plugin_gateway.market_client import HostCompatibilityConfig, MarketClient
from adapters.plugin_gateway.mcp import (
    CancelToken,
    CanonicalMcpManager,
    McpInvocationContext,
    McpServerConfig,
    OwnerKey,
)
from adapters.plugin_gateway.projection import (
    PluginEventStream,
    error_code_to_activity_status,
    project_invocation_result,
    validate_arguments_against_schema,
)
from adapters.plugin_gateway.security import (
    CredentialBroker,
    DEFAULT_SANDBOX_EXEC_PATH,
    HostAuthorityAdapter,
    RevocationFence,
)
from adapters.plugin_gateway.store_adapter import (
    PluginStoreAdapter,
    _write_json_atomic,
    assert_no_secrets_in_payload,
    utc_now_iso,
)
from adapters.plugin_gateway.ext_apps_catalog import (
    EXT_APP_CATEGORIES,
    OFFICIAL_EXT_APPS,
    OFFICIAL_EXT_APPS_BUNDLE_VERSION,
    OFFICIAL_SKILLS,
    build_ext_app_descriptor,
    resolve_ext_app_spec,
    resolve_ext_app_stdio_command,
)


def _ensure_core_importable() -> None:
    core_dir = Path(__file__).resolve().parents[2] / "core"
    if core_dir.is_dir() and str(core_dir) not in sys.path:
        sys.path.append(str(core_dir))


_ensure_core_importable()

from assisthub_core.tools.authority import HostAuthority, HostIdentity  # noqa: E402


def _default_admin_permits(identity: HostIdentity, action: str, plugin_id: str) -> bool:
    return bool(identity and identity.principal and identity.profile and action and plugin_id)


def validate_credential_ref_value(value: Any, *, path: str = "$.credential_ref") -> str:
    """Validate a non-secret credential reference identifier, failing closed with E_BAD_MANIFEST."""
    if not isinstance(value, str) or not value.strip():
        raise PluginContractError(
            "E_BAD_MANIFEST",
            "credential_ref must be a non-empty string identifier",
            path=path,
        )
    if value != value.strip() or contains_secret_literal(value) or CREDENTIAL_REF_ID_RE.fullmatch(value) is None:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            "credential_ref must be a safe non-secret identifier (raw secrets are forbidden)",
            path=path,
        )
    return value


def resolve_credential_ref_id(
    config: Mapping[str, Any] | None,
    *,
    path: str = "$.config",
) -> str | None:
    """Resolve canonical `credential_ref` and legacy `credential_ref_id` identically.

    Fails closed (`E_BAD_MANIFEST`) if both are supplied with conflicting values or
    if either carries raw secret literals or invalid identifier syntax.
    """
    if not isinstance(config, Mapping):
        return None
    has_canonical = "credential_ref" in config and config.get("credential_ref") is not None
    has_legacy = "credential_ref_id" in config and config.get("credential_ref_id") is not None
    if not has_canonical and not has_legacy:
        return None

    canonical_val = (
        validate_credential_ref_value(config.get("credential_ref"), path=f"{path}.credential_ref")
        if has_canonical
        else None
    )
    legacy_val = (
        validate_credential_ref_value(config.get("credential_ref_id"), path=f"{path}.credential_ref_id")
        if has_legacy
        else None
    )
    if canonical_val is not None and legacy_val is not None and canonical_val != legacy_val:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            "Conflicting credential_ref and credential_ref_id values supplied",
            path=path,
        )
    return canonical_val if canonical_val is not None else legacy_val


def normalize_credential_ref_config(
    config: Mapping[str, Any],
    *,
    path: str = "$.config",
) -> dict[str, Any]:
    """Validate and canonicalize `credential_ref` / `credential_ref_id` inside a plugin config mapping."""
    if not isinstance(config, Mapping):
        raise PluginContractError("E_BAD_MANIFEST", "config must be a JSON object", path=path)
    out = dict(config)
    resolved = resolve_credential_ref_id(out, path=path)
    if resolved is not None:
        out["credential_ref"] = resolved
        out.pop("credential_ref_id", None)
    else:
        if "credential_ref" in out and out["credential_ref"] is None:
            out.pop("credential_ref", None)
        if "credential_ref_id" in out and out["credential_ref_id"] is None:
            out.pop("credential_ref_id", None)
    return out


_MCP_RUNTIME_CONFIG_KEYS = frozenset((
    "transport",
    "url",
    "command",
    "env",
    "explicit_env_allowlist",
    "cwd",
    "framing",
    "headers",
    "credential_ref",
    "credential_ref_id",
    "scope_key",
    "connection_key",
    "max_frame_bytes",
))


@dataclass
class _ActiveCallControl:
    request_id: str
    call_id: str
    plugin_id: str
    runtime_kind: str
    cancel_fn: Callable[[str], None]
    cancel_token: CancelToken | None = None
    session_id: str = "session-default"
    run_id: str = "run-default"
    activity_id: str = ""
    version: str = "0.0.0"
    tool_name: str = ""
    generation: int = 1
    principal: str = ""
    profile: str = ""
    account: str = ""
    task_scope: str = "default"


@dataclass
class _McpAppSession:
    scope: McpAppScope
    plugin_id: str
    installation_id: str
    raw_provider_id: str
    resource_uri: str
    sandbox: str
    principal: str
    profile: str
    account: str
    grant_id: str | None = None
    disposed: bool = False


@dataclass(frozen=True)
class _ChatAppReceipt:
    binding: PluginCapabilityBinding
    grant_id: str
    owner_key: OwnerKey
    session_id: str
    run_id: str
    message_id: str | None
    resource_uri: str
    expires_at: float
    request_id: str = ""
    mutating: bool = False
    allow_non_readonly: bool = False
    tool_input: dict[str, Any] = field(default_factory=dict)
    tool_result: Any = None
    interaction_receipts: tuple[dict[str, Any], ...] = ()
    expires_at_wall: float = 0.0
    cold_restarted: bool = False


_CHAT_APP_RECEIPT_LIMIT = 512
_CHAT_APP_INTERACTION_LIMIT = 64
_CHAT_APP_RECEIPT_TTL_SECONDS = 10 * 60
_CHAT_APP_TOOL_SCOPES = frozenset(("tool.invoke", "resource.read", "ui.render"))


class UnifiedPluginGateway:
    """Unified control-plane gateway coordinating all Mimi plugin hosts."""

    def __init__(
        self,
        state_root: Path | str,
        *,
        core_authority: HostAuthority | None = None,
        authority_adapter: HostAuthorityAdapter | None = None,
        credential_broker: CredentialBroker | None = None,
        revocation_fence: RevocationFence | None = None,
        mcp_manager: CanonicalMcpManager | None = None,
        market_client: MarketClient | None = None,
        installer_bridge: InstallerCliBridge | None = None,
        cordis_bridge_factory: Callable[..., CordisWorkerBridge] | None = None,
        admin_permits: Callable[[HostIdentity, str, str], bool] | None = None,
        sandbox_runner: Callable[..., Any] | None = None,
        sandbox_exec_path: str = DEFAULT_SANDBOX_EXEC_PATH,
        platform_override: str | None = None,
        machine_override: str | None = None,
        node_bin: str | None = None,
        host_config: HostCompatibilityConfig | Mapping[str, Any] | None = None,
        allow_fixture_file: bool = False,
        max_events: int = 1000,
    ) -> None:
        self.store = PluginStoreAdapter(state_root)
        self.revocation_fence = revocation_fence or (
            authority_adapter.revocation_fence if authority_adapter is not None else RevocationFence()
        )
        self.core_authority = core_authority or (
            authority_adapter.core_authority if authority_adapter is not None else HostAuthority()
        )
        self.authority_adapter = authority_adapter or HostAuthorityAdapter(
            self.core_authority,
            admin_permits=admin_permits or _default_admin_permits,
            revocation_fence=self.revocation_fence,
        )
        self.credential_broker = credential_broker or CredentialBroker(
            revocation_fence=self.revocation_fence,
        )
        self.mcp_manager = mcp_manager or CanonicalMcpManager()
        self.market_client = market_client or MarketClient(
            node_bin=node_bin,
            host_config=dict(host_config) if isinstance(host_config, Mapping) else host_config,
            cache_dir=self.store.layout.cache_dir / "market",
            allow_fixture_file=allow_fixture_file,
        )
        self.installer = installer_bridge or InstallerCliBridge(
            self.store.state_root,
            node_bin=node_bin,
            sandbox_exec_path=sandbox_exec_path,
            platform_override=platform_override,
            machine_override=machine_override,
        )
        self._cordis_bridge_factory = cordis_bridge_factory
        self._sandbox_runner = sandbox_runner
        self._sandbox_exec_path = sandbox_exec_path
        self._platform_override = platform_override
        self._machine_override = machine_override
        self._node_bin = node_bin

        self.inventory = PluginInventory()
        self.events = PluginEventStream(
            max_events=max_events,
            sanitizer=self.credential_broker.sanitize_payload,
        )

        # Locks & runtime state
        self._global_lock = threading.RLock()
        self._plugin_locks: dict[str, threading.RLock] = {}
        self._cordis_bridges: dict[str, CordisWorkerBridge] = {}
        self._mcp_owner_keys: dict[str, OwnerKey] = {}
        self._native_adapters: dict[str, tuple[str, Any]] = {}
        self._active_calls: dict[str, _ActiveCallControl] = {}
        self._app_sessions: dict[tuple[str, str, str, str], _McpAppSession] = {}
        self._chat_app_receipts: dict[str, _ChatAppReceipt] = {}
        self._mutating_request_receipts: dict[str, dict[str, Any]] = {}
        self._receipt_store_corrupted: bool = False
        self._receipt_store_error: str | None = None
        self._event_owners: dict[int, tuple[str, str, str]] = {}

        # Active host-issued grants indexed for fast lookup and pre-activation promotion
        # (grant_id -> CapabilityGrant)
        self._active_grants: dict[str, CapabilityGrant] = {}
        # Pre-activation grant promotion map (initial disabled gen -> enabled gen)
        self._promoted_grant_ids: dict[str, str] = {}
        # Cached Core host_ref bindings for verified server auth dicts keyed by exact HostIdentity
        self._server_host_refs: dict[HostIdentity, str] = {}
        self._server_host_state: dict[tuple[str, str, str, str], HostIdentity] = {}

        # Restore persisted fence watermarks & hydrate catalog as stopped (never READY!)
        self._hydrate_from_store_cold()

    # ------------------------------------------------------------------
    # Locking & Identity Resolution
    # ------------------------------------------------------------------

    def _plugin_lock(self, plugin_id: str) -> threading.RLock:
        with self._global_lock:
            lock = self._plugin_locks.get(plugin_id)
            if lock is None:
                lock = threading.RLock()
                self._plugin_locks[plugin_id] = lock
            return lock

    def _resolve_identity(self, identity: Any) -> tuple[str, HostIdentityRef]:
        """Resolve an authenticated caller identity to (host_ref, HostIdentityRef), failing closed."""
        if identity is None:
            raise PluginContractError("E_AUTH_REQUIRED", "Authenticated host identity is required")

        # Case 1: direct Core HostAuthority bearer ref string
        if isinstance(identity, str):
            _, hi_ref = self.authority_adapter._resolve_current_host_identity(identity)
            return identity, hi_ref

        # Case 2: Core HostIdentity or HostIdentityRef
        if isinstance(identity, (HostIdentity, HostIdentityRef)):
            hi_ref = (
                identity
                if isinstance(identity, HostIdentityRef)
                else HostIdentityRef.from_core_host_identity(identity)
            )
            return self._ensure_server_host_ref(hi_ref), hi_ref

        # Case 3: Server auth dict (`request.auth`)
        if isinstance(identity, Mapping):
            if identity.get("authenticated") is not True:
                raise PluginContractError("E_AUTH_REQUIRED", "Host session is not authenticated")
            principal = identity.get("principal")
            profile = identity.get("profile")
            if not isinstance(principal, str) or not principal.strip() or not isinstance(profile, str) or not profile.strip():
                raise PluginContractError("E_AUTH_REQUIRED", "Authenticated principal and profile are required")

            explicit_ref = identity.get("host_ref")
            if isinstance(explicit_ref, str) and explicit_ref.strip():
                _, hi_ref = self.authority_adapter._resolve_current_host_identity(explicit_ref)
                if hi_ref.principal != principal or hi_ref.profile != profile:
                    raise PluginContractError("E_GRANT_DENIED", "host_ref does not match authenticated principal/profile")
                return explicit_ref, hi_ref

            account = str(identity.get("account") or profile)
            task_scope = str(identity.get("task_scope") or "default")
            gen_raw = identity.get("generation", 1)
            gen = int(gen_raw) if isinstance(gen_raw, int) and not isinstance(gen_raw, bool) and gen_raw >= 1 else 1
            hi_ref = HostIdentityRef(
                principal=principal,
                profile=profile,
                account=account,
                task_scope=task_scope,
                generation=gen,
            )
            return self._ensure_server_host_ref(hi_ref), hi_ref

        raise PluginContractError("E_AUTH_REQUIRED", "Unsupported host identity format")

    def _ensure_server_host_ref(self, hi_ref: HostIdentityRef) -> str:
        core_id = hi_ref.to_core_host_identity()
        scope_key = (hi_ref.principal, hi_ref.profile, hi_ref.account, hi_ref.task_scope)
        with self._global_lock:
            # Advance ABA high-water mark and revoke older bindings for this scope if generation grew
            self.authority_adapter.record_host_generation(hi_ref)
            prev_id = self._server_host_state.get(scope_key)
            if prev_id is not None and prev_id != core_id:
                old_ref = self._server_host_refs.pop(prev_id, None)
                if old_ref is not None:
                    self.core_authority.revoke(old_ref)
            self._server_host_state[scope_key] = core_id

            existing_ref = self._server_host_refs.get(core_id)
            if existing_ref is not None:
                try:
                    self.core_authority.identity(existing_ref)
                    return existing_ref
                except Exception:
                    self._server_host_refs.pop(core_id, None)

            def _current(sk=scope_key):
                return self._server_host_state.get(sk)

            ref = self.core_authority.register(
                current=_current,
                permits=lambda _ident, _dom, _op: True,
                ttl=3600,
            )
            self._server_host_refs[core_id] = ref
            return ref

    # ------------------------------------------------------------------
    # Cold hydration & reconciliation
    # ------------------------------------------------------------------

    def _request_receipts_path(self) -> Path:
        return self.store.layout.cache_entry("request-receipts.json")

    def _chat_app_receipts_path(self) -> Path:
        return self.store.layout.cache_entry("chat-app-receipts.json")

    @staticmethod
    def _receipt_scope_key(hi_ref: HostIdentityRef, request_id: str) -> str:
        payload = json.dumps(
            [hi_ref.principal, hi_ref.profile, hi_ref.account, hi_ref.task_scope, request_id],
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return f"{request_id}::{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"

    def _record_event_owner(self, event: Mapping[str, Any], hi_ref: HostIdentityRef) -> None:
        seq = event.get("seq")
        if type(seq) is not int:
            return
        with self._global_lock:
            self._event_owners[seq] = (hi_ref.principal, hi_ref.profile, hi_ref.account)
            cutoff = seq - (self.events._max_events * 2)
            if cutoff > 0 and len(self._event_owners) > self.events._max_events * 2:
                stale = [k for k in self._event_owners if k < cutoff]
                for k in stale:
                    self._event_owners.pop(k, None)

    def _load_request_receipts(self) -> None:
        path = self._request_receipts_path()
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            with self._global_lock:
                self._receipt_store_corrupted = True
                self._receipt_store_error = sanitize_error_message(f"Corrupt request receipt journal: {exc}")
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("requests"), dict):
            with self._global_lock:
                self._receipt_store_corrupted = True
                self._receipt_store_error = "Corrupt request receipt journal: invalid schema"
            return
        with self._global_lock:
            for rid, rec in raw["requests"].items():
                if isinstance(rid, str) and isinstance(rec, dict):
                    self._mutating_request_receipts[rid] = dict(rec)

    def _save_request_receipts_locked(self) -> None:
        if self._receipt_store_corrupted:
            raise PluginContractError(
                "E_UNKNOWN_SIDE_EFFECT",
                self._receipt_store_error or "Mutating request receipt journal is corrupted; refusing blind write",
                details={"corrupted": True, "requires_readback": True},
            )
        doc = {
            "schema_version": "v17r-request-receipts/1",
            "updated_at": utc_now_iso(),
            "requests": {k: dict(v) for k, v in self._mutating_request_receipts.items()},
        }
        assert_no_secrets_in_payload(doc, "$.request_receipts")
        _write_json_atomic(self._request_receipts_path(), doc, mode=0o600)

    def reconcile_request_id(
        self,
        request_id: str,
        *,
        identity: Any = None,
        resolved_status: str,
        evidence: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve a durably gated UNKNOWN mutating request_id after authoritative readback."""
        _, hi_ref = self._resolve_identity(identity)
        if resolved_status not in ("succeeded", "not_applied"):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "resolved_status must be 'succeeded' or 'not_applied'",
            )
        if not isinstance(evidence, Mapping) or len(evidence) == 0:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Non-empty readback proof/evidence mapping is required for reconciliation",
                path="$.evidence",
            )
        clean_evidence = self.credential_broker.sanitize_payload(dict(evidence))
        if not isinstance(clean_evidence, Mapping) or len(clean_evidence) == 0:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Readback proof/evidence must contain at least one non-secret field",
                path="$.evidence",
            )
        scoped_key = self._receipt_scope_key(hi_ref, request_id)
        with self._global_lock:
            if self._receipt_store_corrupted:
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    self._receipt_store_error or "Mutating request receipt journal is corrupted",
                    details={"corrupted": True, "requires_readback": True},
                )
            found_key: str | None = None
            existing = self._mutating_request_receipts.get(scoped_key)
            if existing is not None:
                found_key = scoped_key
            else:
                legacy = self._mutating_request_receipts.get(request_id)
                if legacy is not None:
                    found_key = request_id
                    existing = legacy
                else:
                    for k, rec in self._mutating_request_receipts.items():
                        if rec.get("request_id") == request_id:
                            found_key = k
                            existing = rec
                            break
            if existing is None or found_key is None:
                return {"request_id": request_id, "status": "not_found"}
            owner_principal = existing.get("principal")
            owner_profile = existing.get("profile")
            owner_account = existing.get("account")
            if (owner_principal, owner_profile, owner_account) != (hi_ref.principal, hi_ref.profile, hi_ref.account):
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Caller is not authorized to reconcile request_id {request_id!r}",
                    details={"request_id": request_id},
                )
            if resolved_status == "not_applied":
                self._mutating_request_receipts.pop(found_key, None)
                self._save_request_receipts_locked()
                return {
                    "request_id": request_id,
                    "status": "not_applied",
                    "retry_permitted": True,
                    "readback_evidence": dict(clean_evidence),
                }
            updated = dict(existing)
            updated["status"] = "succeeded"
            updated["reconciled_at"] = utc_now_iso()
            updated["readback_evidence"] = dict(clean_evidence)
            self._mutating_request_receipts[found_key] = updated
            self._save_request_receipts_locked()
            return dict(updated)

    def _hydrate_from_store_cold(self) -> None:
        fence_snap = self.store.load_fence_state()
        if fence_snap:
            self.authority_adapter.restore_fence_state(fence_snap)
        self._load_request_receipts()

        state_doc = self.store.read_state()
        meta = self.store.read_metadata()
        descriptors = meta.get("descriptors", {})
        configs = meta.get("configs", {})

        for pid, rec in state_doc.get("installations", {}).items():
            desc = descriptors.get(pid) or {}
            cfg = configs.get(pid) or {}
            runtime_kind = str(desc.get("runtime_kind") or cfg.get("runtime_kind") or "mcp")
            compat_class = str(desc.get("compatibility_class") or self._default_compat_class(runtime_kind))
            raw_provider_id = str(
                cfg.get("raw_provider_id")
                or ("cordis-host" if runtime_kind == "dsh-native" else runtime_kind)
            )
            raw_server_id = str(cfg.get("raw_server_id") or pid)
            version = str(rec.get("active_version") or rec.get("desired_version") or "0.0.0")
            gen = int(rec["generation"])
            inst_id = str(rec["installation_id"])
            flags = tuple(rec.get("projection_flags") or ())

            # Register installation in HostAuthorityAdapter if missing or older
            existing_inst = self.authority_adapter.get_installation(inst_id)
            if existing_inst is None:
                try:
                    self.authority_adapter.register_installation(
                        installation_id=inst_id,
                        plugin_id=pid,
                        version=version,
                        generation=gen,
                        enabled=bool(rec.get("enabled", False)) and "revoked" not in flags,
                    )
                except PluginContractError:
                    pass

            # NEVER project runtime_state="ready" on cold start! Always starts "stopped".
            entry = CatalogPluginEntry(
                plugin_id=pid,
                installation_id=inst_id,
                version=version,
                active_version=rec.get("active_version"),
                rollback_version=rec.get("rollback_version"),
                generation=gen,
                runtime_kind=runtime_kind,
                source_kind=str(rec["source_kind"]),
                package_state=str(rec["package_state"]),
                runtime_state="stopped",
                enabled=bool(rec.get("enabled", False)),
                active_grant=False,
                compatible="incompatible" not in flags,
                compatibility_class=compat_class,
                projection_flags=flags,
                raw_provider_id=raw_provider_id,
                raw_server_id=raw_server_id,
                display_alias=cfg.get("display_alias"),
                descriptor=desc or None,
            )
            self.inventory.upsert_plugin(entry)
        self._load_chat_app_receipts()

    def _serialize_chat_app_receipt(self, token: str, rec: _ChatAppReceipt) -> dict[str, Any]:
        return {
            "receipt": token,
            "binding": rec.binding.to_dict(),
            "grant_id": rec.grant_id,
            "owner_key": {
                "scope_key": rec.owner_key.scope_key,
                "connection_key": rec.owner_key.connection_key,
            },
            "session_id": rec.session_id,
            "run_id": rec.run_id,
            "message_id": rec.message_id,
            "resource_uri": rec.resource_uri,
            "request_id": rec.request_id,
            "mutating": bool(rec.mutating),
            "allow_non_readonly": bool(rec.allow_non_readonly),
            "tool_input": self.credential_broker.sanitize_payload(dict(rec.tool_input or {})),
            "tool_result": self.credential_broker.sanitize_payload(rec.tool_result),
            "interaction_receipts": [
                self.credential_broker.sanitize_payload(dict(item))
                for item in rec.interaction_receipts
            ],
            "expires_at_wall": float(rec.expires_at_wall),
        }

    def _save_chat_app_receipts_locked(self) -> None:
        now_wall = time.time()
        live_receipts: dict[str, dict[str, Any]] = {}
        for token, rec in list(self._chat_app_receipts.items()):
            if rec.expires_at_wall <= now_wall:
                del self._chat_app_receipts[token]
                continue
            live_receipts[token] = self._serialize_chat_app_receipt(token, rec)
        doc = {
            "schema_version": "v18-chat-app-receipts/1",
            "updated_at": utc_now_iso(),
            "receipts": live_receipts,
        }
        assert_no_secrets_in_payload(doc, "$.chat_app_receipts")
        _write_json_atomic(self._chat_app_receipts_path(), doc, mode=0o600)

    def _load_chat_app_receipts(self) -> None:
        path = self._chat_app_receipts_path()
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("receipts"), dict):
            return
        now_wall = time.time()
        revoked_grant_ids = {
            str(g.get("grant_id") or "")
            for g in self.store.list_grant_refs()
            if g.get("revoked") is True
        }
        pruned = False
        loaded: dict[str, _ChatAppReceipt] = {}
        for token, item in raw["receipts"].items():
            if not isinstance(token, str) or not token.strip() or not isinstance(item, Mapping):
                pruned = True
                continue
            try:
                expires_wall = float(item.get("expires_at_wall", 0.0))
                if expires_wall <= now_wall:
                    pruned = True
                    continue
                binding = PluginCapabilityBinding.from_dict(item.get("binding"), "$.binding")
                grant_id = str(item.get("grant_id") or "").strip()
                ok_map = item.get("owner_key")
                if not grant_id or not isinstance(ok_map, Mapping):
                    pruned = True
                    continue
                owner_key = OwnerKey(
                    scope_key=str(ok_map.get("scope_key") or ""),
                    connection_key=str(ok_map.get("connection_key") or ""),
                )
                session_id = str(item.get("session_id") or "")
                run_id = str(item.get("run_id") or "")
                raw_mid = item.get("message_id")
                message_id = str(raw_mid) if raw_mid is not None else None
                resource_uri = str(item.get("resource_uri") or "")
                if not session_id or not run_id or not resource_uri:
                    pruned = True
                    continue
                entry = self.inventory.get_plugin(binding.plugin_id)
                if (
                    entry is None
                    or "revoked" in entry.projection_flags
                    or self.revocation_fence.is_plugin_disabled(binding.plugin_id)
                    or self.revocation_fence.is_grant_revoked(grant_id)
                    or grant_id in self.authority_adapter._retired_grant_ids
                    or grant_id in revoked_grant_ids
                    or binding.generation < entry.generation
                ):
                    pruned = True
                    continue
                tool_input = dict(item.get("tool_input") or {}) if isinstance(item.get("tool_input"), Mapping) else {}
                tool_result = item.get("tool_result")
                raw_ir = item.get("interaction_receipts") or ()
                ir_tuple = tuple(dict(r) for r in raw_ir if isinstance(r, Mapping))[-_CHAT_APP_INTERACTION_LIMIT:]
                loaded[token] = _ChatAppReceipt(
                    binding=binding,
                    grant_id=grant_id,
                    owner_key=owner_key,
                    session_id=session_id,
                    run_id=run_id,
                    message_id=message_id,
                    resource_uri=resource_uri,
                    expires_at=expires_wall,
                    request_id=str(item.get("request_id") or ""),
                    mutating=bool(item.get("mutating", False)),
                    allow_non_readonly=bool(item.get("allow_non_readonly", False)),
                    tool_input=tool_input,
                    tool_result=tool_result,
                    interaction_receipts=ir_tuple,
                    expires_at_wall=expires_wall,
                    cold_restarted=True,
                )
            except Exception:
                pruned = True
                continue
        with self._global_lock:
            self._chat_app_receipts.update(loaded)
            if pruned:
                self._save_chat_app_receipts_locked()

    def _purge_persisted_chat_app_receipts_locked(self, *, plugin_id: str | None = None) -> None:
        if plugin_id is not None:
            stale = [
                token for token, record in self._chat_app_receipts.items()
                if record.binding.plugin_id == plugin_id
            ]
            for token in stale:
                del self._chat_app_receipts[token]
        path = self._chat_app_receipts_path()
        if path.is_file() or self._chat_app_receipts:
            self._save_chat_app_receipts_locked()

    @staticmethod
    def _default_compat_class(runtime_kind: str) -> str:
        return {
            "mcp": "standard_mcp",
            "dsh-native": "tested_native_cordis",
            "hermes-native": "hermes_native",
            "external-agent": "external_agent",
        }.get(runtime_kind, "unsupported")

    def _persist_fence_state(self) -> None:
        self.store.save_fence_state(self.authority_adapter.export_fence_state())

    def reconcile_cold_restart(self, identity: Any | None = None) -> dict[str, Any]:
        """Run full cold-restart reconciliation across W03 staging/pointers + live PIDs/handles.

        NEVER projects `runtime_state="ready"` from persisted metadata alone.
        """
        if identity is not None:
            self._resolve_identity(identity)

        installer_report = self.installer.reconcile_cold_restart()

        live_pids: dict[str, int | None] = {}
        live_handles: dict[str, Any] = {}
        with self._global_lock:
            for pid, bridge in self._cordis_bridges.items():
                live_pids[pid] = bridge.pid
                live_handles[pid] = bridge
            for pid, owner_key in self._mcp_owner_keys.items():
                try:
                    st = self.mcp_manager.get_status(owner_key)
                    live_pids[pid] = st.pid
                    if st.runtime_state in ("ready", "starting", "degraded"):
                        live_handles[pid] = st
                except PluginContractError:
                    pass

        store_report = self.store.reconcile_cold_restart(
            live_pids=live_pids,
            live_handles=live_handles,
        )

        # Re-hydrate catalog strictly as stopped/unknown (never READY without live probe!)
        self._hydrate_from_store_cold()
        for pid, prec in store_report["plugins"].items():
            entry = self.inventory.get_plugin(pid)
            if entry is not None:
                entry.runtime_state = prec["runtime_state"]  # "stopped" or "unknown"
                entry.capabilities = []
                self.inventory.retire_plugin(
                    pid,
                    runtime_state=prec["runtime_state"],
                    enabled=entry.enabled,
                    active_grant=entry.active_grant,
                    projection_flags=entry.projection_flags,
                    generation=entry.generation,
                )

        return {
            "reconciled_at": store_report["reconciled_at"],
            "installer": installer_report,
            "store": store_report,
        }

    # ------------------------------------------------------------------
    # Discovery & Market Inspection (W08; zero plugin code execution)
    # ------------------------------------------------------------------

    def discover(
        self,
        identity: Any,
        *,
        url: str,
        text: str = "",
        category: str | None = None,
        labels: list[str] | None = None,
        sort: dict[str, Any] | None = None,
        offset: int = 0,
        limit: int = 50,
        refresh: bool = False,
        allow_stale: bool = True,
        allow_fixture_file: bool | None = None,
    ) -> dict[str, Any]:
        self._resolve_identity(identity)
        installed_state = self.store.list_installations()
        if text or category is not None or labels is not None or sort is not None or offset > 0:
            return self.market_client.search(
                url,
                text=text,
                category=category,
                labels=labels,
                sort=sort,
                offset=offset,
                limit=limit,
                installed_state=installed_state,
                refresh=refresh,
                allow_stale=allow_stale,
                allow_fixture_file=allow_fixture_file,
                raise_on_error=False,
            )
        return self.market_client.discover(
            url,
            installed_state=installed_state,
            refresh=refresh,
            allow_stale=allow_stale,
            allow_fixture_file=allow_fixture_file,
            raise_on_error=False,
        )

    def inspect_plugin(
        self,
        identity: Any,
        *,
        url: str | None = None,
        package_name: str | None = None,
        plugin_id: str | None = None,
        version: str | None = None,
        refresh: bool = False,
        allow_fixture_file: bool | None = None,
    ) -> dict[str, Any]:
        self._resolve_identity(identity)
        installed_state = self.store.list_installations()
        market_info: dict[str, Any] | None = None
        if url and package_name:
            market_info = self.market_client.inspect_plugin(
                url,
                package_name,
                version=version,
                installed_state=installed_state,
                refresh=refresh,
                allow_fixture_file=allow_fixture_file,
                raise_on_error=False,
            )
        local_status = None
        if plugin_id:
            validate_plugin_id(plugin_id, "$.plugin_id")
            local_status = self._plugin_status_dict(plugin_id)
        if market_info is None and local_status is None:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Specify either (url, package_name) or plugin_id to inspect",
            )
        return {
            "market": market_info,
            "installed": local_status,
        }

    # ------------------------------------------------------------------
    # Catalog & Canonical Status Readback
    # ------------------------------------------------------------------

    def list_catalog(
        self,
        identity: Any,
        *,
        runtime_kind: str | None = None,
        include_capabilities: bool = True,
    ) -> dict[str, Any]:
        self._resolve_identity(identity)
        plugins = [
            e.to_dict(include_capabilities=include_capabilities)
            for e in self.inventory.list_plugins(runtime_kind=runtime_kind)
        ]
        capabilities = [
            c.to_dict()
            for c in self.inventory.list_capabilities(runtime_kind=runtime_kind, only_callable=True)
        ]
        return {
            "contract_version": CONTRACT_VERSION,
            "plugins": plugins,
            "capabilities": capabilities,
        }

    def _plugin_status_dict(self, plugin_id: str) -> dict[str, Any]:
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        entry = self.inventory.get_plugin(pid)
        rec = self.store.get_installation(pid)
        if entry is None and rec is None:
            return {
                "plugin_id": pid,
                "installed": False,
                "package_state": "absent",
                "runtime_state": "stopped",
                "enabled": False,
                "active_grant": False,
                "projection_flags": [],
                "generation": 0,
                "capabilities": [],
                "grants": [],
            }

        grants_summary = [
            {
                "grant_id": g.grant_id,
                "generation": g.generation,
                "raw_provider_id": g.raw_provider_id,
                "raw_server_id": g.raw_server_id,
                "raw_tool_name": g.raw_tool_name,
                "scopes": list(g.scopes),
                "expires_at": g.expires_at,
                "revoked": g.revoked or self.revocation_fence.is_grant_revoked(g.grant_id),
            }
            for g in self._active_grants.values()
            if g.plugin_id == pid
        ]

        transport_stats: dict[str, Any] | None = None
        if pid in self._mcp_owner_keys:
            try:
                transport_stats = self.mcp_manager.get_stats(self._mcp_owner_keys[pid]).to_dict()
            except PluginContractError:
                pass
        elif pid in self._cordis_bridges:
            transport_stats = self._cordis_bridges[pid].counters.snapshot()

        base = entry.to_dict(include_capabilities=True) if entry is not None else {
            "plugin_id": pid,
            "installation_id": rec["installation_id"],
            "version": rec.get("active_version") or rec.get("desired_version"),
            "active_version": rec.get("active_version"),
            "rollback_version": rec.get("rollback_version"),
            "generation": rec["generation"],
            "runtime_kind": "mcp",
            "source_kind": rec["source_kind"],
            "package_state": rec["package_state"],
            "runtime_state": "stopped",
            "enabled": rec["enabled"],
            "active_grant": False,
            "projection_flags": list(rec.get("projection_flags") or ()),
            "capabilities": [],
            "resources": [],
        }
        return {
            **base,
            "installed": True,
            "grants": grants_summary,
            "transport_stats": transport_stats,
        }

    def get_status(self, identity: Any, *, plugin_id: str | None = None) -> dict[str, Any]:
        """Canonical status readback (identical JSON structure for Web UI and CLI)."""
        self._resolve_identity(identity)
        if plugin_id is not None:
            return {
                "contract_version": CONTRACT_VERSION,
                "plugin": self._plugin_status_dict(plugin_id),
            }
        all_ids = sorted(
            set(self.store.list_installations().keys())
            | {e.plugin_id for e in self.inventory.list_plugins()}
        )
        return {
            "contract_version": CONTRACT_VERSION,
            "plugins": [self._plugin_status_dict(pid) for pid in all_ids],
        }

    # ------------------------------------------------------------------
    # Package Operations: plan / apply / rollback (W03 + W07)
    # ------------------------------------------------------------------

    def plan(
        self,
        identity: Any,
        *,
        operation: str,
        plugin_id: str | None = None,
        spec: str | None = None,
        source_kind: str | None = None,
        source_ref: Mapping[str, Any] | None = None,
        descriptor: PluginDescriptor | Mapping[str, Any] | None = None,
        target_version: str | None = None,
        expected_generation: int | None = None,
        idempotency_key: str | None = None,
        install_approved: bool = False,
        build_script_approved: bool = False,
        grant_approved: bool = False,
        options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Deterministic dry-run package plan (install / update / remove); zero code execution."""
        self._resolve_identity(identity)
        if operation not in ("install", "update", "remove"):
            raise PluginContractError("E_BAD_MANIFEST", f"Unsupported plan operation {operation!r}")

        req: dict[str, Any] = {
            "install_approved": bool(install_approved),
            "build_script_approved": bool(build_script_approved),
            "grant_approved": bool(grant_approved),
        }
        if plugin_id is not None:
            req["plugin_id"] = validate_plugin_id(plugin_id, "$.plugin_id")
        if spec is not None:
            req["spec"] = spec
        if source_kind is not None:
            req["source_kind"] = source_kind
        if source_ref is not None:
            req["source_ref"] = dict(source_ref)
        if descriptor is not None:
            desc_obj = descriptor if isinstance(descriptor, PluginDescriptor) else validate_plugin_descriptor(descriptor)
            req["descriptor"] = desc_obj.to_dict()
        if target_version is not None:
            req["target_version"] = target_version
        if expected_generation is not None:
            req["expected_generation"] = int(expected_generation)
        if idempotency_key is not None:
            req["idempotency_key"] = idempotency_key

        if operation == "install":
            return self.installer.plan_install(req, options=options)
        if operation == "update":
            return self.installer.plan_update(req, options=options)
        return self.installer.plan_remove(req, options=options)

    def apply(
        self,
        identity: Any,
        *,
        plan: InstallPlan | Mapping[str, Any],
        descriptor: PluginDescriptor | Mapping[str, Any] | None = None,
        runtime_config: Mapping[str, Any] | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Apply an explicitly approved InstallPlan with per-plugin serialization and generation fencing."""
        self.authority_adapter.assert_core_capabilities_untouched()
        host_ref, _ = self._resolve_identity(identity)
        plan_obj = plan if isinstance(plan, InstallPlan) else InstallPlan.from_dict(plan)
        pid = plan_obj.plugin_id

        with self._plugin_lock(pid):
            existing_rec = self.store.get_installation(pid)
            current_gen = int(existing_rec["generation"]) if existing_rec is not None else 0

            # Enforce W02 generation fencing & separate install_approved / build_script_approved
            validate_plan_for_apply(plan_obj, current_generation=current_gen)

            # Enforce W07 admin action separation
            self.authority_adapter.require_admin_action(
                host_ref,
                plan_obj.operation,
                plugin_id=pid,
                installation_id=existing_rec["installation_id"] if existing_rec else None,
                expected_generation=plan_obj.expected_generation,
                plan=plan_obj,
                install_approved=plan_obj.install_approved,
                build_script_approved=plan_obj.build_script_approved,
            )
            if plan_obj.requires_build_script:
                self.authority_adapter.require_admin_action(
                    host_ref,
                    "build_script",
                    plugin_id=pid,
                    installation_id=existing_rec["installation_id"] if existing_rec else None,
                    expected_generation=plan_obj.expected_generation,
                    plan=plan_obj,
                    build_script_approved=plan_obj.build_script_approved,
                )

            # On update or remove: stop owned runtime & retire tool visibility first
            if plan_obj.operation in ("update", "remove"):
                self._stop_plugin_runtime_locked(pid)
                self._dispose_app_sessions_for_plugin(pid)
                self.inventory.retire_plugin(pid, runtime_state="stopped", enabled=False)

            apply_opts = dict(options or {})
            desc_dict: dict[str, Any] | None = None
            if descriptor is not None:
                desc_obj = descriptor if isinstance(descriptor, PluginDescriptor) else validate_plugin_descriptor(descriptor)
                desc_dict = desc_obj.to_dict()
                apply_opts.setdefault("descriptor", desc_dict)

            # Validate runtime_config has zero raw secrets & unified credential_ref BEFORE applying
            normalized_runtime_config: dict[str, Any] | None = None
            if runtime_config is not None:
                assert_no_secrets_in_payload(dict(runtime_config), "$.runtime_config")
                normalized_runtime_config = normalize_credential_ref_config(
                    runtime_config,
                    path="$.runtime_config",
                )

            # Delegate staging, verification, active pointer switch, & state.json commit to W03
            apply_result = self.installer.apply_plan(plan_obj, options=apply_opts)

            if plan_obj.operation == "remove":
                if existing_rec is not None:
                    self.revocation_fence.fence_generation(
                        existing_rec["installation_id"],
                        current_gen,
                        reason="plugin_removed",
                    )
                self._revoke_local_grants_for_plugin(pid, reason="plugin_removed")
                self.inventory.remove_plugin(pid)
                self.store.delete_plugin_metadata(pid)
                self._persist_fence_state()
                return {
                    "result": apply_result,
                    "status": self._plugin_status_dict(pid),
                }

            # Install or Update committed -> lands strictly in installed_disabled / stopped!
            fresh_rec = self.store.get_installation(pid)
            if fresh_rec is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Installation record missing after apply for {pid!r}")

            if desc_dict is not None:
                self.store.save_descriptor(desc_dict)
            else:
                desc_dict = self.store.get_descriptor(pid)

            if normalized_runtime_config is not None:
                base_cfg = self.store.get_config(pid)
                if "credential_ref" in normalized_runtime_config:
                    base_cfg.pop("credential_ref_id", None)
                merged_cfg = normalize_credential_ref_config(
                    {**base_cfg, **normalized_runtime_config},
                    path="$.runtime_config",
                )
                self.store.save_config(pid, merged_cfg)
            cfg = self.store.get_config(pid)

            inst_id = fresh_rec["installation_id"]
            new_gen = int(fresh_rec["generation"])
            new_ver = str(fresh_rec["active_version"])

            # Sync HostAuthorityAdapter monotonically at new generation with enabled=False
            existing_auth_inst = self.authority_adapter.get_installation(inst_id)
            if existing_auth_inst is None:
                self.authority_adapter.register_installation(
                    installation_id=inst_id,
                    plugin_id=pid,
                    version=new_ver,
                    generation=new_gen,
                    enabled=False,
                )
            elif new_gen > existing_auth_inst.generation:
                self.authority_adapter.bump_installation_generation(
                    inst_id,
                    new_version=new_ver,
                    enabled=False,
                    reason=f"package_{plan_obj.operation}",
                )
                # Ensure exact generation parity if state.json advanced more than 1
                auth_now = self.authority_adapter.get_installation(inst_id)
                if auth_now is not None and auth_now.generation != new_gen:
                    self.store.update_installation(pid, lambda r: {**r, "generation": auth_now.generation})
                    fresh_rec = self.store.get_installation(pid) or fresh_rec
                    new_gen = int(fresh_rec["generation"])

            runtime_kind = str(
                (desc_dict or {}).get("runtime_kind")
                or cfg.get("runtime_kind")
                or self._infer_runtime_kind_from_disk(pid, new_ver)
            )
            compat_class = str((desc_dict or {}).get("compatibility_class") or self._default_compat_class(runtime_kind))
            raw_provider_id = str(
                cfg.get("raw_provider_id")
                or ("cordis-host" if runtime_kind == "dsh-native" else runtime_kind)
            )
            raw_server_id = str(cfg.get("raw_server_id") or pid)

            entry = CatalogPluginEntry(
                plugin_id=pid,
                installation_id=inst_id,
                version=new_ver,
                active_version=new_ver,
                rollback_version=fresh_rec.get("rollback_version"),
                generation=new_gen,
                runtime_kind=runtime_kind,
                source_kind=str(fresh_rec["source_kind"]),
                package_state=str(fresh_rec["package_state"]),
                runtime_state="stopped",
                enabled=False,
                active_grant=False,
                compatible="incompatible" not in (fresh_rec.get("projection_flags") or ()),
                compatibility_class=compat_class,
                projection_flags=tuple(fresh_rec.get("projection_flags") or ()),
                raw_provider_id=raw_provider_id,
                raw_server_id=raw_server_id,
                display_alias=cfg.get("display_alias"),
                descriptor=desc_dict,
            )
            self.inventory.upsert_plugin(entry)
            self._persist_fence_state()
            return {
                "result": apply_result,
                "status": self._plugin_status_dict(pid),
            }

    def rollback(
        self,
        identity: Any,
        *,
        plugin_id: str,
        expected_generation: int | None = None,
        target_version: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Explicit operator rollback to prior verified version (serialized, fences generation)."""
        host_ref, _ = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")

        with self._plugin_lock(pid):
            existing = self.store.get_installation(pid)
            if existing is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")
            self.authority_adapter.require_admin_action(
                host_ref,
                "update",
                plugin_id=pid,
                installation_id=existing["installation_id"],
                expected_generation=expected_generation,
                install_approved=True,
            )

            self._stop_plugin_runtime_locked(pid)
            self._dispose_app_sessions_for_plugin(pid)
            self.inventory.retire_plugin(pid, runtime_state="stopped", enabled=False)

            rb_result = self.installer.rollback(
                pid,
                expected_generation=expected_generation,
                target_version=target_version,
                idempotency_key=idempotency_key,
            )
            fresh = self.store.get_installation(pid)
            if fresh is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Installation missing after rollback for {pid!r}")

            inst_id = fresh["installation_id"]
            new_ver = str(fresh["active_version"])
            updated_auth = self.authority_adapter.bump_installation_generation(
                inst_id,
                new_version=new_ver,
                enabled=False,
                reason="plugin_rollback",
            )
            # Align state.json generation monotonically with authority adapter
            if updated_auth.generation > int(fresh["generation"]):
                self.store.update_installation(pid, lambda r: {**r, "generation": updated_auth.generation})
                fresh = self.store.get_installation(pid) or fresh

            entry = self.inventory.get_plugin(pid)
            if entry is not None:
                entry.version = new_ver
                entry.active_version = new_ver
                entry.rollback_version = fresh.get("rollback_version")
                entry.generation = int(fresh["generation"])
                entry.enabled = False
                entry.active_grant = False
                entry.runtime_state = "stopped"
                entry.projection_flags = tuple(fresh.get("projection_flags") or ())
                entry.capabilities = []
                self.inventory.upsert_plugin(entry)

            self._revoke_local_grants_for_plugin(pid, reason="plugin_rollback")
            self._persist_fence_state()
            return {
                "result": rb_result,
                "status": self._plugin_status_dict(pid),
            }

    def _infer_runtime_kind_from_disk(self, plugin_id: str, version: str) -> str:
        pkg_dir = self.store.layout.package_dir(plugin_id, version)
        pkg_json = pkg_dir / "package.json"
        if pkg_json.is_file():
            try:
                data = json.loads(pkg_json.read_text(encoding="utf-8"))
                if data.get("mimi_remote_mcp"):
                    return "mcp"
                if isinstance(data.get("engines"), Mapping) and data["engines"].get("dsh"):
                    return "dsh-native"
                if data.get("dsh") or (pkg_dir / "index.js").is_file():
                    return "dsh-native"
            except Exception:
                pass
        return "mcp"

    # ------------------------------------------------------------------
    # Configuration, Grants, Enable / Disable, Revoke
    # ------------------------------------------------------------------

    def configure(
        self,
        identity: Any,
        *,
        plugin_id: str,
        config: Mapping[str, Any],
        explicit_user_approval: bool = True,
    ) -> dict[str, Any]:
        """Save non-secret runtime configuration for an installed plugin."""
        host_ref, _ = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        if not isinstance(config, Mapping):
            raise PluginContractError("E_BAD_MANIFEST", "config must be a JSON object", path="$.config")

        with self._plugin_lock(pid):
            rec = self.store.get_installation(pid)
            if rec is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")

            self.authority_adapter.require_admin_action(
                host_ref,
                "configure",
                plugin_id=pid,
                installation_id=rec["installation_id"],
                explicit_user_approval=explicit_user_approval,
            )

            # Fail closed on any raw secret literal, secret key, or conflicting credential_ref!
            assert_no_secrets_in_payload(dict(config), "$.config")
            normalized_incoming = normalize_credential_ref_config(config, path="$.config")

            existing_cfg = self.store.get_config(pid)
            if "credential_ref" in normalized_incoming:
                existing_cfg.pop("credential_ref_id", None)
            merged = normalize_credential_ref_config(
                {**existing_cfg, **normalized_incoming},
                path="$.config",
            )
            saved = self.store.save_config(pid, merged)

            entry = self.inventory.get_plugin(pid)
            if entry is not None:
                if isinstance(saved.get("runtime_kind"), str):
                    entry.runtime_kind = saved["runtime_kind"]
                if isinstance(saved.get("raw_provider_id"), str):
                    entry.raw_provider_id = saved["raw_provider_id"]
                if isinstance(saved.get("raw_server_id"), str):
                    entry.raw_server_id = saved["raw_server_id"]
                if isinstance(saved.get("display_alias"), str):
                    entry.display_alias = saved["display_alias"]
                self.inventory.upsert_plugin(entry)

            # If a Cordis worker or MCP owner is running and transport/auth/isolation config changed,
            # stop it so next probe relaunches with the exact new configuration & credential_ref.
            if pid in self._cordis_bridges:
                self._stop_cordis_bridge_locked(pid)
            if pid in self._mcp_owner_keys and any(k in _MCP_RUNTIME_CONFIG_KEYS for k in config.keys()):
                owner_key = self._mcp_owner_keys.pop(pid, None)
                if owner_key is not None:
                    try:
                        self.mcp_manager.dispose_server(owner_key)
                    except Exception:
                        pass

            return {
                "plugin_id": pid,
                "config": saved,
                "status": self._plugin_status_dict(pid),
            }

    def grant(
        self,
        identity: Any,
        *,
        plugin_id: str,
        scopes: Sequence[str] = ("tool.invoke",),
        raw_provider_id: str | None = None,
        raw_server_id: str | None = None,
        raw_tool_name: str | None = None,
        tool_names: Sequence[str] | None = None,
        ttl_seconds: int = 3600,
        grant_approved: bool = False,
        credential: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Issue explicit scoped, generation-bound CapabilityGrant(s) via W07 HostAuthorityAdapter."""
        host_ref, hi_ref = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")

        with self._plugin_lock(pid):
            rec = self.store.get_installation(pid)
            entry = self.inventory.get_plugin(pid)
            if rec is None or entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")

            inst_id = rec["installation_id"]
            provider = raw_provider_id or entry.raw_provider_id
            server = raw_server_id or entry.raw_server_id

            target_tools: list[str] = []
            if raw_tool_name:
                target_tools.append(raw_tool_name)
            if tool_names:
                for t in tool_names:
                    if t not in target_tools:
                        target_tools.append(t)
            if not target_tools:
                # Derive declared tools from live capabilities, descriptor, or plugin default
                for cap in entry.capabilities:
                    if cap.raw_tool_name not in target_tools:
                        target_tools.append(cap.raw_tool_name)
                if not target_tools and isinstance(entry.descriptor, Mapping):
                    for decl in entry.descriptor.get("capabilities") or ():
                        if isinstance(decl, Mapping) and decl.get("raw_name"):
                            tname = str(decl["raw_name"])
                            if tname not in target_tools:
                                target_tools.append(tname)
                if not target_tools:
                    target_tools.append(f"{pid}.default")

            issued_grants: list[dict[str, Any]] = []
            grant_refs: dict[str, str] = {}
            first_grant: CapabilityGrant | None = None

            for tname in target_tools:
                grant_obj, grant_ref = self.authority_adapter.issue_grant(
                    host_ref,
                    installation_id=inst_id,
                    raw_provider_id=provider,
                    raw_server_id=server,
                    raw_tool_name=tname,
                    scopes=tuple(scopes),
                    ttl_seconds=int(ttl_seconds),
                    grant_approved=bool(grant_approved),
                )
                if first_grant is None:
                    first_grant = grant_obj
                self._active_grants[grant_obj.grant_id] = grant_obj
                self.store.save_grant_ref(
                    grant_obj.grant_id,
                    {
                        "grant_id": grant_obj.grant_id,
                        "plugin_id": pid,
                        "installation_id": inst_id,
                        "version": grant_obj.version,
                        "generation": grant_obj.generation,
                        "raw_provider_id": grant_obj.raw_provider_id,
                        "raw_server_id": grant_obj.raw_server_id,
                        "raw_tool_name": grant_obj.raw_tool_name,
                        "scopes": list(grant_obj.scopes),
                        "issued_at": grant_obj.issued_at,
                        "expires_at": grant_obj.expires_at,
                        "revoked": False,
                    },
                )
                issued_grants.append(grant_obj.to_dict())
                grant_refs[grant_obj.grant_id] = grant_ref

            credential_meta = None
            if credential is not None and first_grant is not None:
                if not isinstance(credential, Mapping):
                    raise PluginContractError("E_BAD_MANIFEST", "credential must be a JSON object", path="$.credential")
                cred_ref_candidates: list[str] = []
                for field_name in ("ref_id", "credential_ref", "credential_ref_id"):
                    if field_name in credential and credential.get(field_name) is not None:
                        cred_ref_candidates.append(
                            validate_credential_ref_value(
                                credential.get(field_name),
                                path=f"$.credential.{field_name}",
                            )
                        )
                if not cred_ref_candidates:
                    raise PluginContractError(
                        "E_BAD_MANIFEST",
                        "credential requires ref_id or credential_ref",
                        path="$.credential",
                    )
                if len(set(cred_ref_candidates)) > 1:
                    raise PluginContractError(
                        "E_BAD_MANIFEST",
                        "Conflicting ref_id / credential_ref / credential_ref_id in credential payload",
                        path="$.credential",
                    )
                resolved_cred_ref = cred_ref_candidates[0]
                cred_meta_obj = self.credential_broker.store_scoped_credential(
                    ref_id=resolved_cred_ref,
                    provider=str(credential.get("provider") or provider),
                    auth_mode=str(credential.get("auth_mode") or "bearer_ref"),
                    host_identity=hi_ref,
                    installation_id=inst_id,
                    plugin_id=pid,
                    grant_id=first_grant.grant_id,
                    generation=first_grant.generation,
                    allowed_endpoints=tuple(credential["allowed_endpoints"]),
                    access_token=str(credential["access_token"]),
                    scopes=tuple(credential.get("scopes") or scopes),
                    token_type=str(credential.get("token_type") or "Bearer"),
                    refresh_token=credential.get("refresh_token"),
                    ttl_seconds=int(credential.get("ttl_seconds") or ttl_seconds),
                )
                credential_meta = cred_meta_obj.to_dict()

            entry.active_grant = True
            self.inventory.upsert_plugin(entry)
            if pid in self._mcp_owner_keys:
                self.mcp_manager.set_server_policy(
                    self._mcp_owner_keys[pid],
                    active_grant=True,
                    generation=entry.generation,
                )

            return {
                "plugin_id": pid,
                "grants": issued_grants,
                "grant_refs": grant_refs,
                **({"credential": credential_meta} if credential_meta is not None else {}),
                "status": self._plugin_status_dict(pid),
            }

    def enable(
        self,
        identity: Any,
        *,
        plugin_id: str,
        grant_approved: bool = False,
        expected_generation: int | None = None,
    ) -> dict[str, Any]:
        """Enable an installed plugin (requires explicit grant_approved=True; advances generation)."""
        host_ref, hi_ref = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")

        with self._plugin_lock(pid):
            rec = self.store.get_installation(pid)
            entry = self.inventory.get_plugin(pid)
            if rec is None or entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")
            if "incompatible" in (rec.get("projection_flags") or ()):
                raise PluginContractError("E_UNSUPPORTED", f"Plugin {pid!r} is incompatible with this host")
            if expected_generation is not None and int(rec["generation"]) != int(expected_generation):
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"Expected generation {expected_generation} does not match current generation {rec['generation']}",
                )

            inst_id = rec["installation_id"]
            was_ever_revoked = "revoked" in (rec.get("projection_flags") or ())
            pre_enable_gen = int(rec["generation"])

            # Collect non-revoked pre-activation grants issued on initial disabled install or cold restart
            # (NEVER promote any revoked grant or grant from a previously revoked/disabled plugin!)
            auth_before = self.authority_adapter.get_installation(inst_id)
            was_auth_enabled = bool(auth_before is not None and auth_before.enabled)
            pre_activation_grants: list[CapabilityGrant] = []
            if (not rec.get("enabled") or not was_auth_enabled) and not was_ever_revoked:
                for g in list(self._active_grants.values()):
                    if (
                        g.plugin_id == pid
                        and g.installation_id == inst_id
                        and g.generation == pre_enable_gen
                        and not g.revoked
                        and not self.revocation_fence.is_grant_revoked(g.grant_id)
                        and g.host_identity == hi_ref
                    ):
                        pre_activation_grants.append(g)

            updated_inst = self.authority_adapter.enable_plugin(
                host_ref,
                installation_id=inst_id,
                grant_approved=bool(grant_approved),
            )
            new_gen = updated_inst.generation

            # Persist updated enabled=True + bumped generation in state.json
            def _mark_enabled(r: dict[str, Any]) -> dict[str, Any]:
                next_flags = [f for f in (r.get("projection_flags") or ()) if f != "revoked"]
                return {
                    **r,
                    "generation": new_gen,
                    "enabled": True,
                    "projection_flags": next_flags,
                }

            fresh_rec = self.store.update_installation(pid, _mark_enabled)

            # Promote approved initial pre-activation grants to the new generation
            # (old gen grants remain fenced at <= pre_enable_gen; revoked grants are NEVER promoted)
            promoted_grants: list[dict[str, Any]] = []
            for old_g in pre_activation_grants:
                new_g, _ = self.authority_adapter.issue_grant(
                    host_ref,
                    installation_id=inst_id,
                    raw_provider_id=old_g.raw_provider_id,
                    raw_server_id=old_g.raw_server_id,
                    raw_tool_name=old_g.raw_tool_name,
                    scopes=old_g.scopes,
                    ttl_seconds=3600,
                    grant_approved=True,
                )
                self._active_grants[new_g.grant_id] = new_g
                self._promoted_grant_ids[old_g.grant_id] = new_g.grant_id
                self.store.save_grant_ref(
                    new_g.grant_id,
                    {
                        "grant_id": new_g.grant_id,
                        "plugin_id": pid,
                        "installation_id": inst_id,
                        "version": new_g.version,
                        "generation": new_g.generation,
                        "raw_provider_id": new_g.raw_provider_id,
                        "raw_server_id": new_g.raw_server_id,
                        "raw_tool_name": new_g.raw_tool_name,
                        "scopes": list(new_g.scopes),
                        "issued_at": new_g.issued_at,
                        "expires_at": new_g.expires_at,
                        "revoked": False,
                    },
                )
                promoted_grants.append(new_g.to_dict())

            has_current_grant = any(
                g.plugin_id == pid
                and g.generation == new_gen
                and not g.revoked
                and not self.revocation_fence.is_grant_revoked(g.grant_id)
                for g in self._active_grants.values()
            )

            entry.generation = new_gen
            entry.enabled = True
            entry.active_grant = has_current_grant
            entry.projection_flags = tuple(fresh_rec.get("projection_flags") or ())
            # Enabling alone does NOT project runtime_state="ready"! Probe is required.
            if entry.runtime_state == "ready":
                entry.runtime_state = "stopped"
            self.inventory.upsert_plugin(entry)

            # Promote non-revoked cold-restarted chat app receipts across host restart re-authorization
            if not was_auth_enabled and not was_ever_revoked:
                with self._global_lock:
                    promoted_receipts = False
                    for tok, cap_rec in list(self._chat_app_receipts.items()):
                        if (
                            cap_rec.cold_restarted
                            and cap_rec.binding.plugin_id == pid
                            and cap_rec.binding.installation_id == inst_id
                            and cap_rec.binding.generation == pre_enable_gen
                        ):
                            self._chat_app_receipts[tok] = replace(
                                cap_rec,
                                binding=replace(cap_rec.binding, generation=new_gen),
                                cold_restarted=False,
                            )
                            promoted_receipts = True
                    if promoted_receipts:
                        self._save_chat_app_receipts_locked()

            if pid in self._mcp_owner_keys:
                self.mcp_manager.set_server_policy(
                    self._mcp_owner_keys[pid],
                    enabled=True,
                    active_grant=has_current_grant,
                    projection_flags=entry.projection_flags,
                    generation=new_gen,
                )

            self._persist_fence_state()
            return {
                "plugin_id": pid,
                "generation": new_gen,
                "enabled": True,
                "promoted_grants": promoted_grants,
                "status": self._plugin_status_dict(pid),
            }

    def disable(
        self,
        identity: Any,
        *,
        plugin_id: str,
        reason: str = "plugin_disabled",
        explicit_user_approval: bool = True,
    ) -> dict[str, Any]:
        """Disable plugin immediately: fence generation, revoke handles, retire tool visibility, stop runtime."""
        host_ref, _ = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")

        with self._plugin_lock(pid):
            rec = self.store.get_installation(pid)
            if rec is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")

            self.authority_adapter.require_admin_action(
                host_ref,
                "disable",
                plugin_id=pid,
                installation_id=rec["installation_id"],
                explicit_user_approval=explicit_user_approval,
            )

            report = self.authority_adapter.disable_plugin(pid, reason=reason)
            inst_after = self.authority_adapter.get_installation(rec["installation_id"])
            new_gen = inst_after.generation if inst_after is not None else int(rec["generation"]) + 1

            self._revoke_local_grants_for_plugin(pid, reason=reason)
            self._dispose_app_sessions_for_plugin(pid)
            self.store.mark_plugin_grants_revoked(pid, reason=reason)

            # Immediately retire exposed tool visibility in inventory
            retired_count = self.inventory.retire_plugin(
                pid,
                runtime_state="stopped",
                enabled=False,
                active_grant=False,
                projection_flags=("revoked",),
                generation=new_gen,
            )

            # Update MCP policy BEFORE stopping so zero new transport calls can sneak through
            if pid in self._mcp_owner_keys:
                self.mcp_manager.set_server_policy(
                    self._mcp_owner_keys[pid],
                    enabled=False,
                    active_grant=False,
                    projection_flags=("revoked",),
                    generation=new_gen,
                )

            self._stop_plugin_runtime_locked(pid)

            def _mark_disabled(r: dict[str, Any]) -> dict[str, Any]:
                flags = list(r.get("projection_flags") or ())
                if "revoked" not in flags:
                    flags.append("revoked")
                return {
                    **r,
                    "generation": new_gen,
                    "enabled": False,
                    "projection_flags": flags,
                }

            self.store.update_installation(pid, _mark_disabled)
            self._persist_fence_state()
            return {
                "plugin_id": pid,
                "disabled": True,
                "retired_capabilities": retired_count,
                "generation": new_gen,
                "report": report.to_dict(),
                "status": self._plugin_status_dict(pid),
            }

    def revoke(
        self,
        identity: Any,
        *,
        plugin_id: str | None = None,
        grant_id: str | None = None,
        reason: str = "grant_revoked",
        explicit_user_approval: bool = True,
    ) -> dict[str, Any]:
        """Revoke one grant or all grants for a plugin, fencing future calls before transport."""
        host_ref, _ = self._resolve_identity(identity)
        if plugin_id is None and grant_id is None:
            raise PluginContractError("E_BAD_MANIFEST", "Specify plugin_id or grant_id to revoke")

        target_pid = plugin_id
        if grant_id is not None and target_pid is None:
            resolved_gid = self._promoted_grant_ids.get(grant_id, grant_id)
            g_obj = self._active_grants.get(resolved_gid) or self._active_grants.get(grant_id)
            if g_obj is not None:
                target_pid = g_obj.plugin_id
        if target_pid is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Cannot locate plugin for grant {grant_id!r}")
        pid = validate_plugin_id(target_pid, "$.plugin_id")

        with self._plugin_lock(pid):
            rec = self.store.get_installation(pid)
            if rec is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")

            self.authority_adapter.require_admin_action(
                host_ref,
                "grant_revoke",
                plugin_id=pid,
                installation_id=rec["installation_id"],
                explicit_user_approval=explicit_user_approval,
            )

            reports: list[dict[str, Any]] = []
            revoked_ids: list[str] = []

            if grant_id is not None:
                # Revoke both original and any promoted ID
                ids_to_revoke = [grant_id]
                promoted = self._promoted_grant_ids.pop(grant_id, None)
                if promoted and promoted not in ids_to_revoke:
                    ids_to_revoke.append(promoted)
                for gid in ids_to_revoke:
                    rep = self.authority_adapter.revoke_grant(gid, reason=reason, bump_generation=True)
                    reports.append(rep.to_dict())
                    revoked_ids.append(gid)
                    self.store.mark_grant_ref_revoked(gid, reason=reason)
                    if gid in self._active_grants:
                        g_old = self._active_grants[gid]
                        self._active_grants[gid] = CapabilityGrant(
                            **{**g_old.to_dict(), "host_identity": g_old.host_identity, "revoked": True}
                        )
            else:
                # Revoke all active grants for this plugin
                plugin_gids = [gid for gid, g in self._active_grants.items() if g.plugin_id == pid]
                for idx, gid in enumerate(plugin_gids):
                    rep = self.authority_adapter.revoke_grant(
                        gid,
                        reason=reason,
                        bump_generation=(idx == len(plugin_gids) - 1),
                    )
                    reports.append(rep.to_dict())
                    revoked_ids.append(gid)
                    self.store.mark_grant_ref_revoked(gid, reason=reason)
                    g_old = self._active_grants[gid]
                    self._active_grants[gid] = CapabilityGrant(
                        **{**g_old.to_dict(), "host_identity": g_old.host_identity, "revoked": True}
                    )
                if not plugin_gids:
                    rep = self.revocation_fence.revoke(f"plugin:{pid}", plugin_id=pid, reason=reason)
                    reports.append(rep.to_dict())
                    self.authority_adapter.bump_installation_generation(
                        rec["installation_id"],
                        reason=reason,
                    )
                self._revoke_local_grants_for_plugin(pid, reason=reason)

            inst_after = self.authority_adapter.get_installation(rec["installation_id"])
            new_gen = inst_after.generation if inst_after is not None else int(rec["generation"]) + 1

            self._dispose_app_sessions_for_plugin(pid)
            retired_count = self.inventory.retire_plugin(
                pid,
                runtime_state="degraded",
                active_grant=False,
                projection_flags=("revoked",),
                generation=new_gen,
            )

            if pid in self._mcp_owner_keys:
                self.mcp_manager.set_server_policy(
                    self._mcp_owner_keys[pid],
                    active_grant=False,
                    projection_flags=("revoked",),
                    generation=new_gen,
                )

            def _mark_revoked(r: dict[str, Any]) -> dict[str, Any]:
                flags = list(r.get("projection_flags") or ())
                if "revoked" not in flags:
                    flags.append("revoked")
                return {**r, "generation": new_gen, "projection_flags": flags}

            self.store.update_installation(pid, _mark_revoked)
            self._persist_fence_state()
            return {
                "plugin_id": pid,
                "revoked_grant_ids": revoked_ids,
                "retired_capabilities": retired_count,
                "generation": new_gen,
                "reports": reports,
                "status": self._plugin_status_dict(pid),
            }

    def _revoke_local_grants_for_plugin(self, plugin_id: str, *, reason: str) -> None:
        for gid, g in list(self._active_grants.items()):
            if g.plugin_id == plugin_id and not g.revoked:
                self._active_grants[gid] = CapabilityGrant(
                    **{**g.to_dict(), "host_identity": g.host_identity, "revoked": True}
                )
        for old_gid, new_gid in list(self._promoted_grant_ids.items()):
            g = self._active_grants.get(new_gid)
            if g is not None and g.plugin_id == plugin_id:
                self._promoted_grant_ids.pop(old_gid, None)

    # ------------------------------------------------------------------
    # Live Health Probe & Honest Readiness Projection
    # ------------------------------------------------------------------

    def probe(
        self,
        identity: Any,
        *,
        plugin_id: str,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        """Run a real live probe against the owning runtime host and evaluate W02 ReadinessEvidence."""
        _, hi_ref = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")

        with self._plugin_lock(pid):
            rec = self.store.get_installation(pid)
            entry = self.inventory.get_plugin(pid)
            if rec is None or entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")

            cfg = self.store.get_config(pid)
            observed_at = utc_now_iso()
            healthy = False
            discovered_caps: list[CatalogCapabilityEntry] = []
            discovered_resources: list[dict[str, Any]] = []
            probe_error: dict[str, Any] | None = None

            auth_inst = self.authority_adapter.get_installation(entry.installation_id)
            auth_enabled = bool(auth_inst is not None and auth_inst.enabled)

            if not entry.enabled:
                probe_error = make_error_envelope("E_GRANT_DENIED", f"Plugin {pid!r} is disabled")
            elif "revoked" in entry.projection_flags or self.revocation_fence.is_plugin_disabled(pid):
                probe_error = make_error_envelope("E_GRANT_REVOKED", f"Plugin {pid!r} is revoked")
            elif not entry.compatible or "incompatible" in entry.projection_flags:
                probe_error = make_error_envelope("E_UNSUPPORTED", f"Plugin {pid!r} is incompatible")
            elif not auth_enabled:
                probe_error = make_error_envelope(
                    "E_GRANT_DENIED",
                    f"Plugin {pid!r} requires explicit host re-authorization before probe",
                )
            else:
                try:
                    if entry.runtime_kind == "mcp":
                        healthy, discovered_caps, discovered_resources, observed_at = self._probe_mcp_locked(
                            entry, cfg, hi_ref, timeout_s=timeout_s
                        )
                    elif entry.runtime_kind == "dsh-native":
                        healthy, discovered_caps, observed_at = self._probe_cordis_locked(
                            entry, cfg, timeout_s=timeout_s
                        )
                    elif entry.runtime_kind in ("hermes-native", "external-agent"):
                        healthy, discovered_caps, observed_at = self._probe_native_adapter_locked(entry)
                    else:
                        raise PluginContractError("E_UNSUPPORTED", f"Unsupported runtime_kind {entry.runtime_kind!r}")
                except PluginContractError as exc:
                    healthy = False
                    probe_error = exc.to_dict()
                except Exception as exc:
                    healthy = False
                    probe_error = make_error_envelope("E_HEALTH_FAILED", sanitize_error_message(str(exc)))

            # Recompute active_grant from authoritative non-revoked grants at current generation
            has_active_grant = any(
                g.plugin_id == pid
                and g.generation == entry.generation
                and not g.revoked
                and not self.revocation_fence.is_grant_revoked(g.grant_id)
                for g in self._active_grants.values()
            )
            entry.active_grant = has_active_grant

            callable_names = tuple(c.raw_tool_name for c in discovered_caps)
            evidence = ReadinessEvidence(
                package_state=entry.package_state,
                enabled=bool(entry.enabled and auth_enabled),
                compatible=entry.compatible,
                active_grant=entry.active_grant,
                healthy_probe=healthy,
                callable_capabilities=callable_names,
                probe_observed_at=observed_at if healthy else None,
                projection_flags=entry.projection_flags,
                metadata_only=False,
            )
            is_ready, refusal_code = evaluate_readiness(evidence)
            if is_ready:
                assert_runtime_state_consistent("ready", evidence)
                entry.runtime_state = "ready"
                entry.healthy_probe = True
                entry.probe_observed_at = observed_at
                entry.last_error = None
                self.inventory.upsert_plugin(entry)
                self.inventory.set_plugin_capabilities(pid, discovered_caps, resources=discovered_resources)
            else:
                entry.healthy_probe = False
                is_empty_catalog = bool(
                    healthy
                    and probe_error is None
                    and len(callable_names) == 0
                    and entry.enabled
                    and auth_enabled
                    and entry.compatible
                    and "incompatible" not in entry.projection_flags
                    and "revoked" not in entry.projection_flags
                    and not self.revocation_fence.is_plugin_disabled(pid)
                )
                entry.probe_observed_at = observed_at if healthy else None
                if refusal_code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED"):
                    entry.runtime_state = "auth_required"
                elif not entry.enabled or not auth_enabled:
                    entry.runtime_state = "stopped"
                elif probe_error and probe_error.get("code") in (
                    "E_OS_ISOLATION_UNAVAILABLE",
                    "E_TRANSPORT_FAILURE",
                    "E_DEADLINE",
                ):
                    entry.runtime_state = "failed"
                else:
                    entry.runtime_state = "degraded"
                if is_empty_catalog:
                    entry.last_error = None
                else:
                    entry.last_error = probe_error or (
                        make_error_envelope(refusal_code, "Plugin did not satisfy strict readiness gate")
                        if refusal_code
                        else None
                    )
                self.inventory.retire_plugin(
                    pid,
                    runtime_state=entry.runtime_state,
                    enabled=entry.enabled,
                    active_grant=entry.active_grant,
                    projection_flags=entry.projection_flags,
                    generation=entry.generation,
                    last_error=entry.last_error,
                )
                if entry.last_error is None:
                    inv_entry = self.inventory.get_plugin(pid)
                    if inv_entry is not None:
                        inv_entry.last_error = None

            return {
                "plugin_id": pid,
                "ready": is_ready,
                "healthy": healthy,
                "runtime_state": entry.runtime_state,
                "observed_at": observed_at,
                "callable_capabilities": list(callable_names),
                "error": entry.last_error,
                "status": self._plugin_status_dict(pid),
            }

    def _build_mcp_config_locked(
        self,
        entry: CatalogPluginEntry,
        cfg: Mapping[str, Any],
        hi_ref: HostIdentityRef,
    ) -> McpServerConfig:
        transport = str(cfg.get("transport") or ("streamable_http" if cfg.get("url") else "stdio"))
        scope_key = str(cfg.get("scope_key") or f"{hi_ref.principal}:{hi_ref.profile}")
        connection_key = str(cfg.get("connection_key") or f"{entry.plugin_id}:{entry.raw_server_id}")

        cred_resolver = None
        cred_ref_id = resolve_credential_ref_id(cfg, path="$.config")
        if cred_ref_id is not None:
            def _resolve_headers(ctx_dict: dict[str, Any]) -> dict[str, str]:
                inv_ctx = ctx_dict.get("invocation_context")
                cur_hi = inv_ctx.current_host_identity if inv_ctx and inv_ctx.current_host_identity else hi_ref
                # Resolve active grant at current generation for exact caller identity
                g_match = next(
                    (
                        g for g in self._active_grants.values()
                        if g.plugin_id == entry.plugin_id
                        and g.generation == entry.generation
                        and g.host_identity == cur_hi
                        and not g.revoked
                        and not self.revocation_fence.is_grant_revoked(g.grant_id)
                    ),
                    None,
                )
                if g_match is None:
                    raise PluginContractError("E_GRANT_DENIED", "No active grant for credential_ref resolution")
                # Validate credential lease via broker (never returns raw token to logs/UI)
                self.credential_broker.acquire_connection_handle(
                    cred_ref_id,
                    host_identity=cur_hi,
                    installation_id=entry.installation_id,
                    plugin_id=entry.plugin_id,
                    grant_id=g_match.grant_id,
                    generation=entry.generation,
                    endpoint=str(cfg.get("url") or ""),
                )
                with self.credential_broker._lock:
                    rec = self.credential_broker._records.get(cred_ref_id)
                    if rec is None or rec.revoked:
                        raise PluginContractError("E_GRANT_REVOKED", "Credential revoked")
                    return {"Authorization": f"{rec.token_type} {rec.access_token}"}

            cred_resolver = _resolve_headers

        return McpServerConfig(
            scope_key=scope_key,
            connection_key=connection_key,
            raw_provider_id=entry.raw_provider_id,
            raw_server_id=entry.raw_server_id,
            transport=transport,
            command=tuple(cfg.get("command") or ()),
            env=dict(cfg["env"]) if isinstance(cfg.get("env"), Mapping) else None,
            explicit_env_allowlist=tuple(cfg.get("explicit_env_allowlist") or ()),
            cwd=str(cfg["cwd"]) if cfg.get("cwd") else None,
            framing=str(cfg.get("framing") or "newline"),
            url=str(cfg["url"]) if cfg.get("url") else None,
            headers=dict(cfg["headers"]) if isinstance(cfg.get("headers"), Mapping) else None,
            credential_resolver=cred_resolver,
            display_alias=cfg.get("display_alias") or entry.display_alias,
            enabled=entry.enabled,
            active_grant=entry.active_grant,
            package_state=entry.package_state,
            projection_flags=entry.projection_flags,
            generation=entry.generation,
            max_frame_bytes=int(cfg.get("max_frame_bytes") or 4 * 1024 * 1024),
        )

    def _probe_mcp_locked(
        self,
        entry: CatalogPluginEntry,
        cfg: Mapping[str, Any],
        hi_ref: HostIdentityRef,
        *,
        timeout_s: float = 10.0,
    ) -> tuple[bool, list[CatalogCapabilityEntry], list[dict[str, Any]], str]:
        owner_key = self._mcp_owner_keys.get(entry.plugin_id)
        if owner_key is None:
            mcp_cfg = self._build_mcp_config_locked(entry, cfg, hi_ref)
            self.mcp_manager.register_server(mcp_cfg, auto_connect=False)
            owner_key = mcp_cfg.owner_key
            self._mcp_owner_keys[entry.plugin_id] = owner_key
        else:
            self.mcp_manager.set_server_policy(
                owner_key,
                enabled=entry.enabled,
                active_grant=entry.active_grant,
                projection_flags=entry.projection_flags,
                generation=entry.generation,
            )

        was_connected = self.mcp_manager.is_connected(owner_key)
        status = self.mcp_manager.ensure_connected(owner_key, timeout_s=timeout_s)
        if was_connected:
            self.mcp_manager.refresh_inventory(owner_key, timeout_s=timeout_s)
            status = self.mcp_manager.get_status(owner_key)
        tools = self.mcp_manager.list_tools(owner_key)
        resources = self.mcp_manager.list_resources(owner_key)
        caps = [
            CatalogCapabilityEntry(
                plugin_id=entry.plugin_id,
                installation_id=entry.installation_id,
                version=entry.version,
                generation=entry.generation,
                runtime_kind="mcp",
                raw_provider_id=t.raw_provider_id,
                raw_server_id=t.raw_server_id,
                raw_tool_name=t.raw_tool_name,
                kind="tool",
                input_schema=dict(t.input_schema),
                display_alias=t.display_alias,
                description=t.description,
                mutating=t.mutating,
                meta=dict(t.meta) if t.meta else None,
            )
            for t in tools
        ]
        res_dicts = [r.to_dict() for r in resources]
        observed_at = status.probe_observed_at or utc_now_iso()
        return (True, caps, res_dicts, observed_at)

    def _resolve_cordis_entry_path(self, entry: CatalogPluginEntry, cfg: Mapping[str, Any]) -> Path:
        if cfg.get("entry_path"):
            return Path(str(cfg["entry_path"])).resolve()
        pkg_dir = self.store.resolve_active_package_dir(entry.plugin_id)
        if pkg_dir is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Active package directory missing for {entry.plugin_id!r}")
        pkg_json = pkg_dir / "package.json"
        if pkg_json.is_file():
            try:
                manifest = json.loads(pkg_json.read_text(encoding="utf-8"))
                main_field = manifest.get("main")
                if isinstance(main_field, str) and main_field.strip():
                    cand = (pkg_dir / main_field).resolve()
                    if cand.is_file():
                        return cand
            except Exception:
                pass
        for fname in ("index.mjs", "index.js"):
            cand = (pkg_dir / fname).resolve()
            if cand.is_file():
                return cand
        raise PluginContractError("E_BAD_MANIFEST", f"Cannot locate Cordis plugin entrypoint in {pkg_dir}")

    def _get_or_start_cordis_bridge_locked(
        self,
        entry: CatalogPluginEntry,
        cfg: Mapping[str, Any],
    ) -> CordisWorkerBridge:
        bridge = self._cordis_bridges.get(entry.plugin_id)
        if bridge is not None and bridge.is_running:
            return bridge

        plugin_roots: list[Path] = [self.store.layout.packages_dir, self.store.layout.active_dir]
        for extra in cfg.get("plugin_roots") or ():
            p = Path(str(extra)).resolve()
            if p not in plugin_roots:
                plugin_roots.append(p)

        grants_cfg = dict(cfg.get("grants") or {})
        allowed_cwds = [str(Path(p).resolve()) for p in (cfg.get("allowed_cwds") or grants_cfg.get("allowedCwds") or ())]
        if allowed_cwds:
            grants_cfg["allowedCwds"] = allowed_cwds
        if "subprocess" in cfg and "subprocess" not in grants_cfg:
            grants_cfg["subprocess"] = bool(cfg["subprocess"])

        allowed_reads = [str(Path(p).resolve()) for p in (cfg.get("allowed_read_paths") or ())]
        allowed_writes = [str(Path(p).resolve()) for p in (cfg.get("allowed_write_paths") or ())]
        domain_dir = self.store.layout.domain_dir_for(entry.plugin_id)
        domain_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if str(domain_dir) not in allowed_writes:
            allowed_writes.append(str(domain_dir))

        def _on_crash(info: dict[str, Any]) -> None:
            self.inventory.retire_plugin(
                entry.plugin_id,
                runtime_state="failed",
                last_error=info.get("error"),
            )

        if self._cordis_bridge_factory is not None:
            bridge = self._cordis_bridge_factory(
                plugin_id=entry.plugin_id,
                plugin_roots=plugin_roots,
                allowed_read_paths=allowed_reads,
                allowed_write_paths=allowed_writes,
                grants=grants_cfg,
                on_crash=_on_crash,
            )
        else:
            bridge = CordisWorkerBridge(
                plugin_id=entry.plugin_id,
                plugin_roots=plugin_roots,
                allowed_read_paths=allowed_reads,
                allowed_write_paths=allowed_writes,
                grants=grants_cfg,
                node_bin=self._node_bin,
                sandbox_exec_path=self._sandbox_exec_path,
                platform_override=self._platform_override,
                machine_override=self._machine_override,
                sandbox_runner=self._sandbox_runner,
                on_crash=_on_crash,
            )

        bridge.start()
        self._cordis_bridges[entry.plugin_id] = bridge
        return bridge

    def _probe_cordis_locked(
        self,
        entry: CatalogPluginEntry,
        cfg: Mapping[str, Any],
        *,
        timeout_s: float = 10.0,
    ) -> tuple[bool, list[CatalogCapabilityEntry], str]:
        bridge = self._get_or_start_cordis_bridge_locked(entry, cfg)
        entry_path = self._resolve_cordis_entry_path(entry, cfg)
        deadline_ms = int(timeout_s * 1000)

        # Check if plugin is already loaded at current generation; if not, load/reload it
        health = bridge.probe_plugin(plugin_id=entry.plugin_id, deadline_ms=deadline_ms)
        needs_load = (
            not health.get("healthy")
            or health.get("generation") != entry.generation
            or health.get("version") != entry.version
        )
        if needs_load:
            plugin_cfg = dict(cfg.get("plugin_config") or {})
            bridge.load_plugin(
                plugin_id=entry.plugin_id,
                version=entry.version,
                installation_id=entry.installation_id,
                generation=entry.generation,
                entry_path=entry_path,
                config=plugin_cfg,
                reload=bool(health.get("version") is not None),
                deadline_ms=max(deadline_ms, 15_000),
            )
            health = bridge.probe_plugin(plugin_id=entry.plugin_id, deadline_ms=deadline_ms)

        cap_list = bridge.list_capabilities(deadline_ms=deadline_ms)
        owned_names = set(health.get("callable_capabilities") or ())
        caps: list[CatalogCapabilityEntry] = []
        for raw_cap in cap_list.get("capabilities") or ():
            if not isinstance(raw_cap, Mapping):
                continue
            rname = str(raw_cap.get("raw_name") or raw_cap.get("name") or "")
            if not rname or (owned_names and rname not in owned_names):
                continue
            schema = raw_cap.get("input_schema") or raw_cap.get("inputSchema") or {"type": "object"}
            caps.append(
                CatalogCapabilityEntry(
                    plugin_id=entry.plugin_id,
                    installation_id=entry.installation_id,
                    version=entry.version,
                    generation=entry.generation,
                    runtime_kind="dsh-native",
                    raw_provider_id=entry.raw_provider_id,
                    raw_server_id=entry.raw_server_id,
                    raw_tool_name=rname,
                    kind=str(raw_cap.get("kind") or "tool"),
                    input_schema=dict(schema) if isinstance(schema, Mapping) else {"type": "object"},
                    display_alias=raw_cap.get("display_alias"),
                    description=str(raw_cap.get("description") or ""),
                    mutating=bool(raw_cap.get("mutating", False)),
                )
            )
        observed_at = str(health.get("probe_observed_at") or utc_now_iso())
        return (bool(health.get("healthy")) and len(caps) > 0, caps, observed_at)

    def _probe_native_adapter_locked(
        self,
        entry: CatalogPluginEntry,
    ) -> tuple[bool, list[CatalogCapabilityEntry], str]:
        reg = self._native_adapters.get(entry.plugin_id)
        if reg is None:
            raise PluginContractError("E_NOT_INSTALLED", f"No registered {entry.runtime_kind} adapter for {entry.plugin_id!r}")
        _, adapter = reg
        probe_res = adapter.probe() if hasattr(adapter, "probe") else {"healthy": True}
        healthy = bool(probe_res.get("healthy", True)) if isinstance(probe_res, Mapping) else bool(probe_res)
        raw_caps = adapter.list_capabilities() if hasattr(adapter, "list_capabilities") else []
        caps: list[CatalogCapabilityEntry] = []
        for item in raw_caps:
            if not isinstance(item, Mapping):
                continue
            rname = str(item.get("raw_name") or item.get("name") or "")
            if not rname:
                continue
            caps.append(
                CatalogCapabilityEntry(
                    plugin_id=entry.plugin_id,
                    installation_id=entry.installation_id,
                    version=entry.version,
                    generation=entry.generation,
                    runtime_kind=entry.runtime_kind,
                    raw_provider_id=entry.raw_provider_id,
                    raw_server_id=entry.raw_server_id,
                    raw_tool_name=rname,
                    kind=str(item.get("kind") or "tool"),
                    input_schema=dict(item.get("input_schema") or {"type": "object"}),
                    display_alias=item.get("display_alias"),
                    description=str(item.get("description") or ""),
                    mutating=bool(item.get("mutating", False)),
                )
            )
        observed_at = (
            str(probe_res.get("observed_at"))
            if isinstance(probe_res, Mapping) and probe_res.get("observed_at")
            else utc_now_iso()
        )
        return (healthy and len(caps) > 0, caps, observed_at)

    # ------------------------------------------------------------------
    # Pluggable Hermes-Native / External-Agent / Direct MCP Registration
    # ------------------------------------------------------------------

    def register_native_adapter(
        self,
        identity: Any,
        *,
        runtime_kind: str,
        plugin_id: str,
        version: str,
        adapter: Any,
        raw_provider_id: str | None = None,
        raw_server_id: str | None = None,
        display_alias: str | None = None,
        source_kind: str = "first_party",
        digest: str | None = None,
    ) -> dict[str, Any]:
        """Register a pluggable `hermes-native` or `external-agent` adapter (never mutates Core NAMED_TOOLS)."""
        self.authority_adapter.assert_core_capabilities_untouched()
        self._resolve_identity(identity)
        if runtime_kind not in ("hermes-native", "external-agent"):
            raise PluginContractError("E_UNSUPPORTED", f"register_native_adapter supports hermes-native/external-agent, got {runtime_kind!r}")
        pid = validate_plugin_id(plugin_id, "$.plugin_id")

        with self._plugin_lock(pid):
            self._native_adapters[pid] = (runtime_kind, adapter)
            existing = self.store.get_installation(pid)
            inst_id = existing["installation_id"] if existing else f"inst-{pid}-{secrets.token_hex(4)}"
            gen = int(existing["generation"]) if existing else 1
            src_digest = digest or ("sha256:" + "0" * 64)
            if existing is None:
                self.store.upsert_installation({
                    "installation_id": inst_id,
                    "plugin_id": pid,
                    "generation": gen,
                    "package_state": "installed_disabled",
                    "desired_version": version,
                    "active_version": version,
                    "rollback_version": None,
                    "enabled": False,
                    "source_kind": source_kind,
                    "source_ref": {"kind": source_kind, "digest": src_digest},
                    "projection_flags": [],
                    "installed_at": utc_now_iso(),
                })
                self.authority_adapter.register_installation(
                    installation_id=inst_id,
                    plugin_id=pid,
                    version=version,
                    generation=gen,
                    enabled=False,
                )
            provider = raw_provider_id or runtime_kind
            server = raw_server_id or pid
            self.store.save_config(pid, {
                "runtime_kind": runtime_kind,
                "raw_provider_id": provider,
                "raw_server_id": server,
                **({"display_alias": display_alias} if display_alias else {}),
            })
            entry = CatalogPluginEntry(
                plugin_id=pid,
                installation_id=inst_id,
                version=version,
                generation=gen,
                runtime_kind=runtime_kind,
                source_kind=source_kind,
                package_state="installed_disabled",
                runtime_state="stopped",
                enabled=bool(existing["enabled"]) if existing else False,
                active_grant=False,
                compatibility_class=self._default_compat_class(runtime_kind),
                raw_provider_id=provider,
                raw_server_id=server,
                display_alias=display_alias,
            )
            self.inventory.upsert_plugin(entry)
            return self._plugin_status_dict(pid)

    # ------------------------------------------------------------------
    # Capability Invocation & Cancellation (Pre-Transport Gated!)
    # ------------------------------------------------------------------

    def _resolve_target_for_invoke(
        self,
        *,
        plugin_id: str | None,
        raw_provider_id: str | None,
        raw_server_id: str | None,
        raw_tool_name: str,
    ) -> tuple[CatalogPluginEntry, CatalogCapabilityEntry | None]:
        # 1. Exact raw-key lookup in active inventory first (scoped when plugin_id is known)
        if raw_provider_id and raw_server_id:
            if plugin_id is not None:
                pid = validate_plugin_id(plugin_id, "$.plugin_id")
                cap = self.inventory.get_capability(raw_provider_id, raw_server_id, raw_tool_name, plugin_id=pid)
                if cap is not None:
                    entry = self.inventory.get_plugin(cap.plugin_id)
                    if entry is not None:
                        return entry, cap
            else:
                matches = self.inventory.find_capabilities_by_raw_key(raw_provider_id, raw_server_id, raw_tool_name)
                if len(matches) > 1:
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        f"Ambiguous raw capability identity ({raw_provider_id!r}, {raw_server_id!r}, {raw_tool_name!r}) across multiple plugins; specify plugin_id",
                    )
                if len(matches) == 1:
                    cap = matches[0]
                    entry = self.inventory.get_plugin(cap.plugin_id)
                    if entry is not None:
                        return entry, cap

        # 2. Plugin-scoped lookup (also catches disabled/revoked plugins cleanly BEFORE transport!)
        if plugin_id is not None:
            pid = validate_plugin_id(plugin_id, "$.plugin_id")
            entry = self.inventory.get_plugin(pid)
            if entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")
            cap = self.inventory.find_plugin_capability(pid, raw_tool_name)
            return entry, cap

        if raw_provider_id and raw_server_id:
            matched_plugins = [
                entry for entry in self.inventory.list_plugins()
                if entry.raw_provider_id == raw_provider_id and entry.raw_server_id == raw_server_id
            ]
            if len(matched_plugins) > 1:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Ambiguous raw server identity ({raw_provider_id!r}, {raw_server_id!r}) across multiple plugins; specify plugin_id",
                )
            if len(matched_plugins) == 1:
                entry = matched_plugins[0]
                return entry, self.inventory.find_plugin_capability(entry.plugin_id, raw_tool_name)

        raise PluginContractError(
            "E_NOT_INSTALLED",
            f"No plugin matched raw identity ({raw_provider_id!r}, {raw_server_id!r}, {raw_tool_name!r})",
        )

    def _select_grant_for_invoke(
        self,
        *,
        entry: CatalogPluginEntry,
        hi_ref: HostIdentityRef,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
        grant_id: str | None,
        grant_ref: str | None,
    ) -> tuple[str | None, str | None]:
        if grant_id is not None:
            # Resolve initial pre-activation promoted grant ONLY if NOT revoked
            resolved = self._promoted_grant_ids.get(grant_id, grant_id)
            return resolved, grant_ref
        if grant_ref is not None:
            return None, grant_ref

        # Auto-select matching active non-revoked grant for exact raw identity & current host/generation
        for g in self._active_grants.values():
            if (
                g.plugin_id == entry.plugin_id
                and g.installation_id == entry.installation_id
                and g.generation == entry.generation
                and g.raw_provider_id == raw_provider_id
                and g.raw_server_id == raw_server_id
                and g.raw_tool_name == raw_tool_name
                and g.host_identity == hi_ref
                and not g.revoked
                and not self.revocation_fence.is_grant_revoked(g.grant_id)
            ):
                return g.grant_id, None

        # Fall back to any revoked/stale grant for this plugin so authorize_capability_call emits exact E_GRANT_REVOKED/E_STALE_GENERATION
        for g in reversed(list(self._active_grants.values())):
            if g.plugin_id == entry.plugin_id and g.raw_tool_name == raw_tool_name:
                return g.grant_id, None

        return None, None

    def invoke(
        self,
        identity: Any,
        *,
        raw_tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        plugin_id: str | None = None,
        raw_provider_id: str | None = None,
        raw_server_id: str | None = None,
        grant_id: str | None = None,
        grant_ref: str | None = None,
        expected_generation: int | None = None,
        session_id: str = "session-default",
        run_id: str = "run-default",
        activity_id: str | None = None,
        deadline_ms: int = 30_000,
        request_id: str | None = None,
        required_scope: str = "tool.invoke",
        raise_on_error: bool = True,
        chat_message_id: str | None = None,
        chat_app_sink: Callable[[str], None] | None = None,
        chat_app_only: bool = False,
        chat_app_receipt: str | None = None,
    ) -> dict[str, Any]:
        """Invoke a plugin capability with strict pre-transport gating, schema validation, and event projection."""
        self.authority_adapter.assert_core_capabilities_untouched()
        host_ref, hi_ref = self._resolve_identity(identity)

        if chat_message_id is not None and any(
            not isinstance(value, str) or not value.strip() or len(value) > 256
            for value in (session_id, run_id, chat_message_id)
        ):
            raise PluginContractError("E_BAD_MANIFEST", "A bound chat session, run, and message are required")

        raw_args = dict(arguments) if arguments is not None else {}
        # 1. Fail closed on model-supplied authority claims BEFORE anything else
        assert_no_model_authority_claims(raw_args, "$.arguments")
        clean_args = strip_plugin_model_bindings(raw_args)

        entry, cap = self._resolve_target_for_invoke(
            plugin_id=plugin_id,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            raw_tool_name=raw_tool_name,
        )

        # 1b. Explicit caller-pinned generation fence BEFORE transport (0 transport calls on mismatch)
        if expected_generation is not None:
            if type(expected_generation) is not int or expected_generation != entry.generation:
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"Expected generation {expected_generation!r} does not match current generation {entry.generation}",
                )

        # 2. Pre-transport disabled / revoked check (transport counter delta == 0!)
        if self.revocation_fence.is_plugin_disabled(entry.plugin_id) or "revoked" in entry.projection_flags:
            raise PluginContractError("E_GRANT_REVOKED", f"Plugin {entry.plugin_id!r} is disabled or revoked")
        if not entry.enabled:
            raise PluginContractError("E_GRANT_DENIED", f"Plugin {entry.plugin_id!r} is disabled")
        if grant_id is not None and (
            self.revocation_fence.is_grant_revoked(grant_id)
            or grant_id in self.authority_adapter._retired_grant_ids
        ):
            raise PluginContractError("E_GRANT_REVOKED", f"Grant {grant_id!r} has been revoked")

        eff_provider = raw_provider_id or (cap.raw_provider_id if cap else entry.raw_provider_id)
        eff_server = raw_server_id or (cap.raw_server_id if cap else entry.raw_server_id)

        # 3. Validate arguments against declared capability schema BEFORE transport
        if cap is not None:
            validate_arguments_against_schema(clean_args, cap.input_schema, path="$.arguments")
        else:
            # Capability was retired or never discovered
            raise PluginContractError(
                "E_NOT_INSTALLED",
                f"Capability {raw_tool_name!r} is not currently callable on plugin {entry.plugin_id!r}",
            )

        # 4. Build exact raw PluginCapabilityBinding and authorize via W07 HostAuthorityAdapter BEFORE transport
        binding = PluginCapabilityBinding(
            host_identity=hi_ref,
            installation_id=entry.installation_id,
            plugin_id=entry.plugin_id,
            version=entry.version,
            generation=entry.generation,
            raw_provider_id=eff_provider,
            raw_server_id=eff_server,
            raw_tool_name=raw_tool_name,
            display_alias=cap.display_alias,
        )
        sel_grant_id, sel_grant_ref = self._select_grant_for_invoke(
            entry=entry,
            hi_ref=hi_ref,
            raw_provider_id=eff_provider,
            raw_server_id=eff_server,
            raw_tool_name=raw_tool_name,
            grant_id=grant_id,
            grant_ref=grant_ref,
        )
        authorized = self.authority_adapter.authorize_capability_call(
            host_ref,
            binding,
            grant_id=sel_grant_id,
            grant_ref=sel_grant_ref,
            model_args=clean_args,
            required_scope=required_scope,
        )

        if chat_app_receipt is not None:
            if not isinstance(chat_app_receipt, str) or not chat_app_receipt.strip():
                raise PluginContractError("E_GRANT_DENIED", "Invalid chat_app_receipt")
            with self._global_lock:
                bound_rec = self._chat_app_receipts.get(chat_app_receipt)
            if (
                bound_rec is None
                or bound_rec.expires_at_wall <= time.time()
                or bound_rec.binding.host_identity != hi_ref
                or bound_rec.binding.plugin_id != entry.plugin_id
                or bound_rec.binding.generation != entry.generation
                or (bound_rec.session_id, bound_rec.run_id) != (session_id, run_id)
                or (chat_message_id is not None and bound_rec.message_id != chat_message_id)
            ):
                raise PluginContractError("E_GRANT_DENIED", "Chat app receipt is invalid or out of scope")

        if chat_app_only:
            owner_key = self._mcp_owner_keys.get(entry.plugin_id)
            has_app_scopes = _CHAT_APP_TOOL_SCOPES.issubset(authorized.grant.scopes)
            if (
                chat_app_sink is None
                or entry.runtime_kind != "mcp"
                or not has_app_scopes
                or owner_key is None
                or self._chat_app_declared_uri(owner_key, binding, allow_non_readonly=True) is None
            ):
                raise PluginContractError("E_GRANT_DENIED", "No approved chat app capability")

        req_id = request_id or f"req-{uuid.uuid4().hex[:16]}"
        act_id = activity_id or f"act-{uuid.uuid4().hex[:16]}"

        # 4b. Durable request_id unknown/effect-receipt gate on ALL mutating invocations (prevents blind 2x writes)
        reserved_mutating_req = False
        receipt_key: str | None = None
        if cap.mutating:
            receipt_key = self._receipt_scope_key(hi_ref, req_id)
            req_fingerprint = hashlib.sha256(
                json.dumps(
                    [
                        hi_ref.principal,
                        hi_ref.profile,
                        hi_ref.account,
                        hi_ref.task_scope,
                        hi_ref.generation,
                        authorized.grant.generation,
                        entry.plugin_id,
                        eff_provider,
                        eff_server,
                        raw_tool_name,
                        clean_args,
                    ],
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            gate_err: PluginContractError | None = None
            cached_success_output: Any = None
            is_cached_success = False
            with self._global_lock:
                if self._receipt_store_corrupted:
                    gate_err = PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        self._receipt_store_error
                        or "Mutating request receipt journal is corrupted; refusing blind mutating retry",
                        details={
                            "request_id": req_id,
                            "corrupted": True,
                            "status": "unknown",
                            "requires_readback": True,
                        },
                    )
                else:
                    existing_req = self._mutating_request_receipts.get(receipt_key)
                    if existing_req is None:
                        legacy_req = self._mutating_request_receipts.get(req_id)
                        if legacy_req is not None and (
                            legacy_req.get("principal"),
                            legacy_req.get("profile"),
                            legacy_req.get("account"),
                            legacy_req.get("task_scope"),
                        ) == (hi_ref.principal, hi_ref.profile, hi_ref.account, hi_ref.task_scope):
                            existing_req = legacy_req
                            receipt_key = req_id
                    if existing_req is not None:
                        ex_status = existing_req.get("status")
                        if ex_status in ("in_flight", "unknown"):
                            gate_err = PluginContractError(
                                "E_UNKNOWN_SIDE_EFFECT",
                                f"Mutating request {req_id!r} has an unresolved UNKNOWN side effect; readback reconciliation is required before retry",
                                details={
                                    "request_id": req_id,
                                    "reconciliation_id": existing_req.get("reconciliation_id"),
                                    "status": "unknown",
                                    "requires_readback": True,
                                },
                            )
                        elif ex_status == "succeeded":
                            if existing_req.get("fingerprint") != req_fingerprint:
                                gate_err = PluginContractError(
                                    "E_BAD_MANIFEST",
                                    f"Mutating request_id {req_id!r} was already completed with different arguments or authority scope",
                                    details={"request_id": req_id},
                                )
                            else:
                                is_cached_success = True
                                cached_success_output = existing_req.get("cached_output")
                    else:
                        self._mutating_request_receipts[receipt_key] = {
                            "request_id": req_id,
                            "status": "in_flight",
                            "fingerprint": req_fingerprint,
                            "principal": hi_ref.principal,
                            "profile": hi_ref.profile,
                            "account": hi_ref.account,
                            "task_scope": hi_ref.task_scope,
                            "host_generation": hi_ref.generation,
                            "grant_generation": authorized.grant.generation,
                            "grant_id": authorized.grant.grant_id,
                            "plugin_id": entry.plugin_id,
                            "raw_provider_id": eff_provider,
                            "raw_server_id": eff_server,
                            "raw_tool_name": raw_tool_name,
                            "recorded_at": utc_now_iso(),
                        }
                        self._save_request_receipts_locked()
                        reserved_mutating_req = True

            if gate_err is not None:
                if raise_on_error:
                    raise gate_err
                inv_result = project_invocation_result(
                    plugin_id=entry.plugin_id,
                    version=entry.version,
                    installation_id=entry.installation_id,
                    generation=entry.generation,
                    raw_provider_id=eff_provider,
                    raw_server_id=eff_server,
                    raw_tool_name=raw_tool_name,
                    raw_output=None,
                    transport_ok=False,
                    error=gate_err,
                    sanitizer=self.credential_broker.sanitize_payload,
                )
                return {
                    "request_id": req_id,
                    "activity_id": act_id,
                    "result": inv_result.to_dict(),
                    "capability_result": inv_result.to_capability_result().to_dict(),
                    "events": [],
                }
            if is_cached_success:
                inv_result = project_invocation_result(
                    plugin_id=entry.plugin_id,
                    version=entry.version,
                    installation_id=entry.installation_id,
                    generation=entry.generation,
                    raw_provider_id=eff_provider,
                    raw_server_id=eff_server,
                    raw_tool_name=raw_tool_name,
                    raw_output=cached_success_output,
                    transport_ok=True,
                    error=None,
                    sanitizer=self.credential_broker.sanitize_payload,
                )
                cached_cap_result = inv_result.to_capability_result().to_dict()
                if chat_app_receipt is not None or (chat_message_id is not None and chat_app_sink is None):
                    self._record_chat_app_interaction(
                        receipt=chat_app_receipt,
                        hi_ref=hi_ref,
                        plugin_id=entry.plugin_id,
                        generation=entry.generation,
                        session_id=session_id,
                        run_id=run_id,
                        message_id=chat_message_id,
                        request_id=req_id,
                        raw_provider_id=eff_provider,
                        raw_server_id=eff_server,
                        raw_tool_name=raw_tool_name,
                        mutating=bool(cap.mutating),
                        deduplicated=True,
                        tool_input=clean_args,
                        tool_result=cached_cap_result.get("data"),
                    )
                return {
                    "request_id": req_id,
                    "activity_id": act_id,
                    "deduplicated": True,
                    "result": inv_result.to_dict(),
                    "capability_result": cached_cap_result,
                    "events": [],
                }

        cancel_token = CancelToken()

        def _cancel_runtime(reason: str = "cancelled") -> None:
            cancel_token.cancel(reason)
            if entry.runtime_kind == "dsh-native":
                bridge = self._cordis_bridges.get(entry.plugin_id)
                if bridge is not None and bridge.is_running:
                    try:
                        bridge.cancel(req_id)
                    except Exception:
                        pass

        # 5. Track in-flight call in RevocationFence
        in_flight = self.revocation_fence.begin_call(
            installation_id=entry.installation_id,
            plugin_id=entry.plugin_id,
            grant_id=authorized.grant.grant_id,
            generation=entry.generation,
            raw_provider_id=eff_provider,
            raw_server_id=eff_server,
            raw_tool_name=raw_tool_name,
            mutating=cap.mutating,
            cancel_callback=lambda: _cancel_runtime("revoked_in_flight"),
        )
        ctrl = _ActiveCallControl(
            request_id=req_id,
            call_id=in_flight.call_id,
            plugin_id=entry.plugin_id,
            runtime_kind=entry.runtime_kind,
            cancel_fn=_cancel_runtime,
            cancel_token=cancel_token,
            session_id=session_id,
            run_id=run_id,
            activity_id=act_id,
            version=entry.version,
            tool_name=raw_tool_name,
            generation=entry.generation,
            principal=hi_ref.principal,
            profile=hi_ref.profile,
            account=hi_ref.account,
            task_scope=hi_ref.task_scope,
        )
        with self._global_lock:
            self._active_calls[req_id] = ctrl

        emitted_events: list[dict[str, Any]] = []
        ev_start = self.events.emit(
            event_type="tool.status",
            session_id=session_id,
            run_id=run_id,
            activity_id=act_id,
            plugin_id=entry.plugin_id,
            version=entry.version,
            tool_name=raw_tool_name,
            generation=entry.generation,
            status="running",
            payload={"request_id": req_id, "runtime_kind": entry.runtime_kind},
        )
        self._record_event_owner(ev_start, hi_ref)
        emitted_events.append(ev_start)

        # 6. Dispatch to owning runtime host
        raw_output: Any = None
        caught_err: PluginContractError | None = None
        transport_ok = False
        dispatched = False
        reconciliation_id: str | None = None
        try:
            self.revocation_fence.mark_dispatched(in_flight.call_id)
            dispatched = True
            timeout_s = max(0.1, float(deadline_ms) / 1000.0)

            if entry.runtime_kind == "mcp":
                owner_key = self._mcp_owner_keys.get(entry.plugin_id)
                if owner_key is None:
                    raise PluginContractError("E_NOT_INSTALLED", f"MCP owner not mounted for {entry.plugin_id!r}; run probe first")
                inv_ctx = McpInvocationContext(
                    binding=binding,
                    grant=authorized.grant,
                    current_host_identity=hi_ref,
                    current_installation_generation=entry.generation,
                    required_scope=required_scope,
                    session_id=session_id,
                    run_id=run_id,
                    mutating=cap.mutating,
                )
                raw_output = self.mcp_manager.call_tool(
                    owner_key=owner_key,
                    raw_provider_id=eff_provider,
                    raw_server_id=eff_server,
                    raw_tool_name=raw_tool_name,
                    arguments=authorized.clean_args,
                    timeout_s=timeout_s,
                    cancel_token=cancel_token,
                    invocation_context=inv_ctx,
                    mutating=cap.mutating,
                )
                transport_ok = True
            elif entry.runtime_kind == "dsh-native":
                bridge = self._cordis_bridges.get(entry.plugin_id)
                if bridge is None or not bridge.is_running:
                    raise PluginContractError("E_TRANSPORT_FAILURE", f"Isolated Cordis host is not running for {entry.plugin_id!r}")
                raw_output = bridge.invoke_capability(
                    installation_id=entry.installation_id,
                    generation=entry.generation,
                    raw_provider_id=eff_provider,
                    raw_server_id=eff_server,
                    raw_tool_name=raw_tool_name,
                    arguments=authorized.clean_args,
                    deadline_ms=int(deadline_ms),
                    request_id=req_id,
                )
                transport_ok = True
            elif entry.runtime_kind in ("hermes-native", "external-agent"):
                reg = self._native_adapters.get(entry.plugin_id)
                if reg is None:
                    raise PluginContractError("E_NOT_INSTALLED", f"Native adapter not registered for {entry.plugin_id!r}")
                _, adapter = reg
                raw_output = adapter.invoke(
                    raw_tool_name,
                    authorized.clean_args,
                    cancel_token=cancel_token,
                    timeout_s=timeout_s,
                )
                transport_ok = True
            else:
                raise PluginContractError("E_UNSUPPORTED", f"Unsupported runtime_kind {entry.runtime_kind!r}")

            # 7. Finalize call at delivery boundary (catches in-flight revocation -> E_UNKNOWN_SIDE_EFFECT)
            self.revocation_fence.complete_call(in_flight.call_id)

        except PluginContractError as exc:
            is_unknown = (
                exc.code == "E_UNKNOWN_SIDE_EFFECT"
                or (dispatched and in_flight.fenced and exc.code == "E_CANCELLED")
                or (dispatched and cap.mutating and exc.code in ("E_DEADLINE", "E_CANCELLED"))
            )
            if is_unknown:
                rec = self.revocation_fence.finalize_unknown(
                    in_flight.call_id,
                    reason=in_flight.fence_reason or exc.code,
                )
                reconciliation_id = rec.record_id if rec is not None else None
                if exc.code != "E_UNKNOWN_SIDE_EFFECT":
                    caught_err = PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        f"Invocation {raw_tool_name!r} outcome is UNKNOWN after dispatch ({exc.code}); requires reconciliation",
                        details={
                            "call_id": in_flight.call_id,
                            "reconciliation_id": reconciliation_id,
                            "status": "unknown",
                            "rollback_claimed": False,
                            "cause": exc.code,
                        },
                    )
                else:
                    merged_details = dict(exc.details or {})
                    merged_details.setdefault("call_id", in_flight.call_id)
                    if reconciliation_id is not None:
                        merged_details["reconciliation_id"] = reconciliation_id
                    merged_details.setdefault("status", "unknown")
                    merged_details.setdefault("rollback_claimed", False)
                    caught_err = PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        exc.message,
                        path=exc.path,
                        details=merged_details,
                    )
            else:
                caught_err = exc
                self.revocation_fence.abort_call(in_flight.call_id)
        except Exception as exc:
            if dispatched and cap.mutating:
                rec = self.revocation_fence.finalize_unknown(
                    in_flight.call_id,
                    reason=type(exc).__name__,
                )
                reconciliation_id = rec.record_id if rec is not None else None
                caught_err = PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"Mutating invocation {raw_tool_name!r} failed after dispatch; outcome is UNKNOWN: {sanitize_error_message(str(exc))}",
                    details={
                        "call_id": in_flight.call_id,
                        "reconciliation_id": reconciliation_id,
                        "status": "unknown",
                        "rollback_claimed": False,
                    },
                )
            else:
                caught_err = PluginContractError("E_TRANSPORT_FAILURE", sanitize_error_message(str(exc)))
                self.revocation_fence.abort_call(in_flight.call_id)
        finally:
            with self._global_lock:
                self._active_calls.pop(req_id, None)
                if reserved_mutating_req and receipt_key is not None:
                    rec_entry = self._mutating_request_receipts.get(receipt_key)
                    if rec_entry is not None:
                        if caught_err is None:
                            rec_entry["status"] = "succeeded"
                            rec_entry["reconciliation_id"] = None
                            rec_entry["cached_output"] = self.credential_broker.sanitize_payload(raw_output)
                            rec_entry["completed_at"] = utc_now_iso()
                        elif caught_err.code == "E_UNKNOWN_SIDE_EFFECT" or (dispatched and caught_err.code != "E_NOT_INSTALLED"):
                            rec_entry["status"] = "unknown"
                            rec_entry["reconciliation_id"] = reconciliation_id
                            rec_entry["error_code"] = caught_err.code
                            rec_entry["completed_at"] = utc_now_iso()
                        else:
                            self._mutating_request_receipts.pop(receipt_key, None)
                        self._save_request_receipts_locked()

        inv_result = project_invocation_result(
            plugin_id=entry.plugin_id,
            version=entry.version,
            installation_id=entry.installation_id,
            generation=entry.generation,
            raw_provider_id=eff_provider,
            raw_server_id=eff_server,
            raw_tool_name=raw_tool_name,
            raw_output=raw_output,
            transport_ok=transport_ok,
            error=caught_err,
            sanitizer=self.credential_broker.sanitize_payload,
        )
        cap_result = inv_result.to_capability_result().to_dict()

        term_status = (
            error_code_to_activity_status(caught_err.code)
            if caught_err is not None
            else inv_result.status
        )
        ev_term = self.events.emit(
            event_type="auth.required" if term_status == "needs_authorization" else "tool.status",
            session_id=session_id,
            run_id=run_id,
            activity_id=act_id,
            plugin_id=entry.plugin_id,
            version=entry.version,
            tool_name=raw_tool_name,
            generation=entry.generation,
            status=term_status,
            payload={
                "request_id": req_id,
                "transport_ok": inv_result.transport_ok,
                **({"error": inv_result.error} if inv_result.error else {}),
            },
        )
        self._record_event_owner(ev_term, hi_ref)
        emitted_events.append(ev_term)

        if caught_err is not None and raise_on_error:
            raise caught_err

        output = {
            "request_id": req_id,
            "activity_id": act_id,
            "result": inv_result.to_dict(),
            "capability_result": cap_result,
            "events": emitted_events,
        }
        if caught_err is None and cap_result.get("status") == "ok" and entry.runtime_kind == "mcp":
            has_all_app_scopes = _CHAT_APP_TOOL_SCOPES.issubset(authorized.grant.scopes)
            if chat_app_receipt is not None:
                self._record_chat_app_interaction(
                    receipt=chat_app_receipt,
                    hi_ref=hi_ref,
                    plugin_id=entry.plugin_id,
                    generation=entry.generation,
                    session_id=session_id,
                    run_id=run_id,
                    message_id=chat_message_id,
                    request_id=req_id,
                    raw_provider_id=eff_provider,
                    raw_server_id=eff_server,
                    raw_tool_name=raw_tool_name,
                    mutating=bool(cap.mutating),
                    deduplicated=False,
                    tool_input=clean_args,
                    tool_result=cap_result.get("data"),
                )
            elif (chat_message_id is not None or chat_app_sink is not None) and required_scope == "tool.invoke":
                issued_receipt: str | None = None
                if has_all_app_scopes or (not cap.mutating and "resource.read" in authorized.grant.scopes):
                    issued_receipt = self._issue_chat_app_receipt(
                        binding,
                        authorized.grant.grant_id,
                        session_id,
                        run_id,
                        chat_message_id,
                        request_id=req_id,
                        mutating=bool(cap.mutating),
                        allow_non_readonly=has_all_app_scopes,
                        tool_input=clean_args,
                        tool_result=cap_result.get("data"),
                    )
                if issued_receipt is not None:
                    if chat_app_sink is None:
                        output["chat_app_receipt"] = issued_receipt
                    else:
                        chat_app_sink(issued_receipt)
                elif chat_message_id is not None and chat_app_sink is None:
                    self._record_chat_app_interaction(
                        receipt=None,
                        hi_ref=hi_ref,
                        plugin_id=entry.plugin_id,
                        generation=entry.generation,
                        session_id=session_id,
                        run_id=run_id,
                        message_id=chat_message_id,
                        request_id=req_id,
                        raw_provider_id=eff_provider,
                        raw_server_id=eff_server,
                        raw_tool_name=raw_tool_name,
                        mutating=bool(cap.mutating),
                        deduplicated=False,
                        tool_input=clean_args,
                        tool_result=cap_result.get("data"),
                    )
        return output

    def cancel(
        self,
        identity: Any,
        *,
        request_id: str,
        reason: str = "cancelled_by_caller",
    ) -> dict[str, Any]:
        """Cancel an in-flight plugin invocation by request_id."""
        _, hi_ref = self._resolve_identity(identity)
        with self._global_lock:
            ctrl = self._active_calls.get(request_id)
        if ctrl is None:
            return {"cancelled": False, "request_id": request_id, "reason": "not_found_or_completed"}
        if (ctrl.principal, ctrl.profile, ctrl.account) != (hi_ref.principal, hi_ref.profile, hi_ref.account):
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Caller is not authorized to cancel request_id {request_id!r}",
                details={"request_id": request_id},
            )
        ctrl.cancel_fn(reason)
        return {"cancelled": True, "request_id": request_id, "reason": reason}

    # ------------------------------------------------------------------
    # Events Readback (`mimi-ui/1`)
    # ------------------------------------------------------------------

    def read_events(
        self,
        identity: Any,
        *,
        cursor: int = 0,
        session_id: str | None = None,
        run_id: str | None = None,
        plugin_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        _, hi_ref = self._resolve_identity(identity)
        caller_scope = (hi_ref.principal, hi_ref.profile, hi_ref.account)
        safe_cursor = max(0, int(cursor))
        safe_limit = max(1, min(int(limit), self.events._max_events))
        raw = self.events.read(
            cursor=safe_cursor,
            session_id=session_id,
            run_id=run_id,
            plugin_id=plugin_id,
            limit=self.events._max_events,
        )
        with self._global_lock:
            scoped_events = [
                ev for ev in raw.get("events", ())
                if self._event_owners.get(int(ev.get("seq", 0))) == caller_scope
            ]
        has_more = len(scoped_events) > safe_limit
        page = scoped_events[:safe_limit]
        latest_seq = int(raw.get("latest_seq", safe_cursor))
        next_cursor = (
            int(page[-1]["seq"])
            if page
            else max(safe_cursor, latest_seq if not (session_id or run_id or plugin_id) else safe_cursor)
        )
        return {
            "contract": raw["contract"],
            "cursor": next_cursor,
            "latest_seq": latest_seq,
            "dropped_before": int(raw.get("dropped_before", 0)),
            "has_more": has_more,
            "events": page,
        }

    # ------------------------------------------------------------------
    # MCP Apps Broker (`v17p-mcp-app/1`)
    # ------------------------------------------------------------------

    def _chat_app_declared_uri(
        self,
        owner_key: OwnerKey,
        binding: PluginCapabilityBinding,
        *,
        allow_non_readonly: bool = False,
    ) -> str | None:
        """Find a UI resource declared by this exact tool in this owner's cached discovery."""
        raw_key = (binding.raw_provider_id, binding.raw_server_id, binding.raw_tool_name)
        tools = [tool for tool in self.mcp_manager.list_tools(owner_key) if tool.raw_key() == raw_key]
        if len(tools) != 1:
            return None
        if not allow_non_readonly:
            if tools[0].mutating or (tools[0].annotations or {}).get("readOnlyHint") is not True:
                return None
        meta = tools[0].meta or {}
        ui = meta.get("ui")
        current = ui.get("resourceUri") if isinstance(ui, Mapping) else None
        legacy = meta.get("ui/resourceUri")
        if current is not None and legacy is not None and current != legacy:
            return None
        uri = current if current is not None else legacy
        if (not isinstance(uri, str) or len(uri) > 512 or has_path_traversal(uri)
                or not UI_RESOURCE_URI_RE.fullmatch(uri)):
            return None
        resources = [
            item for item in self.mcp_manager.list_resources(owner_key)
            if item.uri == uri and item.is_mcp_app
            and (item.raw_provider_id, item.raw_server_id) == raw_key[:2]
        ]
        return uri if len(resources) == 1 else None

    def _issue_chat_app_receipt(
        self,
        binding: PluginCapabilityBinding,
        grant_id: str,
        session_id: str,
        run_id: str,
        message_id: str | None,
        *,
        request_id: str = "",
        mutating: bool = False,
        allow_non_readonly: bool = False,
        tool_input: Mapping[str, Any] | None = None,
        tool_result: Any = None,
    ) -> str | None:
        """Associate metadata with a completed invocation; never contact transport here."""
        with self._plugin_lock(binding.plugin_id):
            owner_key = self._mcp_owner_keys.get(binding.plugin_id)
            if owner_key is None or self.revocation_fence.is_plugin_disabled(binding.plugin_id):
                return None
            try:
                uri = self._chat_app_declared_uri(
                    owner_key,
                    binding,
                    allow_non_readonly=allow_non_readonly,
                )
            except PluginContractError:
                return None
            if uri is None:
                return None
            token = secrets.token_urlsafe(24)
            expires_wall = time.time() + _CHAT_APP_RECEIPT_TTL_SECONDS
            clean_input = self.credential_broker.sanitize_payload(dict(tool_input or {}))
            if not isinstance(clean_input, dict):
                clean_input = {}
            clean_result = self.credential_broker.sanitize_payload(tool_result)
            rec = _ChatAppReceipt(
                binding=binding,
                grant_id=grant_id,
                owner_key=owner_key,
                session_id=session_id,
                run_id=run_id,
                message_id=message_id,
                resource_uri=uri,
                expires_at=expires_wall,
                request_id=request_id,
                mutating=bool(mutating),
                allow_non_readonly=bool(allow_non_readonly),
                tool_input=clean_input,
                tool_result=clean_result,
                interaction_receipts=(),
                expires_at_wall=expires_wall,
            )
            with self._global_lock:
                while len(self._chat_app_receipts) >= _CHAT_APP_RECEIPT_LIMIT:
                    del self._chat_app_receipts[next(iter(self._chat_app_receipts))]
                self._chat_app_receipts[token] = rec
                self._save_chat_app_receipts_locked()
            return token

    def _record_chat_app_interaction(
        self,
        *,
        receipt: str | None,
        hi_ref: HostIdentityRef,
        plugin_id: str,
        generation: int,
        session_id: str,
        run_id: str,
        message_id: str | None,
        request_id: str,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
        mutating: bool,
        deduplicated: bool,
        tool_input: Mapping[str, Any] | None,
        tool_result: Any,
    ) -> bool:
        clean_input = self.credential_broker.sanitize_payload(dict(tool_input or {}))
        if not isinstance(clean_input, dict):
            clean_input = {}
        clean_result = self.credential_broker.sanitize_payload(tool_result)
        ir_entry = self.credential_broker.sanitize_payload({
            "request_id": request_id,
            "plugin_id": plugin_id,
            "raw_provider_id": raw_provider_id,
            "raw_server_id": raw_server_id,
            "raw_tool_name": raw_tool_name,
            "generation": generation,
            "status": "ok",
            "mutating": bool(mutating),
            "deduplicated": bool(deduplicated),
            "tool_input": clean_input,
            "tool_result": clean_result,
            "recorded_at": utc_now_iso(),
        })
        now_wall = time.time()
        with self._global_lock:
            target_token: str | None = None
            target_rec: _ChatAppReceipt | None = None
            if receipt is not None:
                cand = self._chat_app_receipts.get(receipt)
                if (
                    cand is not None
                    and cand.expires_at_wall > now_wall
                    and cand.binding.host_identity == hi_ref
                    and cand.binding.plugin_id == plugin_id
                    and cand.binding.generation == generation
                    and (cand.session_id, cand.run_id) == (session_id, run_id)
                    and (message_id is None or cand.message_id == message_id)
                ):
                    target_token = receipt
                    target_rec = cand
            elif message_id is not None:
                for tok, cand in reversed(list(self._chat_app_receipts.items())):
                    if (
                        cand.expires_at_wall > now_wall
                        and cand.binding.host_identity == hi_ref
                        and cand.binding.plugin_id == plugin_id
                        and cand.binding.generation == generation
                        and (cand.session_id, cand.run_id, cand.message_id) == (session_id, run_id, message_id)
                    ):
                        target_token = tok
                        target_rec = cand
                        break
            if target_token is None or target_rec is None:
                return False
            existing = list(target_rec.interaction_receipts)
            if any(isinstance(item, Mapping) and item.get("request_id") == request_id for item in existing):
                return True
            existing.append(dict(ir_entry))
            if len(existing) > _CHAT_APP_INTERACTION_LIMIT:
                existing = existing[-_CHAT_APP_INTERACTION_LIMIT:]
            self._chat_app_receipts[target_token] = replace(
                target_rec,
                interaction_receipts=tuple(existing),
            )
            self._save_chat_app_receipts_locked()
            return True

    def _resolve_chat_app_grant_id(
        self,
        record: _ChatAppReceipt,
        entry: CatalogPluginEntry,
        hi_ref: HostIdentityRef,
        *,
        required_scopes: frozenset[str],
    ) -> str:
        if (
            self.revocation_fence.is_grant_revoked(record.grant_id)
            or record.grant_id in self.authority_adapter._retired_grant_ids
        ):
            return record.grant_id
        for g_ref in self.store.list_grant_refs(entry.plugin_id):
            if g_ref.get("grant_id") == record.grant_id and g_ref.get("revoked") is True:
                return record.grant_id
        if record.grant_id in self._active_grants:
            return record.grant_id
        for g in self._active_grants.values():
            if (
                g.plugin_id == entry.plugin_id
                and g.installation_id == entry.installation_id
                and g.generation == entry.generation
                and g.raw_provider_id == record.binding.raw_provider_id
                and g.raw_server_id == record.binding.raw_server_id
                and g.raw_tool_name == record.binding.raw_tool_name
                and g.host_identity == hi_ref
                and not g.revoked
                and not self.revocation_fence.is_grant_revoked(g.grant_id)
                and required_scopes.issubset(g.scopes)
            ):
                return g.grant_id
        return record.grant_id

    def bind_chat_app_receipt(
        self, identity: Any, *, receipt: str, session_id: str, run_id: str, message_id: str,
    ) -> bool:
        """Bind a pending host-only receipt after the native saved row is identified."""
        if not isinstance(message_id, str) or not message_id.strip() or len(message_id) > 256:
            return False
        _, hi_ref = self._resolve_identity(identity)
        with self._global_lock:
            record = self._chat_app_receipts.get(receipt)
            if (record is None or record.expires_at_wall <= time.time()
                    or hi_ref != record.binding.host_identity
                    or (session_id, run_id) != (record.session_id, record.run_id)):
                return False
            if record.message_id is None:
                self._chat_app_receipts[receipt] = replace(record, message_id=message_id)
                self._save_chat_app_receipts_locked()
                return True
            return record.message_id == message_id

    def chat_app_preview_receipt(self, identity, *, session_id, run_id, message_id):
        """Find a currently renderable receipt bound to an already verified native message."""
        host_ref, hi_ref = self._resolve_identity(identity)
        with self._global_lock:
            candidates = list(reversed(self._chat_app_receipts.items()))
        now_wall = time.time()
        for token, record in candidates:
            if (record.expires_at_wall <= now_wall or record.binding.host_identity != hi_ref
                    or (record.session_id, record.run_id, record.message_id) != (session_id, run_id, message_id)):
                continue
            entry = self.inventory.get_plugin(record.binding.plugin_id)
            if entry is None or entry.runtime_state != "ready" or entry.generation != record.binding.generation:
                continue
            auth_grant_id = self._resolve_chat_app_grant_id(
                record,
                entry,
                hi_ref,
                required_scopes=_CHAT_APP_TOOL_SCOPES,
            )
            try:
                approved = self.authority_adapter.authorize_capability_call(
                    host_ref, record.binding, grant_id=auth_grant_id, required_scope="ui.render",
                )
                if _CHAT_APP_TOOL_SCOPES.issubset(approved.grant.scopes):
                    return token
            except PluginContractError:
                continue
        return None

    def chat_app_descriptor(self, identity, *, session_id, run_id, message_id) -> dict[str, Any] | None:
        """Return non-secret interactive ext-apps/2.0 descriptor for a bound verified message (0 transport)."""
        host_ref, hi_ref = self._resolve_identity(identity)
        with self._global_lock:
            candidates = list(reversed(self._chat_app_receipts.items()))
        now_wall = time.time()
        for _token, record in candidates:
            if (record.expires_at_wall <= now_wall or record.binding.host_identity != hi_ref
                    or (record.session_id, record.run_id, record.message_id) != (session_id, run_id, message_id)):
                continue
            entry = self.inventory.get_plugin(record.binding.plugin_id)
            if entry is None or entry.runtime_state != "ready" or entry.generation != record.binding.generation:
                continue
            auth_grant_id = self._resolve_chat_app_grant_id(
                record,
                entry,
                hi_ref,
                required_scopes=_CHAT_APP_TOOL_SCOPES,
            )
            try:
                approved = self.authority_adapter.authorize_capability_call(
                    host_ref, record.binding, grant_id=auth_grant_id, required_scope="ui.render",
                )
                if not _CHAT_APP_TOOL_SCOPES.issubset(approved.grant.scopes):
                    continue
            except PluginContractError:
                continue
            spec = resolve_ext_app_spec(record.binding.plugin_id)
            desc_proto = (entry.descriptor or {}).get("protocol") if isinstance(entry.descriptor, Mapping) else None
            owner_key = self._mcp_owner_keys.get(record.binding.plugin_id)
            tool_proto = None
            if owner_key is not None:
                raw_key = (record.binding.raw_provider_id, record.binding.raw_server_id, record.binding.raw_tool_name)
                for tool in self.mcp_manager.list_tools(owner_key):
                    if tool.raw_key() == raw_key and isinstance(tool.meta, Mapping):
                        ui_meta = tool.meta.get("ui")
                        if isinstance(ui_meta, Mapping):
                            tool_proto = ui_meta.get("protocol")
                        break
            if spec is None and desc_proto != "ext-apps/2.0" and tool_proto != "ext-apps/2.0":
                return None
            out: dict[str, Any] = {
                "protocol": "ext-apps/2.0",
                "plugin_id": record.binding.plugin_id,
                "server_id": record.binding.raw_server_id,
                "tool_name": record.binding.raw_tool_name,
                "resource_uri": record.resource_uri,
                "generation": entry.generation,
                "version": record.binding.version,
                "title": (
                    spec.name_zh
                    if spec is not None
                    else (
                        (entry.descriptor or {}).get("title")
                        or (entry.descriptor or {}).get("name")
                        or record.binding.raw_tool_name
                    )
                ),
                "session_id": session_id,
                "run_id": run_id,
                "message_id": str(message_id),
            }
            if spec is not None:
                out["ext_app_meta"] = spec.to_dict()
            elif isinstance(entry.descriptor, Mapping) and isinstance(entry.descriptor.get("ext_app_meta"), Mapping):
                out["ext_app_meta"] = dict(entry.descriptor["ext_app_meta"])
            return out
        return None

    def read_chat_app(
        self, identity: Any, *, receipt: str, session_id: str, run_id: str, message_id: str,
    ) -> dict[str, Any]:
        """Read, never reinvoke, an explicitly requested chat app from a matched host receipt."""
        host_ref, hi_ref = self._resolve_identity(identity)
        with self._global_lock:
            record = self._chat_app_receipts.get(receipt) if isinstance(receipt, str) else None
        now_wall = time.time()
        if (record is None or record.message_id is None or record.expires_at_wall <= now_wall
                or hi_ref != record.binding.host_identity
                or (session_id, run_id, message_id) != (record.session_id, record.run_id, record.message_id)):
            raise PluginContractError("E_GRANT_DENIED", "No active chat app receipt for this message")
        binding = record.binding
        with self._plugin_lock(binding.plugin_id):
            with self._global_lock:
                current = self._chat_app_receipts.get(receipt)
            if current is not record or record.expires_at_wall <= time.time():
                raise PluginContractError("E_GRANT_DENIED", "Chat app receipt is no longer active")
            entry = self.inventory.get_plugin(binding.plugin_id)
            if (
                entry is None
                or entry.generation != binding.generation
                or entry.runtime_state != "ready"
                or self._mcp_owner_keys.get(binding.plugin_id) != record.owner_key
            ):
                raise PluginContractError("E_STALE_GENERATION", "Chat app resource is no longer available")
            required_scopes = _CHAT_APP_TOOL_SCOPES if record.mutating else frozenset(("resource.read",))
            auth_grant_id = self._resolve_chat_app_grant_id(
                record,
                entry,
                hi_ref,
                required_scopes=required_scopes,
            )
            authorization = self.authority_adapter.authorize_capability_call(
                host_ref, binding, grant_id=auth_grant_id, required_scope="resource.read",
            )
            has_all_app_scopes = _CHAT_APP_TOOL_SCOPES.issubset(authorization.grant.scopes)
            if record.mutating and not has_all_app_scopes:
                raise PluginContractError("E_GRANT_DENIED", "Mutating chat app requires ui.render, tool.invoke, and resource.read")
            allow_non_ro = bool(record.mutating or record.allow_non_readonly or has_all_app_scopes)
            if self._chat_app_declared_uri(record.owner_key, binding, allow_non_readonly=allow_non_ro) != record.resource_uri:
                raise PluginContractError("E_STALE_GENERATION", "Chat app resource is no longer available")
            contents = self.mcp_manager.read_resource(
                record.owner_key, record.resource_uri, timeout_s=10.0,
                invocation_context=McpInvocationContext(
                    binding=binding, grant=authorization.grant, current_host_identity=hi_ref,
                    current_installation_generation=entry.generation, required_scope="resource.read",
                    session_id=session_id, run_id=run_id, mutating=False,
                ),
            )
            # Do not release bytes after an in-flight grant expiry or host generation change.
            self.authority_adapter.authorize_capability_call(
                host_ref, binding, grant_id=auth_grant_id, required_scope="resource.read",
            )
            matches = [item for item in contents if item.uri == record.resource_uri
                       and item.is_mcp_app and item.text and not item.blob]
            if len(matches) != 1:
                raise PluginContractError("E_UNSUPPORTED", "Chat app resource did not return one matching HTML document")
            clean_input = self.credential_broker.sanitize_payload(dict(record.tool_input or {}))
            clean_result = self.credential_broker.sanitize_payload(record.tool_result)
            clean_interactions = [
                self.credential_broker.sanitize_payload(dict(ir))
                for ir in record.interaction_receipts
            ]
            return {
                "message_id": message_id,
                "plugin_id": binding.plugin_id,
                "generation": entry.generation,
                "resource": matches[0].to_dict(),
                "tool_input": clean_input if isinstance(clean_input, dict) else {},
                "tool_result": clean_result,
                "interaction_receipts": clean_interactions,
            }

    def _dispose_app_sessions_for_plugin(self, plugin_id: str) -> None:
        with self._global_lock:
            self._purge_persisted_chat_app_receipts_locked(plugin_id=plugin_id)
            for sess in self._app_sessions.values():
                if sess.plugin_id == plugin_id:
                    sess.disposed = True

    def broker_mcp_app_message(
        self,
        identity: Any,
        message: McpAppBridgeMessage | Mapping[str, Any],
        *,
        grant_id: str | None = None,
        grant_ref: str | None = None,
    ) -> dict[str, Any]:
        """Broker confined MCP Apps JSON-RPC messages (`ui/initialize`, `ui/action`, `ui/dispose`)."""
        _, hi_ref = self._resolve_identity(identity)

        # Preliminary contract validation (rejects allow-same-origin, direct tools/call, secrets, host paths)
        msg = validate_mcp_app_bridge_message(message)
        scope_key = (msg.server_id, msg.tool_name, msg.session_id, msg.run_id)

        with self._global_lock:
            existing_sess = self._app_sessions.get(scope_key)

        if msg.method == "ui/initialize":
            if existing_sess is not None and existing_sess.disposed:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    "MCP Apps bridge session has already been disposed",
                )
            # Locate owning plugin by raw server_id + tool_name
            target_entry = None
            target_cap = None
            for entry in self.inventory.list_plugins():
                if entry.raw_server_id == msg.server_id:
                    cap = self.inventory.find_plugin_capability(entry.plugin_id, msg.tool_name)
                    if cap is not None:
                        target_entry = entry
                        target_cap = cap
                        break
            if target_entry is None or target_cap is None:
                raise PluginContractError(
                    "E_NOT_INSTALLED",
                    f"No active plugin capability for MCP App ({msg.server_id!r}, {msg.tool_name!r})",
                )
            if self.revocation_fence.is_plugin_disabled(target_entry.plugin_id) or "revoked" in target_entry.projection_flags:
                raise PluginContractError("E_GRANT_REVOKED", f"Plugin {target_entry.plugin_id!r} is revoked")
            if not target_entry.enabled:
                raise PluginContractError("E_GRANT_DENIED", f"Plugin {target_entry.plugin_id!r} is disabled")
            if msg.generation != target_entry.generation:
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"MCP App generation {msg.generation} does not match current generation {target_entry.generation}",
                )

            # Read resource if backed by MCP server
            resource_contents: list[dict[str, Any]] = []
            owner_key = self._mcp_owner_keys.get(target_entry.plugin_id)
            if owner_key is not None and msg.resource_uri:
                try:
                    items = self.mcp_manager.read_resource(owner_key, msg.resource_uri)
                    resource_contents = [c.to_dict() for c in items]
                except PluginContractError:
                    resource_contents = []

            sess = _McpAppSession(
                scope=msg.scope(),
                plugin_id=target_entry.plugin_id,
                installation_id=target_entry.installation_id,
                raw_provider_id=target_cap.raw_provider_id,
                resource_uri=str(msg.resource_uri),
                sandbox=str(msg.sandbox),
                principal=hi_ref.principal,
                profile=hi_ref.profile,
                account=hi_ref.account,
                grant_id=grant_id,
                disposed=False,
            )
            with self._global_lock:
                self._app_sessions[scope_key] = sess

            return {
                "jsonrpc": "2.0",
                "protocol_version": MCP_APP_PROTOCOL_VERSION,
                "id": msg.id,
                "method": "ui/initialize",
                "initialized": True,
                "sandbox": "allow-scripts",
                "scope": sess.scope.to_dict(),
                "resource_uri": sess.resource_uri,
                "contents": resource_contents,
            }

        if existing_sess is None:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "MCP Apps bridge session is not initialized for this scope",
            )

        # Enforce exact scope, generation, principal/profile/account, and non-disposed invariant
        validate_mcp_app_bridge_message(
            msg,
            expected_scope=existing_sess.scope,
            disposed=existing_sess.disposed,
        )
        if (hi_ref.principal, hi_ref.profile, hi_ref.account) != (
            existing_sess.principal,
            existing_sess.profile,
            existing_sess.account,
        ):
            raise PluginContractError("E_GRANT_DENIED", "Cross-scope MCP Apps bridge invocation denied")

        if msg.method == "ui/dispose":
            with self._global_lock:
                existing_sess.disposed = True
            return {
                "jsonrpc": "2.0",
                "protocol_version": MCP_APP_PROTOCOL_VERSION,
                "method": "ui/dispose",
                "disposed": True,
                "scope": existing_sess.scope.to_dict(),
            }

        if msg.method == "ui/action":
            # Verify plugin/grant NOT revoked BEFORE invoking tool
            if self.revocation_fence.is_plugin_disabled(existing_sess.plugin_id):
                with self._global_lock:
                    existing_sess.disposed = True
                raise PluginContractError("E_GRANT_REVOKED", "MCP App plugin has been disabled/revoked")

            action_args = msg.params.get("arguments")
            if action_args is None:
                action_args = {
                    k: v for k, v in msg.params.items()
                    if k != "action_id"
                }
            if not isinstance(action_args, Mapping):
                raise PluginContractError("E_BAD_MANIFEST", "ui/action arguments must be a JSON object")

            invoked = self.invoke(
                identity,
                plugin_id=existing_sess.plugin_id,
                raw_provider_id=existing_sess.raw_provider_id,
                raw_server_id=existing_sess.scope.server_id,
                raw_tool_name=existing_sess.scope.tool_name,
                arguments=action_args,
                grant_id=grant_id or existing_sess.grant_id,
                grant_ref=grant_ref,
                session_id=existing_sess.scope.session_id,
                run_id=existing_sess.scope.run_id,
                raise_on_error=True,
            )
            cap_res = invoked["capability_result"]
            tool_result_msg = McpAppBridgeMessage(
                jsonrpc="2.0",
                protocol_version=MCP_APP_PROTOCOL_VERSION,
                id=msg.id,
                method="ui/tool_result",
                server_id=existing_sess.scope.server_id,
                tool_name=existing_sess.scope.tool_name,
                session_id=existing_sess.scope.session_id,
                run_id=existing_sess.scope.run_id,
                generation=existing_sess.scope.generation,
                params=self.credential_broker.sanitize_payload({
                    "action_id": msg.params["action_id"],
                    "status": cap_res["status"],
                    "data": cap_res["data"],
                    "evidence_refs": cap_res["evidence_refs"],
                    "gaps": cap_res["gaps"],
                }),
            )
            return tool_result_msg.to_dict()

        raise PluginContractError("E_UNSUPPORTED", f"Unsupported MCP Apps bridge method {msg.method!r}")

    # ------------------------------------------------------------------
    # Built-in Official `@modelcontextprotocol/ext-apps` (15 Apps + On-Demand MGRS Launch)
    # ------------------------------------------------------------------

    def list_ext_apps(self, identity: Any) -> dict[str, Any]:
        """List all 15 built-in official MCP Apps & 4 Skills without spawning any subprocess."""
        self._resolve_identity(identity)
        items: list[dict[str, Any]] = []
        for spec in OFFICIAL_EXT_APPS:
            st = self._plugin_status_dict(spec.plugin_id)
            items.append({
                **spec.to_dict(),
                "installed": bool(st.get("installed", False)),
                "enabled": bool(st.get("enabled", False)),
                "active_grant": bool(st.get("active_grant", False)),
                "runtime_state": st.get("runtime_state", "stopped"),
                "package_state": st.get("package_state", "absent"),
                "generation": int(st.get("generation", 0) or 0),
                "capabilities": st.get("capabilities") or [],
            })
        return {
            "contract_version": CONTRACT_VERSION,
            "bundle_version": OFFICIAL_EXT_APPS_BUNDLE_VERSION,
            "categories": [dict(c) for c in EXT_APP_CATEGORIES],
            "skills": [dict(s) for s in OFFICIAL_SKILLS],
            "items": items,
        }

    def launch_ext_app(
        self,
        identity: Any,
        *,
        app_id: str,
        grant_approved: bool = False,
        scopes: Sequence[str] | None = None,
        tool_name: str | None = None,
        arguments: Mapping[str, Any] | None = None,
        grant_id: str | None = None,
        session_id: str = "session-default",
        run_id: str = "run-default",
        deadline_ms: int = 30_000,
    ) -> dict[str, Any]:
        """On-demand MGRS-authorized install, stdio startup, tool invocation & UI resource read."""
        _, hi_ref = self._resolve_identity(identity)
        spec = resolve_ext_app_spec(app_id)
        if spec is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Unknown official ext-app {app_id!r}")

        target_tool = str(tool_name or spec.entry_tool).strip()
        call_args = dict(spec.default_args if arguments is None else arguments)
        req_scopes = tuple(scopes) if scopes else spec.required_grants

        if self.revocation_fence.is_plugin_disabled(spec.plugin_id):
            if not grant_approved:
                raise PluginContractError("E_GRANT_REVOKED", f"Plugin {spec.plugin_id!r} has been revoked")

        # Require explicit grant_approved OR an already active non-revoked grant before spawning anything
        existing_grant = None
        for g in self._active_grants.values():
            if (
                g.plugin_id == spec.plugin_id
                and g.host_identity == hi_ref
                and not g.revoked
                and not self.revocation_fence.is_grant_revoked(g.grant_id)
            ):
                existing_grant = g
                break
        if not grant_approved and existing_grant is None:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"MGRS explicit authorization (grant_approved=true) is required to launch {spec.app_id}",
            )

        with self._plugin_lock(spec.plugin_id):
            cmd = resolve_ext_app_stdio_command(spec)
            desc = build_ext_app_descriptor(spec)
            if self.store.get_installation(spec.plugin_id) is None:
                planned = self.plan(
                    identity,
                    operation="install",
                    plugin_id=spec.plugin_id,
                    source_kind="first_party",
                    source_ref=desc["source_ref"],
                    descriptor=desc,
                    target_version=spec.pinned_version,
                    install_approved=True,
                    grant_approved=bool(grant_approved),
                )
                self.apply(
                    identity,
                    plan=planned["plan"],
                    descriptor=desc,
                    runtime_config={
                        "runtime_kind": "mcp",
                        "transport": "stdio",
                        "command": cmd,
                        "framing": "newline",
                        "raw_provider_id": "mcp",
                        "raw_server_id": spec.raw_server_id,
                        "display_alias": spec.name_zh,
                        "max_frame_bytes": 12 * 1024 * 1024,
                    },
                )
            else:
                # Refresh pinned stdio launcher path before probe
                cur_cfg = self.store.get_config(spec.plugin_id)
                cur_cfg.update({
                    "runtime_kind": "mcp",
                    "transport": "stdio",
                    "command": cmd,
                    "framing": "newline",
                    "raw_provider_id": "mcp",
                    "raw_server_id": spec.raw_server_id,
                    "display_alias": spec.name_zh,
                    "max_frame_bytes": 12 * 1024 * 1024,
                })
                self.store.save_config(spec.plugin_id, cur_cfg)

            entry = self.inventory.get_plugin(spec.plugin_id)
            if entry is not None and (not entry.enabled or "revoked" in entry.projection_flags):
                self.enable(identity, plugin_id=spec.plugin_id, grant_approved=True)
                entry = self.inventory.get_plugin(spec.plugin_id)

            active_grant_id = grant_id
            if grant_approved or existing_grant is None:
                g_res = self.grant(
                    identity,
                    plugin_id=spec.plugin_id,
                    raw_provider_id="mcp",
                    raw_server_id=spec.raw_server_id,
                    tool_names=(target_tool,),
                    scopes=req_scopes,
                    ttl_seconds=3600,
                    grant_approved=True,
                )
                active_grant_id = (g_res.get("grants") or [{}])[0].get("grant_id")
            else:
                active_grant_id = existing_grant.grant_id

            entry = self.inventory.get_plugin(spec.plugin_id)
            if entry is None or entry.runtime_state != "ready":
                probe_res = self.probe(
                    identity,
                    plugin_id=spec.plugin_id,
                    timeout_s=max(15.0, float(deadline_ms) / 1000.0),
                )
                if not probe_res.get("ready"):
                    err_info = probe_res.get("error") or {}
                    raise PluginContractError(
                        str(err_info.get("code") or "E_TRANSPORT_FAILURE"),
                        str(err_info.get("message") or f"Failed to probe official ext-app {spec.app_id}"),
                    )
                entry = self.inventory.get_plugin(spec.plugin_id)

            # Promote discovered sub-tools (e.g. poll-system-stats, read_pdf_bytes, poll_tts_audio)
            # into an explicit MGRS grant for this session when user approved launch.
            discovered_tools = tuple(
                dict.fromkeys([target_tool] + [c.raw_tool_name for c in (entry.capabilities if entry else [])])
            )
            if grant_approved and discovered_tools:
                g_full = self.grant(
                    identity,
                    plugin_id=spec.plugin_id,
                    raw_provider_id="mcp",
                    raw_server_id=spec.raw_server_id,
                    tool_names=discovered_tools,
                    scopes=req_scopes,
                    ttl_seconds=3600,
                    grant_approved=True,
                )
                active_grant_id = (g_full.get("grants") or [{}])[0].get("grant_id") or active_grant_id

            invoked = self.invoke(
                identity,
                plugin_id=spec.plugin_id,
                raw_provider_id="mcp",
                raw_server_id=spec.raw_server_id,
                raw_tool_name=target_tool,
                arguments=call_args,
                grant_id=active_grant_id,
                session_id=session_id,
                run_id=run_id,
                deadline_ms=deadline_ms,
                required_scope="tool.invoke",
                raise_on_error=True,
            )

            owner_key = self._mcp_owner_keys.get(spec.plugin_id)
            if owner_key is None:
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP owner missing after probe for {spec.plugin_id}")
            items = self.mcp_manager.read_resource(owner_key, spec.ui_resource_uri)
            if not items:
                raise PluginContractError("E_UNSUPPORTED", f"Official ext-app UI resource {spec.ui_resource_uri} returned empty")
            res_dict = items[0].to_dict()

            cap_data = (invoked.get("capability_result") or {}).get("data")
            tool_result = cap_data if isinstance(cap_data, Mapping) else {"content": [], "structuredContent": cap_data}
            entry_after = self.inventory.get_plugin(spec.plugin_id)
            generation = entry_after.generation if entry_after is not None else 1

            return {
                "ok": True,
                "protocol": "ext-apps/2.0",
                "app": spec.to_dict(),
                "status": self._plugin_status_dict(spec.plugin_id),
                "grant_id": active_grant_id,
                "scope": {
                    "plugin_id": spec.plugin_id,
                    "server_id": spec.raw_server_id,
                    "tool_name": target_tool,
                    "session_id": session_id,
                    "run_id": run_id,
                    "generation": generation,
                    "version": spec.pinned_version,
                    "resource_uri": spec.ui_resource_uri,
                },
                "tool_name": target_tool,
                "arguments": call_args,
                "tool_result": dict(tool_result),
                "resource": res_dict,
            }

    def read_ext_app_resource(
        self,
        identity: Any,
        *,
        plugin_id: str,
        uri: str,
        generation: int | None = None,
        grant_id: str | None = None,
    ) -> dict[str, Any]:
        """Read an MCP App resource strictly under active MGRS grant + RevocationFence."""
        _, hi_ref = self._resolve_identity(identity)
        pid = validate_plugin_id(plugin_id, "$.plugin_id")
        clean_uri = str(uri or "").strip()
        if not clean_uri or "file://" in clean_uri.lower() or ".." in clean_uri:
            raise PluginContractError("E_BAD_MANIFEST", "Invalid or unsafe MCP resource URI")

        with self._plugin_lock(pid):
            entry = self.inventory.get_plugin(pid)
            if entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")
            if self.revocation_fence.is_plugin_disabled(pid) or "revoked" in entry.projection_flags:
                raise PluginContractError("E_GRANT_REVOKED", f"Plugin {pid!r} has been revoked")
            if not entry.enabled:
                raise PluginContractError("E_GRANT_DENIED", f"Plugin {pid!r} is disabled")
            if generation is not None and int(generation) != int(entry.generation):
                raise PluginContractError("E_STALE_GENERATION", "Generation mismatch on MCP resource read")

            matching_grant = next(
                (
                    g for g in self._active_grants.values()
                    if g.plugin_id == pid
                    and g.generation == entry.generation
                    and g.host_identity == hi_ref
                    and not g.revoked
                    and not self.revocation_fence.is_grant_revoked(g.grant_id)
                    and (grant_id is None or g.grant_id == grant_id)
                    and ("resource.read" in g.scopes or "tool.invoke" in g.scopes)
                ),
                None,
            )
            if matching_grant is None:
                raise PluginContractError("E_GRANT_DENIED", "Active resource.read MGRS grant required")

            owner_key = self._mcp_owner_keys.get(pid)
            if owner_key is None:
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP server {pid!r} is not running")
            contents = self.mcp_manager.read_resource(owner_key, clean_uri)
            return {
                "ok": True,
                "uri": clean_uri,
                "contents": [c.to_dict() for c in contents],
            }

    # ------------------------------------------------------------------
    # Runtime Teardown & Shutdown
    # ------------------------------------------------------------------

    def _stop_cordis_bridge_locked(self, plugin_id: str) -> None:
        bridge = self._cordis_bridges.pop(plugin_id, None)
        if bridge is not None:
            try:
                if bridge.is_running:
                    try:
                        bridge.unload_plugin(plugin_id=plugin_id, deadline_ms=3000)
                    except Exception:
                        pass
            finally:
                bridge.shutdown()

    def _stop_plugin_runtime_locked(self, plugin_id: str) -> None:
        owner_key = self._mcp_owner_keys.pop(plugin_id, None)
        if owner_key is not None:
            try:
                self.mcp_manager.dispose_server(owner_key)
            except Exception:
                pass
        self._stop_cordis_bridge_locked(plugin_id)

    def shutdown(self) -> None:
        """Deterministically tear down all MCP servers and isolated Cordis workers."""
        with self._global_lock:
            bridges = list(self._cordis_bridges.values())
            self._cordis_bridges.clear()
            self._mcp_owner_keys.clear()
            self._chat_app_receipts.clear()
            for sess in self._app_sessions.values():
                sess.disposed = True
        for bridge in bridges:
            try:
                bridge.shutdown()
            except Exception:
                pass
        try:
            self.mcp_manager.dispose()
        except Exception:
            pass
