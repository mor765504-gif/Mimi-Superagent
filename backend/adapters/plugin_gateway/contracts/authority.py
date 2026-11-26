"""Authority and invocation scope contracts mapping strictly onto Mimi HostIdentity.

- Maps strictly onto Mimi `HostIdentity(principal, profile, account, task_scope, generation)`
  plus `(installation_id, version, generation, raw_provider_id, raw_server_id, raw_tool_name)`.
- Reuses `HOST_BINDING_FIELDS` and `strip_model_supplied_bindings` from
  `adapters/capability_contracts/models.py`.
- Display aliases NEVER carry authority or participate in grant matching.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sys

from adapters.capability_contracts.models import (
    ContractError as CapabilityContractError,
    HOST_BINDING_FIELDS,
    strip_model_supplied_bindings,
)

from .errors import (
    FORBIDDEN_PROTO_KEYS,
    PluginContractError,
    check_json_value,
    require_bool,
    require_cond,
    require_int,
    require_iso_timestamp,
    require_mapping,
    require_nonblank_str,
)
from .manifest import (
    RAW_CAPABILITY_NAME_RE,
    SUPPORTED_GRANT_SCOPES,
    validate_plugin_id,
    validate_semver,
)


def _load_core_host_identity():
    try:
        from assisthub_core.tools.authority import HostIdentity
        return HostIdentity
    except ImportError:
        core_dir = Path(__file__).resolve().parents[3] / "core"
        if (core_dir / "assisthub_core" / "tools" / "authority.py").is_file():
            core_str = str(core_dir)
            if core_str not in sys.path:
                sys.path.append(core_str)
            try:
                from assisthub_core.tools.authority import HostIdentity
                return HostIdentity
            except ImportError:
                return None
        return None


CoreHostIdentity = _load_core_host_identity()

PLUGIN_HOST_BINDING_FIELDS = frozenset(HOST_BINDING_FIELDS) | frozenset((
    "binding_ref",
    "profile",
    "role",
    "_meta",
    "principal",
    "account",
    "task_scope",
    "generation",
    "installation_id",
    "session_token",
    "host_identity",
    "raw_provider_id",
    "raw_server_id",
    "raw_tool_name",
    "grant_id",
    "plugin_version",
))


def strip_plugin_model_bindings(payload):
    """Strip Mimi capability/v1 HOST_BINDING_FIELDS and plugin host-owned fields recursively.

    Runs on untrusted model JSON BEFORE host bindings are attached.
    """
    check_json_value(payload, "$", code="E_BAD_MANIFEST")
    try:
        stripped = strip_model_supplied_bindings(payload)
    except CapabilityContractError as exc:
        raise PluginContractError("E_BAD_MANIFEST", str(exc), path="$") from exc

    def _strip_extra(node):
        if isinstance(node, Mapping):
            return {
                k: _strip_extra(v)
                for k, v in node.items()
                if k not in PLUGIN_HOST_BINDING_FIELDS and k not in FORBIDDEN_PROTO_KEYS
            }
        if isinstance(node, (list, tuple)):
            return [_strip_extra(item) for item in node]
        return node

    return _strip_extra(stripped)


def assert_no_model_authority_claims(raw_args, path: str = "$.arguments") -> None:
    """Fail closed if model-supplied tool arguments attempt to supply host authority fields."""
    check_json_value(raw_args, path, code="E_BAD_MANIFEST")
    if isinstance(raw_args, Mapping):
        for k, v in raw_args.items():
            if k in PLUGIN_HOST_BINDING_FIELDS:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Model arguments must not carry host binding field {k!r}",
                    path=f"{path}.{k}",
                )
            assert_no_model_authority_claims(v, f"{path}.{k}")
    elif isinstance(raw_args, (list, tuple)):
        for idx, item in enumerate(raw_args):
            assert_no_model_authority_claims(item, f"{path}[{idx}]")


@dataclass(frozen=True)
class HostIdentityRef:
    principal: str
    profile: str
    account: str
    task_scope: str
    generation: int

    def __post_init__(self):
        self.validate()

    def validate(self, path: str = "$.host_identity") -> None:
        require_nonblank_str(self.principal, f"{path}.principal", max_len=256)
        require_nonblank_str(self.profile, f"{path}.profile", max_len=128)
        require_nonblank_str(self.account, f"{path}.account", max_len=256)
        require_nonblank_str(self.task_scope, f"{path}.task_scope", max_len=256)
        require_int(self.generation, f"{path}.generation", min_value=1)

    def to_core_host_identity(self):
        if CoreHostIdentity is None:
            raise PluginContractError("E_UNSUPPORTED", "Core HostIdentity is not importable in this runtime")
        return CoreHostIdentity(
            principal=self.principal,
            profile=self.profile,
            account=self.account,
            task_scope=self.task_scope,
            generation=self.generation,
        )

    @classmethod
    def from_core_host_identity(cls, identity) -> "HostIdentityRef":
        if CoreHostIdentity is not None and isinstance(identity, CoreHostIdentity):
            return cls(
                principal=identity.principal,
                profile=identity.profile,
                account=identity.account,
                task_scope=identity.task_scope,
                generation=identity.generation,
            )
        raise PluginContractError("E_BAD_MANIFEST", "Expected Mimi Core HostIdentity")

    @classmethod
    def from_dict(cls, payload, path: str = "$.host_identity") -> "HostIdentityRef":
        obj = require_mapping(payload, path)
        expected = {"principal", "profile", "account", "task_scope", "generation"}
        if set(obj.keys()) != expected:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"HostIdentity fields mismatch: {sorted(set(obj.keys()) ^ expected)}",
                path=path,
            )
        return cls(
            principal=obj["principal"],
            profile=obj["profile"],
            account=obj["account"],
            task_scope=obj["task_scope"],
            generation=obj["generation"],
        )

    def to_dict(self) -> dict:
        return {
            "principal": self.principal,
            "profile": self.profile,
            "account": self.account,
            "task_scope": self.task_scope,
            "generation": self.generation,
        }


def _validate_raw_id(value: str, path: str) -> str:
    text_val = require_nonblank_str(value, path, max_len=128)
    require_cond(
        RAW_CAPABILITY_NAME_RE.fullmatch(text_val) is not None,
        "E_BAD_MANIFEST",
        "Raw identity component must be a valid identifier",
        path=path,
    )
    return text_val


@dataclass(frozen=True)
class PluginCapabilityBinding:
    """Authoritative invocation binding; display_alias is informational and NEVER carries authority."""

    host_identity: HostIdentityRef
    installation_id: str
    plugin_id: str
    version: str
    generation: int
    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    display_alias: str | None = None

    def __post_init__(self):
        self.validate()

    def validate(self, path: str = "$") -> None:
        require_cond(
            isinstance(self.host_identity, HostIdentityRef),
            "E_BAD_MANIFEST",
            "host_identity must be HostIdentityRef",
            path=f"{path}.host_identity",
        )
        self.host_identity.validate(f"{path}.host_identity")
        require_nonblank_str(self.installation_id, f"{path}.installation_id", max_len=128)
        validate_plugin_id(self.plugin_id, f"{path}.plugin_id")
        validate_semver(self.version, f"{path}.version")
        require_int(self.generation, f"{path}.generation", min_value=1)
        _validate_raw_id(self.raw_provider_id, f"{path}.raw_provider_id")
        _validate_raw_id(self.raw_server_id, f"{path}.raw_server_id")
        _validate_raw_id(self.raw_tool_name, f"{path}.raw_tool_name")
        if self.display_alias is not None:
            require_nonblank_str(self.display_alias, f"{path}.display_alias", max_len=128)

    def authority_key(self) -> tuple:
        """Canonical identity tuple used for authorization and deduplication (excludes display_alias)."""
        hi = self.host_identity
        return (
            hi.principal,
            hi.profile,
            hi.account,
            hi.task_scope,
            hi.generation,
            self.installation_id,
            self.plugin_id,
            self.version,
            self.generation,
            self.raw_provider_id,
            self.raw_server_id,
            self.raw_tool_name,
        )

    @classmethod
    def from_dict(cls, payload, path: str = "$") -> "PluginCapabilityBinding":
        obj = require_mapping(payload, path)
        check_json_value(obj, path)
        allowed = {
            "host_identity", "installation_id", "plugin_id", "version", "generation",
            "raw_provider_id", "raw_server_id", "raw_tool_name", "display_alias",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown binding fields: {sorted(unknown)}", path=path)
        return cls(
            host_identity=HostIdentityRef.from_dict(obj.get("host_identity"), f"{path}.host_identity"),
            installation_id=obj.get("installation_id"),
            plugin_id=obj.get("plugin_id"),
            version=obj.get("version"),
            generation=obj.get("generation"),
            raw_provider_id=obj.get("raw_provider_id"),
            raw_server_id=obj.get("raw_server_id"),
            raw_tool_name=obj.get("raw_tool_name"),
            display_alias=obj.get("display_alias"),
        )

    def to_dict(self) -> dict:
        out = {
            "host_identity": self.host_identity.to_dict(),
            "installation_id": self.installation_id,
            "plugin_id": self.plugin_id,
            "version": self.version,
            "generation": self.generation,
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
        }
        if self.display_alias is not None:
            out["display_alias"] = self.display_alias
        return out


@dataclass(frozen=True)
class CapabilityGrant:
    grant_id: str
    host_identity: HostIdentityRef
    installation_id: str
    plugin_id: str
    version: str
    generation: int
    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    scopes: tuple[str, ...]
    issued_at: str
    expires_at: str
    revoked: bool = False

    def __post_init__(self):
        if isinstance(self.scopes, list):
            object.__setattr__(self, "scopes", tuple(self.scopes))
        self.validate()

    def validate(self, path: str = "$") -> None:
        require_nonblank_str(self.grant_id, f"{path}.grant_id", max_len=128)
        require_cond(isinstance(self.host_identity, HostIdentityRef), "E_BAD_MANIFEST", "host_identity required", path=f"{path}.host_identity")
        self.host_identity.validate(f"{path}.host_identity")
        require_nonblank_str(self.installation_id, f"{path}.installation_id", max_len=128)
        validate_plugin_id(self.plugin_id, f"{path}.plugin_id")
        validate_semver(self.version, f"{path}.version")
        require_int(self.generation, f"{path}.generation", min_value=1)
        _validate_raw_id(self.raw_provider_id, f"{path}.raw_provider_id")
        _validate_raw_id(self.raw_server_id, f"{path}.raw_server_id")
        _validate_raw_id(self.raw_tool_name, f"{path}.raw_tool_name")
        require_cond(isinstance(self.scopes, tuple) and len(self.scopes) > 0, "E_BAD_MANIFEST", "scopes must be non-empty", path=f"{path}.scopes")
        for idx, scope in enumerate(self.scopes):
            require_cond(isinstance(scope, str) and scope in SUPPORTED_GRANT_SCOPES, "E_UNSUPPORTED", f"Unsupported scope {scope!r}", path=f"{path}.scopes[{idx}]")
        issued = datetime.fromisoformat(require_iso_timestamp(self.issued_at, f"{path}.issued_at").replace("Z", "+00:00"))
        expires = datetime.fromisoformat(require_iso_timestamp(self.expires_at, f"{path}.expires_at").replace("Z", "+00:00"))
        require_cond(expires > issued, "E_BAD_MANIFEST", "expires_at must be after issued_at", path=f"{path}.expires_at")
        require_bool(self.revoked, f"{path}.revoked")

    def authority_key(self) -> tuple:
        hi = self.host_identity
        return (
            hi.principal,
            hi.profile,
            hi.account,
            hi.task_scope,
            hi.generation,
            self.installation_id,
            self.plugin_id,
            self.version,
            self.generation,
            self.raw_provider_id,
            self.raw_server_id,
            self.raw_tool_name,
        )

    @classmethod
    def from_dict(cls, payload, path: str = "$") -> "CapabilityGrant":
        obj = require_mapping(payload, path)
        check_json_value(obj, path)
        allowed = {
            "grant_id", "host_identity", "installation_id", "plugin_id", "version",
            "generation", "raw_provider_id", "raw_server_id", "raw_tool_name",
            "scopes", "issued_at", "expires_at", "revoked",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown grant fields: {sorted(unknown)}", path=path)
        raw_scopes = obj.get("scopes")
        require_cond(isinstance(raw_scopes, (list, tuple)), "E_BAD_MANIFEST", "scopes must be an array", path=f"{path}.scopes")
        return cls(
            grant_id=obj.get("grant_id"),
            host_identity=HostIdentityRef.from_dict(obj.get("host_identity"), f"{path}.host_identity"),
            installation_id=obj.get("installation_id"),
            plugin_id=obj.get("plugin_id"),
            version=obj.get("version"),
            generation=obj.get("generation"),
            raw_provider_id=obj.get("raw_provider_id"),
            raw_server_id=obj.get("raw_server_id"),
            raw_tool_name=obj.get("raw_tool_name"),
            scopes=tuple(raw_scopes),
            issued_at=obj.get("issued_at"),
            expires_at=obj.get("expires_at"),
            revoked=obj.get("revoked", False),
        )

    def to_dict(self) -> dict:
        return {
            "grant_id": self.grant_id,
            "host_identity": self.host_identity.to_dict(),
            "installation_id": self.installation_id,
            "plugin_id": self.plugin_id,
            "version": self.version,
            "generation": self.generation,
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
            "scopes": list(self.scopes),
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "revoked": self.revoked,
        }


def authorize_invocation(
    binding: PluginCapabilityBinding,
    grant: CapabilityGrant,
    *,
    current_host_identity: HostIdentityRef,
    current_installation_generation: int,
    required_scope: str = "tool.invoke",
    now: str | datetime | None = None,
) -> tuple:
    """Strictly verify binding against current host identity, installation generation, and active grant.

    Prevents cross-principal/profile/account/task_scope reuse, ABA host generation reuse,
    stale installation generations, display alias collisions, expired grants, and revoked grants.
    """
    require_cond(isinstance(binding, PluginCapabilityBinding), "E_BAD_MANIFEST", "binding must be PluginCapabilityBinding")
    require_cond(isinstance(grant, CapabilityGrant), "E_BAD_MANIFEST", "grant must be CapabilityGrant")
    require_cond(isinstance(current_host_identity, HostIdentityRef), "E_BAD_MANIFEST", "current_host_identity required")
    require_int(current_installation_generation, "$.current_installation_generation", min_value=1)

    if grant.revoked:
        raise PluginContractError("E_GRANT_REVOKED", "Capability grant has been revoked")

    # HostIdentity strict match (including ABA generation)
    if (
        binding.host_identity.principal != current_host_identity.principal
        or binding.host_identity.profile != current_host_identity.profile
        or binding.host_identity.account != current_host_identity.account
        or binding.host_identity.task_scope != current_host_identity.task_scope
    ):
        raise PluginContractError("E_GRANT_DENIED", "Host identity scope mismatch")
    if binding.host_identity.generation != current_host_identity.generation:
        raise PluginContractError("E_STALE_GENERATION", "Stale host identity generation (ABA fenced)")

    # Installation generation fencing
    if binding.generation != current_installation_generation or grant.generation != current_installation_generation:
        raise PluginContractError("E_STALE_GENERATION", "Stale plugin installation generation")

    # Exact raw identity + host scope match (display_alias excluded)
    if binding.authority_key() != grant.authority_key():
        raise PluginContractError("E_GRANT_DENIED", "Raw capability binding does not match active grant")

    if required_scope not in grant.scopes:
        raise PluginContractError("E_GRANT_DENIED", f"Required scope {required_scope!r} not present in grant")

    # Expiry check
    if now is None:
        now_dt = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        now_dt = now
    else:
        now_dt = datetime.fromisoformat(require_iso_timestamp(now, "$.now").replace("Z", "+00:00"))
    expires_dt = datetime.fromisoformat(grant.expires_at.replace("Z", "+00:00"))
    if now_dt >= expires_dt:
        raise PluginContractError("E_AUTH_EXPIRED", "Capability grant has expired")

    return binding.authority_key()
