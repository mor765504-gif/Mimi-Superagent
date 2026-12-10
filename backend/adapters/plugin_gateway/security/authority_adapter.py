"""HostAuthority Dynamic Plugin Grant Adapter for V17P-W07.

Wraps existing Mimi Core `HostAuthority` & `HostIdentity` (leaving Core `CAPABILITIES` untouched!)
and `deploy.mimi_cli.native_mcp_authority` raw-pair semantics to provide:
- Separate admin/install/build-script/configure/OAuth/execute privilege checks
- Recursive stripping & fail-closed rejection of model-supplied authority/binding keys
- Strict binding verification over (principal, profile, account, task_scope, generation)
  + (installation_id, plugin_id, version, generation, raw_provider_id, raw_server_id, raw_tool_name)
- Zero display-alias authority resolution
- Monotonic host/plugin generation ABA fencing and restart non-resurrection
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import secrets
import sys
import threading
import uuid

from adapters.plugin_gateway.contracts import (
    CapabilityGrant,
    HostIdentityRef,
    InstallPlan,
    PluginCapabilityBinding,
    PluginContractError,
    assert_no_model_authority_claims,
    authorize_invocation,
    strip_plugin_model_bindings,
    validate_activation_approval,
    validate_plan_for_apply,
    validate_plugin_id,
    validate_semver,
)
from .revocation import RevocationFence, RevocationReport
from .vault import normalize_origin


def _ensure_core_importable() -> None:
    core_dir = Path(__file__).resolve().parents[3] / "core"
    core_str = str(core_dir)
    if core_dir.is_dir() and core_str not in sys.path:
        sys.path.append(core_str)


_ensure_core_importable()

from assisthub_core.tools.authority import (  # noqa: E402
    AuthorityDenied,
    CAPABILITIES as CORE_CAPABILITIES,
    HostAuthority,
    HostIdentity,
)
from deploy.mimi_cli import native_mcp_authority as native_mcp  # noqa: E402


ADMIN_ACTIONS = frozenset((
    "install",
    "update",
    "remove",
    "build_script",
    "configure",
    "enable",
    "disable",
    "oauth_consent",
    "grant_issue",
    "grant_revoke",
))


def _utc_now(now: str | datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(now.replace("Z", "+00:00"))


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class InstallationRecord:
    """Host-owned installation state tracked for monotonic generation fencing."""

    installation_id: str
    plugin_id: str
    version: str
    generation: int
    enabled: bool = False
    projection_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuthorizedInvocation:
    """Verified invocation receipt returned strictly before transport."""

    authority_key: tuple
    host_identity: HostIdentityRef
    binding: PluginCapabilityBinding
    grant: CapabilityGrant
    clean_args: dict


@dataclass(frozen=True)
class ContinuousDelegationGrant:
    """Scoped MGRS continuous delegation grant allowing bounded steps without per-step prompts."""

    grant_id: str
    host_identity: HostIdentityRef
    allowed_sites: tuple[str, ...]
    allowed_actions: tuple[str, ...]
    max_budget: float
    issued_at: str
    expires_at: str
    installation_id: str | None = None
    plugin_id: str | None = None
    generation: int = 1
    revoked: bool = False

    def to_dict(self) -> dict:
        return {
            "grant_id": self.grant_id,
            "host_identity": self.host_identity.to_dict(),
            "allowed_sites": list(self.allowed_sites),
            "allowed_actions": list(self.allowed_actions),
            "max_budget": self.max_budget,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "installation_id": self.installation_id,
            "plugin_id": self.plugin_id,
            "generation": self.generation,
            "revoked": self.revoked,
        }


@dataclass(frozen=True)
class DelegationStepRequest:
    """Candidate step evaluated under an active MGRS continuous delegation grant."""

    grant_id: str
    site: str
    account: str
    action: str
    task_scope: str | None = None
    cost: float = 1.0
    external_auth_prompt: bool = False
    auth_prompt_kind: str | None = None
    effect_status: str = "known"


@dataclass(frozen=True)
class DelegationDecision:
    """Outcome of `evaluate_continuous_delegation`: continuous pass OR takeover/reconciliation/stop."""

    decision: str  # "allow_continuous" | "require_takeover" | "require_reconciliation" | "denied_revoked"
    proceed_without_confirmation: bool
    requires_takeover: bool
    requires_reconciliation: bool
    stopped: bool
    reason_code: str
    reason: str
    grant_id: str
    remaining_budget: float
    steps_used: int
    reconciliation_record_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "decision": self.decision,
            "proceed_without_confirmation": self.proceed_without_confirmation,
            "requires_takeover": self.requires_takeover,
            "requires_reconciliation": self.requires_reconciliation,
            "stopped": self.stopped,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "grant_id": self.grant_id,
            "remaining_budget": self.remaining_budget,
            "steps_used": self.steps_used,
            "reconciliation_record_id": self.reconciliation_record_id,
        }


class HostAuthorityAdapter:
    """Host-owned dynamic plugin authority adapter wrapping Core HostAuthority.

    - Never mutates `assisthub_core.tools.authority.CAPABILITIES`.
    - Separates admin/install/build-script/configure/OAuth/execute privileges.
    - Enforces ABA host generation fencing, monotonic plugin generation fencing,
      and non-resurrection across restarts.
    """

    def __init__(
        self,
        core_authority: HostAuthority,
        *,
        admin_permits: Callable[[HostIdentity, str, str], bool] | None = None,
        revocation_fence: RevocationFence | None = None,
    ):
        if type(core_authority) is not HostAuthority:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "core_authority must be an instance of assisthub_core.tools.authority.HostAuthority",
            )
        self.core_authority = core_authority
        self._admin_permits = admin_permits
        self.revocation_fence = revocation_fence or RevocationFence()
        self._lock = threading.RLock()
        self._core_capabilities_snapshot = frozenset(CORE_CAPABILITIES.items())

        # Monotonic ABA high-water mark per (principal, profile, account, task_scope)
        self._host_gen_high_water: dict[tuple[str, str, str, str], int] = {}
        # Installation records keyed by installation_id
        self._installations: dict[str, InstallationRecord] = {}
        self._plugin_to_installation: dict[str, str] = {}
        # Dynamic grants keyed strictly by grant_id (NEVER display_alias!)
        self._grants: dict[str, CapabilityGrant] = {}
        # Opaque host-side grant bearer refs -> grant_id
        self._grant_refs: dict[str, str] = {}
        # Retired grants & refs that can NEVER be resurrected
        self._retired_grant_ids: set[str] = set()
        self._retired_grant_refs: set[str] = set()
        # Known revoked host refs for explicit error classification
        self._revoked_host_refs: set[str] = set()
        # V18-W16 MGRS continuous delegation state
        self._delegations: dict[str, ContinuousDelegationGrant] = {}
        self._delegation_budget_used: dict[str, float] = {}
        self._delegation_steps_used: dict[str, int] = {}
        self._delegation_unknown_effects: dict[str, list[str]] = {}

    def assert_core_capabilities_untouched(self) -> None:
        """Invariant check: dynamic plugin registration never widens Core CAPABILITIES."""
        if frozenset(CORE_CAPABILITIES.items()) != self._core_capabilities_snapshot:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Core CAPABILITIES table was mutated unexpectedly",
            )

    def _scope_tuple(self, hi: HostIdentityRef) -> tuple[str, str, str, str]:
        return (hi.principal, hi.profile, hi.account, hi.task_scope)

    def _observe_host_identity_locked(self, hi: HostIdentityRef) -> None:
        key = self._scope_tuple(hi)
        hw = self._host_gen_high_water.get(key, 0)
        if hi.generation < hw:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"ABA host generation regression detected ({hi.generation} < high-water {hw})",
                details={"generation": hi.generation, "high_water": hw},
            )
        if hi.generation > hw:
            self._host_gen_high_water[key] = hi.generation

    def record_host_generation(self, identity: HostIdentity | HostIdentityRef) -> int:
        """Explicitly advance the host ABA generation high-water mark (e.g., on identity rotation)."""
        hi = (
            identity
            if isinstance(identity, HostIdentityRef)
            else HostIdentityRef.from_core_host_identity(identity)
        )
        with self._lock:
            self._observe_host_identity_locked(hi)
            return self._host_gen_high_water[self._scope_tuple(hi)]

    def _resolve_current_host_identity(self, host_ref: str) -> tuple[HostIdentity, HostIdentityRef]:
        if not isinstance(host_ref, str) or not host_ref.strip():
            raise PluginContractError("E_GRANT_DENIED", "Valid host_ref is required")
        with self._lock:
            if host_ref in self._revoked_host_refs:
                raise PluginContractError("E_GRANT_REVOKED", "Host authority reference has been revoked")
        try:
            core_id = self.core_authority.identity(host_ref)
        except AuthorityDenied as exc:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Current host authority verification failed",
                details={"core_reason": str(exc)},
            ) from exc
        hi_ref = HostIdentityRef.from_core_host_identity(core_id)
        with self._lock:
            self._observe_host_identity_locked(hi_ref)
        return core_id, hi_ref

    def revoke_host_ref(self, host_ref: str) -> None:
        """Revoke a Core host reference and record it as retired."""
        with self._lock:
            self._revoked_host_refs.add(host_ref)
        self.core_authority.revoke(host_ref)

    # ------------------------------------------------------------------
    # Installation & monotonic generation management
    # ------------------------------------------------------------------

    def register_installation(
        self,
        *,
        installation_id: str,
        plugin_id: str,
        version: str,
        generation: int = 1,
        enabled: bool = False,
    ) -> InstallationRecord:
        """Register a plugin installation; defaults to installed_disabled (enabled=False)."""
        validate_plugin_id(plugin_id, "$.plugin_id")
        validate_semver(version, "$.version")
        if not isinstance(installation_id, str) or not installation_id.strip():
            raise PluginContractError("E_BAD_MANIFEST", "installation_id must be a non-empty string")
        if type(generation) is not int or generation < 1:
            raise PluginContractError("E_BAD_MANIFEST", "generation must be an integer >= 1")
        with self._lock:
            min_gen = self.revocation_fence.min_allowed_generation(installation_id)
            if generation < min_gen:
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"Cannot register installation at fenced generation {generation} (< {min_gen})",
                )
            existing = self._installations.get(installation_id)
            if existing is not None and generation <= existing.generation:
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"Installation generation must monotonically increase ({generation} <= {existing.generation})",
                )
            rec = InstallationRecord(
                installation_id=installation_id,
                plugin_id=plugin_id,
                version=version,
                generation=generation,
                enabled=bool(enabled),
                projection_flags=self.revocation_fence.projection_flags_for(plugin_id),
            )
            self._installations[installation_id] = rec
            self._plugin_to_installation[plugin_id] = installation_id
            return rec

    def get_installation(self, installation_id: str) -> InstallationRecord | None:
        with self._lock:
            return self._installations.get(installation_id)

    def bump_installation_generation(
        self,
        installation_id: str,
        *,
        new_version: str | None = None,
        enabled: bool | None = None,
        reason: str = "generation_bumped",
    ) -> InstallationRecord:
        """Monotonically advance plugin installation generation and fence prior generation."""
        with self._lock:
            existing = self._installations.get(installation_id)
            if existing is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Unknown installation {installation_id!r}")
            prev_gen = existing.generation
            next_gen = max(prev_gen + 1, self.revocation_fence.min_allowed_generation(installation_id))
            ver = existing.version if new_version is None else validate_semver(new_version, "$.version")
            next_enabled = existing.enabled if enabled is None else bool(enabled)
            updated = InstallationRecord(
                installation_id=existing.installation_id,
                plugin_id=existing.plugin_id,
                version=ver,
                generation=next_gen,
                enabled=next_enabled,
                projection_flags=self.revocation_fence.projection_flags_for(existing.plugin_id),
            )
            self._installations[installation_id] = updated
        # Fence all prior generations <= prev_gen
        self.revocation_fence.fence_generation(installation_id, prev_gen, reason=reason)
        return updated

    # ------------------------------------------------------------------
    # Admin privilege separation (install / build_script / configure / OAuth / enable / revoke)
    # ------------------------------------------------------------------

    def require_admin_action(
        self,
        host_ref: str,
        action: str,
        *,
        plugin_id: str,
        installation_id: str | None = None,
        expected_generation: int | None = None,
        plan: InstallPlan | None = None,
        install_approved: bool = False,
        build_script_approved: bool = False,
        grant_approved: bool = False,
        oauth_consent_approved: bool = False,
        explicit_user_approval: bool = False,
    ) -> HostIdentityRef:
        """Enforce explicit admin privilege checks strictly separated from tool execution."""
        if action not in ADMIN_ACTIONS:
            raise PluginContractError("E_UNSUPPORTED", f"Unsupported admin action {action!r}")
        validate_plugin_id(plugin_id, "$.plugin_id")

        core_id, hi_ref = self._resolve_current_host_identity(host_ref)

        # Host-owned admin authorization callback (fail closed if missing or False)
        if self._admin_permits is None:
            raise PluginContractError(
                "E_GRANT_DENIED",
                "Admin policy callback is not configured; admin action denied",
            )
        try:
            permitted = self._admin_permits(core_id, action, plugin_id) is True
        except Exception as exc:
            raise PluginContractError("E_GRANT_DENIED", "Admin policy evaluation failed") from exc
        if not permitted:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Host authority does not permit admin action {action!r} for plugin {plugin_id!r}",
            )

        # Verify installation generation fencing when applicable
        current_gen = 0
        with self._lock:
            inst = None
            if installation_id is not None:
                inst = self._installations.get(installation_id)
            elif plugin_id in self._plugin_to_installation:
                inst = self._installations.get(self._plugin_to_installation[plugin_id])
            if inst is not None:
                current_gen = inst.generation
        if expected_generation is not None and expected_generation != current_gen:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"Expected generation {expected_generation} does not match current generation {current_gen}",
            )

        # Distinct privilege approval gates (never conflated!)
        if action in ("install", "update", "remove"):
            if plan is not None:
                validate_plan_for_apply(plan, current_generation=current_gen)
            else:
                if not install_approved:
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        f"Explicit install_approved=True is required for {action!r}",
                    )
        elif action == "build_script":
            if plan is not None:
                validate_plan_for_apply(plan, current_generation=current_gen)
                if not plan.build_script_approved:
                    raise PluginContractError(
                        "E_GRANT_DENIED",
                        "Separate build_script_approved=True is required for build script execution",
                    )
            elif not build_script_approved:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Separate build_script_approved=True is required for build script execution",
                )
        elif action in ("enable", "grant_issue"):
            if plan is not None:
                validate_activation_approval(plan)
            elif not grant_approved:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Separate grant_approved=True is required for {action!r} (install approval is insufficient)",
                )
        elif action == "oauth_consent":
            if not oauth_consent_approved:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Explicit oauth_consent_approved=True is required for OAuth authorization",
                )
        elif action in ("configure", "disable", "grant_revoke"):
            if not explicit_user_approval:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Explicit user approval is required for {action!r}",
                )

        # Re-verify current host identity after policy checks (TOCTOU fence)
        core_id_after, _ = self._resolve_current_host_identity(host_ref)
        if core_id_after != core_id:
            raise PluginContractError("E_STALE_GENERATION", "Host identity changed during admin check")

        return hi_ref

    # ------------------------------------------------------------------
    # Dynamic plugin capability grant lifecycle
    # ------------------------------------------------------------------

    def issue_grant(
        self,
        host_ref: str,
        *,
        installation_id: str,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
        scopes: tuple[str, ...] = ("tool.invoke",),
        ttl_seconds: int = 300,
        grant_approved: bool = True,
        grant_id: str | None = None,
        now: str | datetime | None = None,
    ) -> tuple[CapabilityGrant, str]:
        """Issue a scoped, generation-bound CapabilityGrant and opaque host grant_ref."""
        self.assert_core_capabilities_untouched()
        if type(ttl_seconds) is not int or not (1 <= ttl_seconds <= 86400):
            raise PluginContractError("E_BAD_MANIFEST", "ttl_seconds must be between 1 and 86400")

        with self._lock:
            inst = self._installations.get(installation_id)
            if inst is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Installation {installation_id!r} not found")

        hi_ref = self.require_admin_action(
            host_ref,
            "grant_issue",
            plugin_id=inst.plugin_id,
            installation_id=installation_id,
            grant_approved=grant_approved,
        )

        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=ttl_seconds)
        gid = grant_id or f"grant-{secrets.token_hex(12)}"

        with self._lock:
            if gid in self._retired_grant_ids or self.revocation_fence.is_grant_revoked(gid):
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    f"Retired grant_id {gid!r} cannot be resurrected",
                )
            inst = self._installations.get(installation_id)
            if inst is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Installation {installation_id!r} not found")
            grant = CapabilityGrant(
                grant_id=gid,
                host_identity=hi_ref,
                installation_id=inst.installation_id,
                plugin_id=inst.plugin_id,
                version=inst.version,
                generation=inst.generation,
                raw_provider_id=raw_provider_id,
                raw_server_id=raw_server_id,
                raw_tool_name=raw_tool_name,
                scopes=tuple(scopes),
                issued_at=_iso_z(now_dt),
                expires_at=_iso_z(expires_dt),
                revoked=False,
            )
            grant_ref = f"gref_{secrets.token_urlsafe(24)}"
            self._grants[gid] = grant
            self._grant_refs[grant_ref] = gid
            return grant, grant_ref

    def enable_plugin(
        self,
        host_ref: str,
        *,
        installation_id: str,
        grant_approved: bool = True,
    ) -> InstallationRecord:
        """Enable an installed plugin (requires separate grant_approved=True)."""
        with self._lock:
            inst = self._installations.get(installation_id)
            if inst is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Installation {installation_id!r} not found")
        self.require_admin_action(
            host_ref,
            "enable",
            plugin_id=inst.plugin_id,
            installation_id=installation_id,
            grant_approved=grant_approved,
        )
        self.revocation_fence.re_enable_plugin(inst.plugin_id)
        # Advance generation on re-enable so previously issued/disabled handles cannot resurrect!
        return self.bump_installation_generation(
            installation_id,
            enabled=True,
            reason="plugin_enabled_new_generation",
        )

    def revoke_grant(
        self,
        grant_id: str,
        *,
        reason: str = "grant_revoked",
        bump_generation: bool = True,
        now: datetime | None = None,
    ) -> RevocationReport:
        """Revoke grant_id immediately, mark projection 'revoked', and advance generation."""
        inst_id = None
        plugin_id = None
        with self._lock:
            self._retired_grant_ids.add(grant_id)
            grant = self._grants.get(grant_id)
            if grant is not None:
                inst_id = grant.installation_id
                plugin_id = grant.plugin_id
                self._grants[grant_id] = replace(grant, revoked=True)
            deleg = self._delegations.get(grant_id)
            if deleg is not None:
                inst_id = inst_id or deleg.installation_id
                plugin_id = plugin_id or deleg.plugin_id
                self._delegations[grant_id] = replace(deleg, revoked=True)
            for ref, mapped_gid in list(self._grant_refs.items()):
                if mapped_gid == grant_id:
                    self._grant_refs.pop(ref, None)
                    self._retired_grant_refs.add(ref)
        report = self.revocation_fence.revoke(grant_id, plugin_id=plugin_id, reason=reason, now=now)
        if bump_generation and inst_id is not None:
            self.bump_installation_generation(inst_id, reason=f"grant_revoked:{grant_id}")
        return report

    def disable_plugin(
        self,
        plugin_id: str,
        *,
        reason: str = "plugin_disabled",
        now: datetime | None = None,
    ) -> RevocationReport:
        """Disable plugin immediately, fence all active calls, and bump generation."""
        inst_id = None
        with self._lock:
            inst_id = self._plugin_to_installation.get(plugin_id)
            if inst_id is not None and inst_id in self._installations:
                existing = self._installations[inst_id]
                self._installations[inst_id] = replace(
                    existing,
                    enabled=False,
                    projection_flags=("revoked",),
                )
            for gid, grant in list(self._grants.items()):
                if grant.plugin_id == plugin_id:
                    self._grants[gid] = replace(grant, revoked=True)
                    self._retired_grant_ids.add(gid)
            for gid, deleg in list(self._delegations.items()):
                if deleg.plugin_id == plugin_id:
                    self._delegations[gid] = replace(deleg, revoked=True)
                    self._retired_grant_ids.add(gid)
            for ref, mapped_gid in list(self._grant_refs.items()):
                if mapped_gid in self._retired_grant_ids:
                    self._grant_refs.pop(ref, None)
                    self._retired_grant_refs.add(ref)
        report = self.revocation_fence.disable(plugin_id, reason=reason, now=now)
        if inst_id is not None:
            self.bump_installation_generation(inst_id, enabled=False, reason=reason)
        return report

    # ------------------------------------------------------------------
    # Model argument hygiene & capability call authorization
    # ------------------------------------------------------------------

    @staticmethod
    def strip_model_args(raw_args):
        """Recursively strip all Mimi HOST_BINDING_FIELDS and plugin host-owned keys."""
        return strip_plugin_model_bindings(raw_args)

    @staticmethod
    def verify_no_model_authority_claims(raw_args) -> None:
        """Fail closed (E_GRANT_DENIED) if model arguments carry any authority/binding claim."""
        assert_no_model_authority_claims(raw_args)

    def authorize_capability_call(
        self,
        host_ref: str,
        binding: PluginCapabilityBinding,
        *,
        grant_id: str | None = None,
        grant_ref: str | None = None,
        model_args: Mapping | None = None,
        required_scope: str = "tool.invoke",
        now: str | datetime | None = None,
        expected_core_capability: tuple[str, str] | None = None,
    ) -> AuthorizedInvocation:
        """Verify authority, scope, raw identity, ABA/plugin generation, and model args BEFORE transport.

        Never resolves authority by display_alias.
        """
        self.assert_core_capabilities_untouched()

        # 1. Fail closed on any model-supplied authority/binding keys
        clean_args: dict = {}
        if model_args is not None:
            assert_no_model_authority_claims(model_args)
            stripped = strip_plugin_model_bindings(model_args)
            if not isinstance(stripped, Mapping):
                raise PluginContractError("E_BAD_MANIFEST", "model_args must be a JSON object")
            clean_args = dict(stripped)

        if not isinstance(binding, PluginCapabilityBinding):
            raise PluginContractError("E_BAD_MANIFEST", "binding must be PluginCapabilityBinding")

        # 2. Verify live Core HostAuthority identity + ABA generation high-water fence
        core_id, current_hi = self._resolve_current_host_identity(host_ref)

        # 3. Resolve installation and check enabled / disabled state
        with self._lock:
            inst = self._installations.get(binding.installation_id)
            if inst is None:
                raise PluginContractError(
                    "E_NOT_INSTALLED",
                    f"Plugin installation {binding.installation_id!r} is not installed",
                )
            if inst.plugin_id != binding.plugin_id:
                raise PluginContractError("E_GRANT_DENIED", "Installation plugin_id mismatch")
            if inst.version != binding.version:
                raise PluginContractError("E_STALE_GENERATION", "Plugin installation version mismatch")

            if self.revocation_fence.is_plugin_disabled(inst.plugin_id):
                raise PluginContractError("E_GRANT_REVOKED", f"Plugin {inst.plugin_id!r} is disabled")
            if not inst.enabled:
                raise PluginContractError("E_GRANT_DENIED", f"Plugin {inst.plugin_id!r} is not enabled")

            # 4. Resolve grant strictly by grant_id or opaque grant_ref (NEVER display_alias!)
            resolved_gid = grant_id
            if grant_ref is not None:
                if grant_ref in self._retired_grant_refs:
                    raise PluginContractError("E_GRANT_REVOKED", "Grant reference has been revoked")
                mapped_gid = self._grant_refs.get(grant_ref)
                if mapped_gid is None:
                    raise PluginContractError("E_GRANT_DENIED", "Forged or unknown grant_ref")
                if resolved_gid is not None and resolved_gid != mapped_gid:
                    raise PluginContractError("E_GRANT_DENIED", "grant_id does not match grant_ref")
                resolved_gid = mapped_gid

            if not isinstance(resolved_gid, str) or not resolved_gid.strip():
                raise PluginContractError("E_GRANT_DENIED", "Explicit grant_id or grant_ref is required")

            if resolved_gid in self._retired_grant_ids or self.revocation_fence.is_grant_revoked(resolved_gid):
                raise PluginContractError("E_GRANT_REVOKED", f"Grant {resolved_gid!r} has been revoked")

            grant = self._grants.get(resolved_gid)
            if grant is None:
                raise PluginContractError("E_GRANT_DENIED", f"Unknown or forged grant {resolved_gid!r}")

            current_install_gen = inst.generation

        # 5. Check revocation fence (generation + plugin + grant)
        self.revocation_fence.assert_not_revoked(
            grant_id=grant.grant_id,
            plugin_id=inst.plugin_id,
            installation_id=inst.installation_id,
            generation=binding.generation,
        )

        # 6. Canonical W02 authorize_invocation (scope, ABA gen, install gen, exact raw key, expiry)
        auth_key = authorize_invocation(
            binding,
            grant,
            current_host_identity=current_hi,
            current_installation_generation=current_install_gen,
            required_scope=required_scope,
            now=now,
        )

        # 7. Optional Core HostAuthority capability check for Core/Hermes bridged tools
        if expected_core_capability is not None:
            try:
                self.core_authority.require(host_ref, expected_core_capability)
                if CORE_CAPABILITIES.get(expected_core_capability[1]) == expected_core_capability:
                    self.core_authority.require_tool(host_ref, expected_core_capability[1])
            except AuthorityDenied as exc:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Core HostAuthority denied underlying capability",
                    details={"core_reason": str(exc)},
                ) from exc

        # 8. Final TOCTOU identity check before returning authorization
        core_id_after, _ = self._resolve_current_host_identity(host_ref)
        if core_id_after != core_id:
            raise PluginContractError("E_STALE_GENERATION", "Host identity changed during authorization")

        return AuthorizedInvocation(
            authority_key=auth_key,
            host_identity=current_hi,
            binding=binding,
            grant=grant,
            clean_args=clean_args,
        )

    # ------------------------------------------------------------------
    # V18-W16 MGRS Continuous Delegation & Boundary Takeover
    # ------------------------------------------------------------------

    def register_continuous_delegation(
        self,
        host_ref: str,
        *,
        allowed_sites: Sequence[str],
        allowed_actions: Sequence[str],
        max_budget: float = 10.0,
        ttl_seconds: int = 300,
        grant_id: str | None = None,
        installation_id: str | None = None,
        plugin_id: str | None = None,
        grant_approved: bool = True,
        now: str | datetime | None = None,
    ) -> ContinuousDelegationGrant:
        """Issue a bounded MGRS continuous delegation grant anchored to live HostIdentity."""
        self.assert_core_capabilities_untouched()
        if not grant_approved:
            raise PluginContractError("E_GRANT_DENIED", "Explicit grant_approved=True is required")
        if not allowed_sites:
            raise PluginContractError("E_BAD_MANIFEST", "allowed_sites must be non-empty")
        if not allowed_actions:
            raise PluginContractError("E_BAD_MANIFEST", "allowed_actions must be non-empty")
        if not isinstance(max_budget, (int, float)) or type(max_budget) is bool or not math.isfinite(max_budget) or max_budget <= 0:
            raise PluginContractError("E_BAD_MANIFEST", "max_budget must be a positive finite number")
        if type(ttl_seconds) is not int or not (1 <= ttl_seconds <= 86400):
            raise PluginContractError("E_BAD_MANIFEST", "ttl_seconds must be an integer in [1, 86400]")

        norm_sites = tuple(normalize_origin(s) for s in allowed_sites)
        clean_actions = tuple(str(a).strip() for a in allowed_actions if isinstance(a, str) and a.strip())
        if len(clean_actions) != len(allowed_actions):
            raise PluginContractError("E_BAD_MANIFEST", "allowed_actions must be non-empty strings")

        core_id, hi_ref = self._resolve_current_host_identity(host_ref)
        if self._admin_permits is not None:
            target_pid = plugin_id or "mgrs.continuous.delegation"
            if self._admin_permits(core_id, "grant_issue", target_pid) is not True:
                raise PluginContractError("E_GRANT_DENIED", "Host admin policy denied continuous delegation grant")
        elif plugin_id is not None:
            raise PluginContractError("E_GRANT_DENIED", "Admin policy callback required for plugin-bound delegation")

        gen = 1
        with self._lock:
            if installation_id is not None:
                inst = self._installations.get(installation_id)
                if inst is None:
                    raise PluginContractError("E_NOT_INSTALLED", f"Installation {installation_id!r} not found")
                if plugin_id is not None and inst.plugin_id != plugin_id:
                    raise PluginContractError("E_GRANT_DENIED", "Delegation plugin_id mismatch")
                plugin_id = inst.plugin_id
                gen = inst.generation

        gid = grant_id or f"mgrs-{secrets.token_hex(12)}"
        now_dt = _utc_now(now)
        expires_dt = now_dt + timedelta(seconds=ttl_seconds)

        with self._lock:
            if gid in self._retired_grant_ids or self.revocation_fence.is_grant_revoked(gid):
                raise PluginContractError("E_GRANT_REVOKED", f"Retired grant_id {gid!r} cannot be resurrected")
            grant = ContinuousDelegationGrant(
                grant_id=gid,
                host_identity=hi_ref,
                allowed_sites=norm_sites,
                allowed_actions=clean_actions,
                max_budget=float(max_budget),
                issued_at=_iso_z(now_dt),
                expires_at=_iso_z(expires_dt),
                installation_id=installation_id,
                plugin_id=plugin_id,
                generation=gen,
                revoked=False,
            )
            self._delegations[gid] = grant
            self._delegation_budget_used[gid] = 0.0
            self._delegation_steps_used[gid] = 0
            self._delegation_unknown_effects[gid] = []
            return grant

    def resolve_delegation_reconciliation(self, grant_id: str, reconciliation_id: str) -> bool:
        """Clear a reconciled UNKNOWN side effect on `grant_id` after explicit host verification."""
        with self._lock:
            pending = self._delegation_unknown_effects.get(grant_id)
            if not pending or reconciliation_id not in pending:
                return False
            pending.remove(reconciliation_id)
            return True

    def evaluate_continuous_delegation(
        self,
        host_ref: str,
        request: DelegationStepRequest | None = None,
        *,
        grant_id: str | None = None,
        site: str | None = None,
        account: str | None = None,
        action: str | None = None,
        task_scope: str | None = None,
        cost: float = 1.0,
        external_auth_prompt: bool = False,
        auth_prompt_kind: str | None = None,
        effect_status: str = "known",
        now: str | datetime | None = None,
        consume_budget: bool = True,
    ) -> DelegationDecision:
        """Evaluate whether an operation proceeds continuously under an active MGRS grant or triggers takeover."""
        if request is not None:
            grant_id = request.grant_id
            site = request.site
            account = request.account
            action = request.action
            task_scope = request.task_scope
            cost = request.cost
            external_auth_prompt = request.external_auth_prompt
            auth_prompt_kind = request.auth_prompt_kind
            effect_status = request.effect_status

        gid = grant_id or ""
        if not gid:
            raise PluginContractError("E_BAD_MANIFEST", "grant_id is required")

        try:
            _, current_hi = self._resolve_current_host_identity(host_ref)
        except PluginContractError as exc:
            is_revoked = exc.code == "E_GRANT_REVOKED"
            return DelegationDecision(
                decision="denied_revoked" if is_revoked else "require_takeover",
                proceed_without_confirmation=False,
                requires_takeover=True,
                requires_reconciliation=False,
                stopped=is_revoked,
                reason_code=exc.code,
                reason=exc.message,
                grant_id=gid,
                remaining_budget=0.0,
                steps_used=0,
            )

        now_dt = _utc_now(now)

        with self._lock:
            grant = self._delegations.get(gid)
            used = self._delegation_budget_used.get(gid, 0.0)
            steps = self._delegation_steps_used.get(gid, 0)
            remaining = max(0.0, (grant.max_budget - used) if grant is not None else 0.0)

            def _reject(
                decision: str,
                code: str,
                reason: str,
                *,
                reconcile: bool = False,
                stopped: bool = False,
                recon_id: str | None = None,
            ) -> DelegationDecision:
                return DelegationDecision(
                    decision=decision,
                    proceed_without_confirmation=False,
                    requires_takeover=True,
                    requires_reconciliation=reconcile,
                    stopped=stopped,
                    reason_code=code,
                    reason=reason,
                    grant_id=gid,
                    remaining_budget=remaining,
                    steps_used=steps,
                    reconciliation_record_id=recon_id,
                )

            if grant is None:
                return _reject("require_takeover", "E_GRANT_DENIED", f"Unknown delegation grant {gid!r}")

            # 1. Immediate revocation & fencing stop new effects before anything else
            if (
                grant.revoked
                or gid in self._retired_grant_ids
                or self.revocation_fence.is_grant_revoked(gid)
                or (grant.plugin_id is not None and self.revocation_fence.is_plugin_disabled(grant.plugin_id))
                or (
                    grant.installation_id is not None
                    and grant.generation < self.revocation_fence.min_allowed_generation(grant.installation_id)
                )
            ):
                return _reject(
                    "denied_revoked",
                    "E_GRANT_REVOKED",
                    "Delegation grant has been revoked; new effects stopped immediately",
                    stopped=True,
                )

            # 2. UNKNOWN side effects trigger reconciliation & takeover (never blindly continue)
            existing_recon = self._delegation_unknown_effects.get(gid, [])
            fence_recon = self.revocation_fence.reconciliation_records(grant_id=gid)
            if str(effect_status).upper() == "UNKNOWN" or existing_recon or fence_recon:
                recon_id = existing_recon[-1] if existing_recon else (
                    fence_recon[-1].record_id if fence_recon else f"recon-{uuid.uuid4().hex[:16]}"
                )
                if str(effect_status).upper() == "UNKNOWN" and recon_id not in existing_recon:
                    existing_recon.append(recon_id)
                return _reject(
                    "require_reconciliation",
                    "UNKNOWN_SIDE_EFFECT",
                    "UNKNOWN remote effect requires MGRS reconciliation and user takeover",
                    reconcile=True,
                    recon_id=recon_id,
                )

            # 3. External auth prompts (OAuth, Passkey, MFA, Password, CAPTCHA) require takeover
            if external_auth_prompt or (isinstance(auth_prompt_kind, str) and auth_prompt_kind.strip()):
                kind = auth_prompt_kind.strip() if isinstance(auth_prompt_kind, str) and auth_prompt_kind.strip() else "external_auth"
                return _reject(
                    "require_takeover",
                    "EXTERNAL_AUTH_PROMPT",
                    f"External auth prompt ({kind}) requires MGRS user takeover",
                )

            # 4. Expiry boundary
            expires_dt = datetime.fromisoformat(grant.expires_at.replace("Z", "+00:00"))
            if now_dt >= expires_dt:
                return _reject("require_takeover", "BOUNDARY_EXPIRED", "Continuous delegation grant has expired")

            # 5. Principal / Profile / Account / Task / ABA generation boundaries
            if current_hi.principal != grant.host_identity.principal:
                return _reject("require_takeover", "BOUNDARY_PRINCIPAL", "Cross-principal boundary crossed")
            if current_hi.profile != grant.host_identity.profile:
                return _reject("require_takeover", "BOUNDARY_PROFILE", "Cross-profile boundary crossed")
            if account != grant.host_identity.account or current_hi.account != grant.host_identity.account:
                return _reject("require_takeover", "BOUNDARY_ACCOUNT", "Cross-account boundary crossed")
            effective_task = task_scope if task_scope is not None else current_hi.task_scope
            if effective_task != grant.host_identity.task_scope:
                return _reject("require_takeover", "BOUNDARY_TASK", "Cross-task boundary crossed")
            if current_hi.generation != grant.host_identity.generation:
                return _reject("require_takeover", "E_STALE_GENERATION", "Host identity generation changed")

            # 6. Site / origin boundary
            try:
                norm_site = normalize_origin(site or "")
            except PluginContractError:
                return _reject("require_takeover", "BOUNDARY_SITE", "Invalid or unauthorized target site")
            if norm_site not in grant.allowed_sites:
                return _reject("require_takeover", "BOUNDARY_SITE", f"Target site {norm_site!r} is outside grant")

            # 7. Action boundary
            if not isinstance(action, str) or action not in grant.allowed_actions:
                return _reject("require_takeover", "BOUNDARY_ACTION", f"Action {action!r} is outside grant")

            # 8. Budget boundary
            if not isinstance(cost, (int, float)) or type(cost) is bool or not math.isfinite(cost) or cost <= 0:
                return _reject("require_takeover", "BOUNDARY_BUDGET", "Step cost must be positive finite number")
            if used + float(cost) > grant.max_budget + 1e-12:
                return _reject("require_takeover", "BOUNDARY_BUDGET", "Delegation budget exhausted")

            # Inside active grant boundaries: proceed continuously without per-step confirmation
            if consume_budget:
                used += float(cost)
                steps += 1
                self._delegation_budget_used[gid] = used
                self._delegation_steps_used[gid] = steps
            return DelegationDecision(
                decision="allow_continuous",
                proceed_without_confirmation=True,
                requires_takeover=False,
                requires_reconciliation=False,
                stopped=False,
                reason_code="OK_CONTINUOUS",
                reason="Step is within active continuous delegation grant",
                grant_id=gid,
                remaining_budget=max(0.0, grant.max_budget - used),
                steps_used=steps,
            )

    # ------------------------------------------------------------------
    # Core HostAuthority & native_mcp_authority compatibility bridge
    # ------------------------------------------------------------------

    def require_core_tool(self, host_ref: str, tool_name: str) -> HostIdentityRef:
        """Delegate directly to Core HostAuthority.require_tool without modifying CAPABILITIES."""
        self.assert_core_capabilities_untouched()
        try:
            core_id = self.core_authority.require_tool(host_ref, tool_name)
        except AuthorityDenied as exc:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Core tool {tool_name!r} denied by HostAuthority",
                details={"core_reason": str(exc)},
            ) from exc
        hi_ref = HostIdentityRef.from_core_host_identity(core_id)
        with self._lock:
            self._observe_host_identity_locked(hi_ref)
        return hi_ref

    @staticmethod
    def require_native_mcp_pair(server: str, tool: str, *, expected_ref: str | None = None) -> str:
        """Delegate to deploy.mimi_cli.native_mcp_authority raw-pair gate."""
        try:
            return native_mcp.require(server, tool, expected=expected_ref)
        except AuthorityDenied as exc:
            code = "E_GRANT_REVOKED" if "disabled" in str(exc) or "retired" in str(exc) else "E_GRANT_DENIED"
            raise PluginContractError(
                code,
                f"Native MCP authority denied raw pair ({server!r}, {tool!r})",
                details={"native_reason": str(exc)},
            ) from exc

    # ------------------------------------------------------------------
    # Restart non-resurrection persistence hooks
    # ------------------------------------------------------------------

    def export_fence_state(self) -> dict:
        """Export monotonic watermarks & retired grant IDs so restarts cannot resurrect old grants."""
        with self._lock:
            return {
                "host_gen_high_water": {
                    "|".join(k): v for k, v in self._host_gen_high_water.items()
                },
                "retired_grant_ids": sorted(self._retired_grant_ids),
                "retired_grant_refs": sorted(self._retired_grant_refs),
                "installations": {
                    iid: {
                        "installation_id": rec.installation_id,
                        "plugin_id": rec.plugin_id,
                        "version": rec.version,
                        "generation": rec.generation,
                        "enabled": False,  # Never auto-resurrect enabled state from snapshot alone
                    }
                    for iid, rec in self._installations.items()
                },
                "revocation_fence": self.revocation_fence.export_fence_state(),
            }

    def restore_fence_state(self, snapshot: dict) -> None:
        """Restore monotonic watermarks & retired grants after host restart."""
        with self._lock:
            for key_str, gen in (snapshot.get("host_gen_high_water") or {}).items():
                parts = tuple(key_str.split("|"))
                if len(parts) == 4:
                    prev = self._host_gen_high_water.get(parts, 0)
                    self._host_gen_high_water[parts] = max(prev, int(gen))
            self._retired_grant_ids.update(snapshot.get("retired_grant_ids") or ())
            self._retired_grant_refs.update(snapshot.get("retired_grant_refs") or ())
            for iid, rec in (snapshot.get("installations") or {}).items():
                existing = self._installations.get(iid)
                gen = int(rec["generation"])
                if existing is None or gen > existing.generation:
                    self._installations[iid] = InstallationRecord(
                        installation_id=rec["installation_id"],
                        plugin_id=rec["plugin_id"],
                        version=rec["version"],
                        generation=gen,
                        enabled=False,
                    )
                    self._plugin_to_installation[rec["plugin_id"]] = iid
        if "revocation_fence" in snapshot:
            self.revocation_fence.restore_fence_state(snapshot["revocation_fence"])
