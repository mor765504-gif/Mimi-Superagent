"""Lifecycle state machines, InstallPlan, ApplyResult, and Readiness contracts.

Strictly separates:
- Persistent Package State: absent | staged | installed_disabled | removing
- Observed Connection/Runtime State: stopped | starting | auth_required | ready | degraded | stopping | failed | unknown
- Projection Flags: incompatible, revoked

READY strictly requires: compatible installed version + enabled + current active grant
+ healthy observed probe + callable registered capabilities (NEVER metadata alone).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import re
from types import MappingProxyType

from .errors import (
    CONTRACT_VERSION,
    PluginContractError,
    check_json_value,
    freeze_value,
    require_bool,
    require_cond,
    require_int,
    require_iso_timestamp,
    require_mapping,
    require_nonblank_str,
    thaw_value,
    validate_error_envelope,
)
from .manifest import (
    SUPPORTED_GRANT_SCOPES,
    SUPPORTED_SOURCE_KINDS,
    SourceRef,
    validate_plugin_id,
    validate_semver,
)

PACKAGE_STATES = frozenset(("absent", "staged", "installed_disabled", "removing"))
RUNTIME_STATES = frozenset((
    "stopped", "starting", "auth_required", "ready",
    "degraded", "stopping", "failed", "unknown",
))
PROJECTION_FLAGS = frozenset(("incompatible", "revoked"))
OPERATION_KINDS = frozenset(("install", "update", "remove"))

PACKAGE_TRANSITIONS = MappingProxyType({
    "absent": frozenset(("staged",)),
    "staged": frozenset(("installed_disabled", "absent")),
    "installed_disabled": frozenset(("staged", "removing", "installed_disabled")),
    "removing": frozenset(("absent", "installed_disabled")),
})

RUNTIME_TRANSITIONS = MappingProxyType({
    "stopped": frozenset(("starting", "auth_required", "unknown")),
    "starting": frozenset(("ready", "auth_required", "degraded", "failed", "stopping", "stopped", "unknown")),
    "auth_required": frozenset(("starting", "stopping", "stopped", "failed", "unknown")),
    "ready": frozenset(("degraded", "auth_required", "stopping", "failed", "unknown")),
    "degraded": frozenset(("ready", "auth_required", "stopping", "failed", "unknown")),
    "stopping": frozenset(("stopped", "failed", "unknown")),
    "failed": frozenset(("starting", "stopping", "stopped", "unknown")),
    "unknown": frozenset(("stopped", "starting", "auth_required", "ready", "degraded", "stopping", "failed")),
})

IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
PLAN_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def validate_package_transition(current_state: str, target_state: str) -> bool:
    if current_state not in PACKAGE_STATES:
        raise PluginContractError("E_BAD_MANIFEST", f"Unknown package state {current_state!r}", path="$.current_state")
    if target_state not in PACKAGE_STATES:
        raise PluginContractError("E_BAD_MANIFEST", f"Unknown package state {target_state!r}", path="$.target_state")
    if target_state not in PACKAGE_TRANSITIONS[current_state]:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"Illegal package transition {current_state!r} -> {target_state!r}",
            path="$.target_state",
        )
    return True


def validate_runtime_transition(current_state: str, target_state: str) -> bool:
    if current_state not in RUNTIME_STATES:
        raise PluginContractError("E_BAD_MANIFEST", f"Unknown runtime state {current_state!r}", path="$.current_state")
    if target_state not in RUNTIME_STATES:
        raise PluginContractError("E_BAD_MANIFEST", f"Unknown runtime state {target_state!r}", path="$.target_state")
    if target_state not in RUNTIME_TRANSITIONS[current_state]:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"Illegal runtime transition {current_state!r} -> {target_state!r}",
            path="$.target_state",
        )
    return True


@dataclass(frozen=True)
class ReadinessEvidence:
    package_state: str
    enabled: bool
    compatible: bool
    active_grant: bool
    healthy_probe: bool
    callable_capabilities: tuple[str, ...]
    probe_observed_at: str | None = None
    projection_flags: tuple[str, ...] = ()
    metadata_only: bool = False

    def __post_init__(self):
        if isinstance(self.callable_capabilities, list):
            object.__setattr__(self, "callable_capabilities", tuple(self.callable_capabilities))
        if isinstance(self.projection_flags, list):
            object.__setattr__(self, "projection_flags", tuple(self.projection_flags))
        self.validate()

    def validate(self, path: str = "$.readiness_evidence") -> None:
        require_cond(
            isinstance(self.package_state, str) and self.package_state in PACKAGE_STATES,
            "E_BAD_MANIFEST",
            f"Unknown package_state {self.package_state!r}",
            path=f"{path}.package_state",
        )
        require_bool(self.enabled, f"{path}.enabled")
        require_bool(self.compatible, f"{path}.compatible")
        require_bool(self.active_grant, f"{path}.active_grant")
        require_bool(self.healthy_probe, f"{path}.healthy_probe")
        require_bool(self.metadata_only, f"{path}.metadata_only")
        require_cond(
            isinstance(self.callable_capabilities, tuple),
            "E_BAD_MANIFEST",
            "callable_capabilities must be an array",
            path=f"{path}.callable_capabilities",
        )
        for idx, cap in enumerate(self.callable_capabilities):
            require_nonblank_str(cap, f"{path}.callable_capabilities[{idx}]", max_len=128)
        if self.probe_observed_at is not None:
            require_iso_timestamp(self.probe_observed_at, f"{path}.probe_observed_at")
        require_cond(
            isinstance(self.projection_flags, tuple),
            "E_BAD_MANIFEST",
            "projection_flags must be an array",
            path=f"{path}.projection_flags",
        )
        for idx, flag in enumerate(self.projection_flags):
            require_cond(
                isinstance(flag, str) and flag in PROJECTION_FLAGS,
                "E_BAD_MANIFEST",
                f"Unknown projection flag {flag!r}",
                path=f"{path}.projection_flags[{idx}]",
            )

    @classmethod
    def from_dict(cls, payload, path: str = "$.readiness_evidence") -> "ReadinessEvidence":
        obj = require_mapping(payload, path)
        allowed = {
            "package_state", "enabled", "compatible", "active_grant",
            "healthy_probe", "callable_capabilities", "probe_observed_at",
            "projection_flags", "metadata_only",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown ReadinessEvidence fields: {sorted(unknown)}", path=path)
        return cls(
            package_state=obj.get("package_state"),
            enabled=obj.get("enabled"),
            compatible=obj.get("compatible"),
            active_grant=obj.get("active_grant"),
            healthy_probe=obj.get("healthy_probe"),
            callable_capabilities=tuple(obj.get("callable_capabilities", ()))
            if isinstance(obj.get("callable_capabilities", ()), (list, tuple))
            else obj.get("callable_capabilities"),
            probe_observed_at=obj.get("probe_observed_at"),
            projection_flags=tuple(obj.get("projection_flags", ()))
            if isinstance(obj.get("projection_flags", ()), (list, tuple))
            else obj.get("projection_flags"),
            metadata_only=obj.get("metadata_only", False),
        )

    def to_dict(self) -> dict:
        out = {
            "package_state": self.package_state,
            "enabled": self.enabled,
            "compatible": self.compatible,
            "active_grant": self.active_grant,
            "healthy_probe": self.healthy_probe,
            "callable_capabilities": list(self.callable_capabilities),
            "projection_flags": list(self.projection_flags),
            "metadata_only": self.metadata_only,
        }
        if self.probe_observed_at is not None:
            out["probe_observed_at"] = self.probe_observed_at
        return out


def evaluate_readiness(evidence: ReadinessEvidence) -> tuple[bool, str | None]:
    """Return (is_ready, refusal_code_or_none). READY is never inferred from metadata alone."""
    if not isinstance(evidence, ReadinessEvidence):
        raise PluginContractError("E_BAD_MANIFEST", "evidence must be ReadinessEvidence")
    if evidence.metadata_only:
        return (False, "E_HEALTH_FAILED")
    if evidence.package_state != "installed_disabled":
        return (False, "E_NOT_INSTALLED")
    if not evidence.enabled:
        return (False, "E_GRANT_DENIED")
    if "incompatible" in evidence.projection_flags or not evidence.compatible:
        return (False, "E_UNSUPPORTED")
    if "revoked" in evidence.projection_flags:
        return (False, "E_GRANT_REVOKED")
    if not evidence.active_grant:
        return (False, "E_GRANT_DENIED")
    if not evidence.healthy_probe or not evidence.probe_observed_at:
        return (False, "E_HEALTH_FAILED")
    if len(evidence.callable_capabilities) == 0:
        return (False, "E_HEALTH_FAILED")
    return (True, None)


def assert_runtime_state_consistent(runtime_state: str, evidence: ReadinessEvidence) -> None:
    if runtime_state not in RUNTIME_STATES:
        raise PluginContractError("E_BAD_MANIFEST", f"Unknown runtime_state {runtime_state!r}", path="$.runtime_state")
    if runtime_state == "ready":
        ok, err_code = evaluate_readiness(evidence)
        if not ok:
            raise PluginContractError(
                err_code or "E_HEALTH_FAILED",
                "Runtime state cannot be READY without compatible installed version, active grant, healthy probe, and callable capabilities",
                path="$.runtime_state",
            )


def compute_plan_digest(
    *,
    operation: str,
    plugin_id: str,
    target_version: str | None,
    source_kind: str | None,
    source_ref: SourceRef | None,
    idempotency_key: str,
    expected_generation: int,
    requires_build_script: bool,
    required_grants: tuple[str, ...],
) -> str:
    canonical = json.dumps(
        {
            "schema_version": CONTRACT_VERSION,
            "operation": operation,
            "plugin_id": plugin_id,
            "target_version": target_version,
            "source_kind": source_kind,
            "source_ref": source_ref.to_dict() if source_ref is not None else None,
            "idempotency_key": idempotency_key,
            "expected_generation": expected_generation,
            "requires_build_script": requires_build_script,
            "required_grants": list(required_grants),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class InstallPlan:
    schema_version: str
    plan_id: str
    operation: str
    plugin_id: str
    idempotency_key: str
    expected_generation: int
    requires_build_script: bool
    install_approved: bool
    build_script_approved: bool
    grant_approved: bool
    target_version: str | None = None
    source_kind: str | None = None
    source_ref: SourceRef | None = None
    required_grants: tuple[str, ...] = ()
    plan_digest: str | None = None

    def __post_init__(self):
        if isinstance(self.required_grants, list):
            object.__setattr__(self, "required_grants", tuple(self.required_grants))
        self.validate()
        computed = compute_plan_digest(
            operation=self.operation,
            plugin_id=self.plugin_id,
            target_version=self.target_version,
            source_kind=self.source_kind,
            source_ref=self.source_ref,
            idempotency_key=self.idempotency_key,
            expected_generation=self.expected_generation,
            requires_build_script=self.requires_build_script,
            required_grants=self.required_grants,
        )
        if self.plan_digest is None:
            object.__setattr__(self, "plan_digest", computed)
        elif self.plan_digest != computed:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "plan_digest does not match canonical plan fields",
                path="$.plan_digest",
            )

    def validate(self) -> None:
        require_cond(
            self.schema_version == CONTRACT_VERSION,
            "E_BAD_MANIFEST",
            f"schema_version must equal {CONTRACT_VERSION!r}",
            path="$.schema_version",
        )
        require_nonblank_str(self.plan_id, "$.plan_id", max_len=128)
        require_cond(
            isinstance(self.operation, str) and self.operation in OPERATION_KINDS,
            "E_BAD_MANIFEST",
            f"Unknown operation {self.operation!r}",
            path="$.operation",
        )
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        idem = require_nonblank_str(self.idempotency_key, "$.idempotency_key", max_len=128)
        require_cond(
            IDEMPOTENCY_KEY_RE.fullmatch(idem) is not None,
            "E_BAD_MANIFEST",
            "idempotency_key must match ^[A-Za-z0-9._:-]{8,128}$",
            path="$.idempotency_key",
        )
        require_int(self.expected_generation, "$.expected_generation", min_value=0)
        require_bool(self.requires_build_script, "$.requires_build_script")
        require_bool(self.install_approved, "$.install_approved")
        require_bool(self.build_script_approved, "$.build_script_approved")
        require_bool(self.grant_approved, "$.grant_approved")
        require_cond(
            isinstance(self.required_grants, tuple),
            "E_BAD_MANIFEST",
            "required_grants must be an array",
            path="$.required_grants",
        )
        for idx, scope in enumerate(self.required_grants):
            require_cond(
                isinstance(scope, str) and scope in SUPPORTED_GRANT_SCOPES,
                "E_UNSUPPORTED",
                f"Unsupported required_grant {scope!r}",
                path=f"$.required_grants[{idx}]",
            )
        if self.operation in ("install", "update"):
            require_cond(self.target_version is not None, "E_BAD_MANIFEST", "target_version required for install/update", path="$.target_version")
            validate_semver(self.target_version, "$.target_version")
            require_cond(
                isinstance(self.source_kind, str) and self.source_kind in SUPPORTED_SOURCE_KINDS,
                "E_UNSUPPORTED",
                f"Unsupported source_kind {self.source_kind!r}",
                path="$.source_kind",
            )
            require_cond(isinstance(self.source_ref, SourceRef), "E_BAD_MANIFEST", "source_ref required for install/update", path="$.source_ref")
            self.source_ref.validate("$.source_ref")
            require_cond(
                self.source_ref.kind == self.source_kind,
                "E_BAD_MANIFEST",
                "source_ref.kind must match source_kind",
                path="$.source_ref.kind",
            )
            if self.operation == "update":
                require_cond(
                    self.expected_generation >= 1,
                    "E_STALE_GENERATION",
                    "update requires expected_generation >= 1",
                    path="$.expected_generation",
                )
        elif self.operation == "remove":
            require_cond(
                self.expected_generation >= 1,
                "E_STALE_GENERATION",
                "remove requires expected_generation >= 1",
                path="$.expected_generation",
            )
            require_cond(
                not self.requires_build_script,
                "E_BAD_MANIFEST",
                "remove operation cannot require build scripts",
                path="$.requires_build_script",
            )
        if self.plan_digest is not None:
            dig = require_nonblank_str(self.plan_digest, "$.plan_digest", max_len=128)
            require_cond(PLAN_DIGEST_RE.fullmatch(dig) is not None, "E_BAD_MANIFEST", "Invalid plan_digest format", path="$.plan_digest")

    @classmethod
    def from_dict(cls, payload) -> "InstallPlan":
        obj = require_mapping(payload, "$")
        check_json_value(obj, "$")
        allowed = {
            "schema_version", "plan_id", "operation", "plugin_id", "target_version",
            "source_kind", "source_ref", "idempotency_key", "expected_generation",
            "requires_build_script", "required_grants",
            "install_approved", "build_script_approved", "grant_approved", "plan_digest",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown InstallPlan fields: {sorted(unknown)}", path="$")
        raw_src = obj.get("source_ref")
        src = SourceRef.from_dict(raw_src, "$.source_ref") if raw_src is not None else None
        raw_grants = obj.get("required_grants", ())
        require_cond(isinstance(raw_grants, (list, tuple)), "E_BAD_MANIFEST", "required_grants must be an array", path="$.required_grants")
        return cls(
            schema_version=obj.get("schema_version"),
            plan_id=obj.get("plan_id"),
            operation=obj.get("operation"),
            plugin_id=obj.get("plugin_id"),
            target_version=obj.get("target_version"),
            source_kind=obj.get("source_kind"),
            source_ref=src,
            idempotency_key=obj.get("idempotency_key"),
            expected_generation=obj.get("expected_generation"),
            requires_build_script=obj.get("requires_build_script"),
            required_grants=tuple(raw_grants),
            install_approved=obj.get("install_approved"),
            build_script_approved=obj.get("build_script_approved"),
            grant_approved=obj.get("grant_approved"),
            plan_digest=obj.get("plan_digest"),
        )

    def to_dict(self) -> dict:
        out = {
            "schema_version": self.schema_version,
            "plan_id": self.plan_id,
            "operation": self.operation,
            "plugin_id": self.plugin_id,
            "idempotency_key": self.idempotency_key,
            "expected_generation": self.expected_generation,
            "requires_build_script": self.requires_build_script,
            "required_grants": list(self.required_grants),
            "install_approved": self.install_approved,
            "build_script_approved": self.build_script_approved,
            "grant_approved": self.grant_approved,
            "plan_digest": self.plan_digest,
        }
        if self.target_version is not None:
            out["target_version"] = self.target_version
        if self.source_kind is not None:
            out["source_kind"] = self.source_kind
        if self.source_ref is not None:
            out["source_ref"] = self.source_ref.to_dict()
        return out


def validate_plan_for_apply(plan: InstallPlan, *, current_generation: int) -> None:
    """Enforce generation fencing and separate install vs build-script approvals before apply."""
    require_cond(isinstance(plan, InstallPlan), "E_BAD_MANIFEST", "plan must be an InstallPlan")
    require_int(current_generation, "$.current_generation", min_value=0)
    if plan.expected_generation != current_generation:
        raise PluginContractError(
            "E_STALE_GENERATION",
            f"Expected generation {plan.expected_generation} does not match current generation {current_generation}",
            path="$.expected_generation",
        )
    if not plan.install_approved:
        raise PluginContractError(
            "E_GRANT_DENIED",
            "Explicit install_approved=true is required to apply package operation",
            path="$.install_approved",
        )
    if plan.requires_build_script and not plan.build_script_approved:
        raise PluginContractError(
            "E_GRANT_DENIED",
            "Separate build_script_approved=true is required when package requires build scripts",
            path="$.build_script_approved",
        )


def validate_activation_approval(plan: InstallPlan) -> None:
    """Enabling or activating a plugin requires explicit grant_approved distinct from install_approved."""
    require_cond(isinstance(plan, InstallPlan), "E_BAD_MANIFEST", "plan must be an InstallPlan")
    if not plan.grant_approved:
        raise PluginContractError(
            "E_GRANT_DENIED",
            "Separate grant_approved=true is required before enabling or activating plugin",
            path="$.grant_approved",
        )


@dataclass(frozen=True)
class ApplyResult:
    schema_version: str
    plan_id: str
    operation: str
    plugin_id: str
    idempotency_key: str
    applied: bool
    previous_generation: int
    new_generation: int
    package_state: str
    runtime_state: str
    reconciled_at: str
    projection_flags: tuple[str, ...] = ()
    active_version: str | None = None
    rollback_version: str | None = None
    error: Mapping | None = None

    def __post_init__(self):
        if isinstance(self.projection_flags, list):
            object.__setattr__(self, "projection_flags", tuple(self.projection_flags))
        if self.error is not None:
            object.__setattr__(self, "error", freeze_value(validate_error_envelope(self.error)))
        self.validate()

    def validate(self) -> None:
        require_cond(
            self.schema_version == CONTRACT_VERSION,
            "E_BAD_MANIFEST",
            f"schema_version must equal {CONTRACT_VERSION!r}",
            path="$.schema_version",
        )
        require_nonblank_str(self.plan_id, "$.plan_id", max_len=128)
        require_cond(
            isinstance(self.operation, str) and self.operation in OPERATION_KINDS,
            "E_BAD_MANIFEST",
            f"Unknown operation {self.operation!r}",
            path="$.operation",
        )
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        idem = require_nonblank_str(self.idempotency_key, "$.idempotency_key", max_len=128)
        require_cond(IDEMPOTENCY_KEY_RE.fullmatch(idem) is not None, "E_BAD_MANIFEST", "Invalid idempotency_key", path="$.idempotency_key")
        require_bool(self.applied, "$.applied")
        require_int(self.previous_generation, "$.previous_generation", min_value=0)
        require_int(self.new_generation, "$.new_generation", min_value=0)
        if self.applied:
            require_cond(
                self.new_generation == self.previous_generation + 1,
                "E_STALE_GENERATION",
                "Applied result must advance generation by exactly 1",
                path="$.new_generation",
            )
            require_cond(self.error is None, "E_BAD_MANIFEST", "Applied result must not carry an error envelope", path="$.error")
        else:
            require_cond(
                self.new_generation == self.previous_generation,
                "E_STALE_GENERATION",
                "Unapplied result must preserve previous_generation",
                path="$.new_generation",
            )
            require_cond(self.error is not None, "E_BAD_MANIFEST", "Unapplied result must carry a sanitized error envelope", path="$.error")
        require_cond(
            isinstance(self.package_state, str) and self.package_state in PACKAGE_STATES,
            "E_BAD_MANIFEST",
            f"Unknown package_state {self.package_state!r}",
            path="$.package_state",
        )
        require_cond(
            isinstance(self.runtime_state, str) and self.runtime_state in RUNTIME_STATES,
            "E_BAD_MANIFEST",
            f"Unknown runtime_state {self.runtime_state!r}",
            path="$.runtime_state",
        )
        if self.applied and self.operation == "install":
            require_cond(
                self.package_state == "installed_disabled",
                "E_BAD_MANIFEST",
                "Freshly installed plugin must commit in installed_disabled package state",
                path="$.package_state",
            )
            require_cond(
                self.runtime_state == "stopped",
                "E_BAD_MANIFEST",
                "Freshly installed plugin must remain stopped until explicitly granted and activated",
                path="$.runtime_state",
            )
        require_iso_timestamp(self.reconciled_at, "$.reconciled_at")
        require_cond(isinstance(self.projection_flags, tuple), "E_BAD_MANIFEST", "projection_flags must be an array", path="$.projection_flags")
        for idx, flag in enumerate(self.projection_flags):
            require_cond(isinstance(flag, str) and flag in PROJECTION_FLAGS, "E_BAD_MANIFEST", f"Unknown projection flag {flag!r}", path=f"$.projection_flags[{idx}]")
        if self.active_version is not None:
            validate_semver(self.active_version, "$.active_version")
        if self.rollback_version is not None:
            validate_semver(self.rollback_version, "$.rollback_version")

    @classmethod
    def from_dict(cls, payload) -> "ApplyResult":
        obj = require_mapping(payload, "$")
        check_json_value(obj, "$")
        allowed = {
            "schema_version", "plan_id", "operation", "plugin_id", "idempotency_key",
            "applied", "previous_generation", "new_generation", "package_state",
            "runtime_state", "projection_flags", "active_version", "rollback_version",
            "error", "reconciled_at",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown ApplyResult fields: {sorted(unknown)}", path="$")
        raw_flags = obj.get("projection_flags", ())
        require_cond(isinstance(raw_flags, (list, tuple)), "E_BAD_MANIFEST", "projection_flags must be an array", path="$.projection_flags")
        return cls(
            schema_version=obj.get("schema_version"),
            plan_id=obj.get("plan_id"),
            operation=obj.get("operation"),
            plugin_id=obj.get("plugin_id"),
            idempotency_key=obj.get("idempotency_key"),
            applied=obj.get("applied"),
            previous_generation=obj.get("previous_generation"),
            new_generation=obj.get("new_generation"),
            package_state=obj.get("package_state"),
            runtime_state=obj.get("runtime_state"),
            projection_flags=tuple(raw_flags),
            active_version=obj.get("active_version"),
            rollback_version=obj.get("rollback_version"),
            error=obj.get("error"),
            reconciled_at=obj.get("reconciled_at"),
        )

    def to_dict(self) -> dict:
        out = {
            "schema_version": self.schema_version,
            "plan_id": self.plan_id,
            "operation": self.operation,
            "plugin_id": self.plugin_id,
            "idempotency_key": self.idempotency_key,
            "applied": self.applied,
            "previous_generation": self.previous_generation,
            "new_generation": self.new_generation,
            "package_state": self.package_state,
            "runtime_state": self.runtime_state,
            "projection_flags": list(self.projection_flags),
            "reconciled_at": self.reconciled_at,
        }
        if self.active_version is not None:
            out["active_version"] = self.active_version
        if self.rollback_version is not None:
            out["rollback_version"] = self.rollback_version
        if self.error is not None:
            out["error"] = thaw_value(self.error)
        return out
