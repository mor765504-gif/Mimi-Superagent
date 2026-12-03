"""Seam-4 unified execution environment identity, lease lifecycle, and isolation registry.

Authoritative producer for VNext17 Seam-4 (`deploy/mimi_cli/mimi_environment.py`),
consumed by Native GUI (W07), EgoLite Browser (W09), Worker/Runtime Console (W11),
and Workspace/CLI/Node Seam (W12).

Design invariants:
- Single selected `environment_id` across Shell, Files, Browser, and GUI per task/session.
- Silent fallback from a `vm` or `sandbox` environment to `host` is strictly forbidden.
- Historical MTS-1 (`provider="mts1"`) is strictly `kind="sandbox"` with at most
  `capabilities=("shell", "files")`; it never impersonates a full VM (`kind="vm"`).
- Guest capabilities are reported honestly with probe evidence; unsupported capabilities
  (such as `gui` in a headless Linux VM/container) fail explicitly rather than faking support.
- Cross-environment switches and artifact transfers require explicit calls and produce
  auditable receipts with SHA-256 content identity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import threading
import time
from typing import Any, Mapping, Sequence


SEAM_CONTRACT_VERSION = "vnext17-seam4/1"

REMOTE_KINDS = frozenset({"remote_host", "cloud_vm"})
ISOLATED_KINDS = frozenset({"vm", "sandbox"}) | REMOTE_KINDS
VALID_KINDS = frozenset({"host"}) | ISOLATED_KINDS
PROVIDER_ALLOWED_KINDS: Mapping[str, frozenset[str]] = {
    "macos-host": frozenset({"host"}),
    "lima": frozenset({"vm"}),
    "colima": frozenset({"vm"}),
    "docker": frozenset({"sandbox"}),
    "mts1": frozenset({"sandbox"}),
    "byo_ssh": frozenset({"remote_host"}),
    "tencent_cloud": frozenset({"cloud_vm"}),
    "other_cloud": frozenset({"cloud_vm"}),
}
VALID_PROVIDERS = frozenset(PROVIDER_ALLOWED_KINDS)
MTS1_MAX_CAPABILITIES = frozenset({"shell", "files"})

VALID_OS = frozenset({"darwin", "linux"})
VALID_ARCH = frozenset({"arm64", "x86_64"})
VALID_SECURITY_TIERS = frozenset({
    "MAC_LOCAL_CONFIDENTIAL",
    "GENERIC_VPS",
    "HARDWARE_CVM",
    "UNVERIFIED",
})
CANONICAL_CAPABILITIES = ("shell", "files", "browser", "gui")
VALID_CAPABILITIES = frozenset(CANONICAL_CAPABILITIES)

VALID_LIFECYCLE_STATES = frozenset({
    "creating",
    "ready",
    "running",
    "stopping",
    "stopped",
    "destroyed",
    "error",
})
ACTIVE_LIFECYCLE_STATES = frozenset({"ready", "running"})
TERMINAL_LIFECYCLE_STATES = frozenset({"destroyed"})

VALID_LIFECYCLE_TRANSITIONS: Mapping[str, frozenset[str]] = {
    "creating": frozenset({"ready", "stopping", "stopped", "destroyed", "error"}),
    "ready": frozenset({"ready", "running", "stopping", "stopped", "destroyed", "error"}),
    "running": frozenset({"ready", "running", "stopping", "stopped", "destroyed", "error"}),
    "stopping": frozenset({"stopped", "destroyed", "error"}),
    "stopped": frozenset({"creating", "ready", "destroyed", "error"}),
    "error": frozenset({"creating", "ready", "stopping", "stopped", "destroyed"}),
    "destroyed": frozenset(),
}

_ENV_ID_RE = re.compile(r"^env:(host|vm|sandbox|remote_host|cloud_vm):[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")
_NODE_ID_RE = re.compile(r"^node:(?:local|[a-zA-Z0-9][a-zA-Z0-9._-]{0,95})$")
_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


class EnvironmentErrorBase(RuntimeError):
    """Structured base error for Seam-4 environment contract violations."""

    code: str = "ENV_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        environment_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.environment_id = environment_id
        self.details = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": str(self),
            "environment_id": self.environment_id,
            "details": dict(self.details),
        }


class EnvironmentNotFoundError(EnvironmentErrorBase):
    code = "ENV_NOT_FOUND"


class EnvironmentMismatchError(EnvironmentErrorBase):
    code = "ENV_MISMATCH_FORBIDDEN"


class SilentHostFallbackError(EnvironmentMismatchError):
    code = "SILENT_HOST_FALLBACK_FORBIDDEN"


class CapabilityUnsupportedError(EnvironmentErrorBase):
    code = "CAPABILITY_UNSUPPORTED"


class LifecycleTransitionError(EnvironmentErrorBase):
    code = "INVALID_LIFECYCLE_TRANSITION"


class LeaseConflictError(EnvironmentErrorBase):
    code = "ENV_LEASE_CONFLICT"


class CrossEnvironmentTransferError(EnvironmentErrorBase):
    code = "CROSS_ENV_TRANSFER_DENIED"


class EnvironmentIsolationError(EnvironmentErrorBase):
    code = "ENV_ISOLATION_VIOLATION"


def audit_environment_isolation(
    binding: "EnvironmentBinding | Mapping[str, Any]",
    *,
    mounts: Sequence[str] | None = None,
    listening_ports: Sequence[str | int] | None = None,
    host_home: str | None = None,
) -> dict[str, Any]:
    """Verify strict VM/sandbox isolation: no_host_home_mount and no_public_cdp."""
    if isinstance(binding, EnvironmentBinding):
        kind = binding.kind
        ws = binding.workspace_root
        ho = binding.handoff_dir
        meta = binding.metadata
        env_id = binding.environment_id
    else:
        kind = str(binding.get("kind") or "")
        ws = str(binding.get("workspace_root") or "")
        ho = str(binding.get("handoff_dir") or "")
        meta = dict(binding.get("metadata") or {})
        env_id = str(binding.get("environment_id") or "")

    observed_mounts = list(mounts if mounts is not None else meta.get("mounts") or [])
    observed_ports = [str(p) for p in (listening_ports if listening_ports is not None else meta.get("listening_ports") or [])]
    resolved_home = str(Path(host_home or os.path.expanduser("~")).resolve())
    violations: list[str] = []

    no_host_home_mount = True
    sensitive_home_tokens = ("/.ssh", "/.codex", "/.aws", "/.hermes", "/.mimi", "/.gnupg", "/library/keychains")
    if kind in ISOLATED_KINDS:
        for raw_m in observed_mounts:
            m_str = str(raw_m).strip()
            if not m_str:
                continue
            src = m_str.split(":", 1)[0].strip()
            low_src = src.lower()
            if any(tok in low_src for tok in sensitive_home_tokens):
                no_host_home_mount = False
                violations.append(f"sensitive_host_path_mounted:{src}")
            elif src in ("/Users", "/home", resolved_home) or (
                resolved_home.startswith("/Users/") and src.startswith(resolved_home)
                and not src.startswith(ws) and not src.startswith(ho)
            ):
                no_host_home_mount = False
                violations.append(f"host_home_mounted:{src}")
            elif src == "/Users" or (src.startswith("/Users/") and not src.startswith(ws) and not src.startswith(ho) and "/vnext18-runtime/guest-workspace" not in src):
                no_host_home_mount = False
                violations.append(f"host_users_mounted:{src}")

    no_public_cdp = True
    cdp_url = str(meta.get("cdp_url") or "").strip()
    if cdp_url:
        no_public_cdp = False
        violations.append(f"cdp_url_present:{cdp_url}")
    for port_entry in observed_ports:
        low = port_entry.lower()
        if "9222" in low or "0.0.0.0:922" in low or "cdp" in low:
            no_public_cdp = False
            violations.append(f"public_cdp_port:{port_entry}")

    return {
        "environment_id": env_id,
        "kind": kind,
        "ok": no_host_home_mount and no_public_cdp,
        "no_host_home_mount": no_host_home_mount,
        "no_public_cdp": no_public_cdp,
        "violations": violations,
        "observed_mounts": observed_mounts,
        "observed_ports": observed_ports,
    }


def normalize_os(raw_os: str) -> str:
    value = str(raw_os or "").strip().lower()
    if value in ("darwin", "macos", "osx"):
        return "darwin"
    if value in ("linux",):
        return "linux"
    raise ValueError(f"Unsupported OS for Seam-4 environment: {raw_os!r}")


def normalize_arch(raw_arch: str) -> str:
    value = str(raw_arch or "").strip().lower()
    if value in ("arm64", "aarch64"):
        return "arm64"
    if value in ("x86_64", "amd64"):
        return "x86_64"
    raise ValueError(f"Unsupported arch for Seam-4 environment: {raw_arch!r}")


def normalize_capabilities(capabilities: Sequence[str]) -> tuple[str, ...]:
    if not isinstance(capabilities, (list, tuple, set, frozenset)):
        raise ValueError("capabilities must be a sequence of capability names")
    seen: set[str] = set()
    for item in capabilities:
        if not isinstance(item, str):
            raise ValueError(f"Invalid capability entry: {item!r}")
        cap = item.strip().lower()
        if cap not in VALID_CAPABILITIES:
            raise ValueError(f"Unknown capability: {item!r}")
        seen.add(cap)
    return tuple(cap for cap in CANONICAL_CAPABILITIES if cap in seen)


def validate_absolute_path(path_value: str, *, field_name: str) -> str:
    if not isinstance(path_value, str) or not path_value.strip():
        raise ValueError(f"{field_name} must be a non-empty absolute path")
    p = Path(path_value)
    if not p.is_absolute():
        raise ValueError(f"{field_name} must be an absolute path: {path_value!r}")
    if ".." in p.parts:
        raise ValueError(f"{field_name} must not contain parent traversal '..': {path_value!r}")
    return str(p)


def make_environment_id(kind: str, stable_id: str | None = None) -> str:
    if kind not in VALID_KINDS:
        raise ValueError(f"Invalid environment kind: {kind!r}")
    raw = (stable_id or secrets.token_hex(8)).strip()
    slug = _SAFE_SLUG_RE.sub("-", raw).strip(".-")
    if not slug:
        slug = secrets.token_hex(8)
    slug = slug[:96]
    env_id = f"env:{kind}:{slug}"
    if not _ENV_ID_RE.match(env_id):
        raise ValueError(f"Invalid environment_id generated: {env_id!r}")
    return env_id


def make_lease_id(prefix: str = "lease") -> str:
    return f"{prefix}:{secrets.token_hex(12)}"


def _validate_provider_kind_capabilities(
    *,
    kind: str,
    provider: str,
    capabilities: tuple[str, ...],
) -> None:
    if kind not in VALID_KINDS:
        raise ValueError(f"Invalid kind {kind!r}; expected one of {sorted(VALID_KINDS)}")
    if provider not in VALID_PROVIDERS:
        raise ValueError(f"Invalid provider {provider!r}; expected one of {sorted(VALID_PROVIDERS)}")
    allowed_kinds = PROVIDER_ALLOWED_KINDS[provider]
    if kind not in allowed_kinds:
        raise ValueError(
            f"Provider {provider!r} cannot declare kind={kind!r}; allowed kinds: {sorted(allowed_kinds)}"
        )
    if provider == "mts1":
        disallowed = set(capabilities) - MTS1_MAX_CAPABILITIES
        if disallowed:
            raise ValueError(
                f"Historical MTS-1 sandbox cannot declare capabilities {sorted(disallowed)}; "
                f"allowed subset: {sorted(MTS1_MAX_CAPABILITIES)}"
            )


@dataclass
class EnvironmentBinding:
    """Authoritative Seam-4 environment identity & lease binding."""

    environment_id: str
    node_id: str
    session_id: str
    lease_id: str
    kind: str
    provider: str
    os: str
    arch: str
    capabilities: tuple[str, ...]
    lifecycle_state: str
    workspace_root: str
    handoff_dir: str
    # Non-breaking operational metadata (excluded from minimal 12-field to_seam_dict())
    capability_details: dict[str, dict[str, Any]] = field(default_factory=dict)
    network_policy: str = "isolated"
    provider_ref: str | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    lease_expires_at: float | None = None
    last_error: str | None = None
    security_tier: str = "UNVERIFIED"
    security_evidence: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.os = normalize_os(self.os)
        self.arch = normalize_arch(self.arch)
        self.capabilities = normalize_capabilities(self.capabilities)
        _validate_provider_kind_capabilities(
            kind=self.kind,
            provider=self.provider,
            capabilities=self.capabilities,
        )
        if self.security_tier not in VALID_SECURITY_TIERS:
            raise ValueError(
                f"Invalid security_tier {self.security_tier!r}; "
                f"expected one of {sorted(VALID_SECURITY_TIERS)}"
            )
        if self.security_tier == "HARDWARE_CVM" and (self.os == "darwin" or self.provider == "macos-host"):
            raise EnvironmentIsolationError(
                "macOS host or Apple Virtualization cannot claim HARDWARE_CVM (SNP/TDX)",
                environment_id=self.environment_id,
            )
        if not isinstance(self.environment_id, str) or not _ENV_ID_RE.match(self.environment_id):
            raise ValueError(f"Invalid environment_id: {self.environment_id!r}")
        expected_prefix = f"env:{self.kind}:"
        if not self.environment_id.startswith(expected_prefix):
            raise ValueError(
                f"environment_id {self.environment_id!r} does not match kind {self.kind!r}"
            )
        if not isinstance(self.node_id, str) or not _NODE_ID_RE.match(self.node_id):
            raise ValueError(f"Invalid node_id: {self.node_id!r}")
        if self.kind in REMOTE_KINDS and self.node_id == "node:local":
            raise ValueError("Remote environments require a non-local node_id")
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not isinstance(self.lease_id, str) or not self.lease_id.strip():
            raise ValueError("lease_id must be a non-empty string")
        if self.lifecycle_state not in VALID_LIFECYCLE_STATES:
            raise ValueError(
                f"Invalid lifecycle_state {self.lifecycle_state!r}; "
                f"expected one of {sorted(VALID_LIFECYCLE_STATES)}"
            )
        self.workspace_root = validate_absolute_path(self.workspace_root, field_name="workspace_root")
        self.handoff_dir = validate_absolute_path(self.handoff_dir, field_name="handoff_dir")
        self.capability_details = {
            str(k): dict(v) for k, v in (self.capability_details or {}).items()
        }
        self.metadata = dict(self.metadata or {})

    def supports(self, capability: str) -> bool:
        return str(capability).strip().lower() in self.capabilities

    def is_lease_expired(self, *, now: float | None = None) -> bool:
        if self.lease_expires_at is None:
            return False
        current = time.time() if now is None else now
        return current >= self.lease_expires_at

    def to_seam_dict(self) -> dict[str, Any]:
        """Return the exact 12-field Seam-4 Unified Environment Identity payload."""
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
        }

    def to_dict(self) -> dict[str, Any]:
        payload = self.to_seam_dict()
        payload.update({
            "capability_details": {k: dict(v) for k, v in self.capability_details.items()},
            "network_policy": self.network_policy,
            "provider_ref": self.provider_ref,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "lease_expires_at": self.lease_expires_at,
            "last_error": self.last_error,
            "security_tier": self.security_tier,
            "security_evidence": dict(self.security_evidence),
            "metadata": dict(self.metadata),
        })
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EnvironmentBinding":
        required = (
            "environment_id",
            "node_id",
            "session_id",
            "lease_id",
            "kind",
            "provider",
            "os",
            "arch",
            "capabilities",
            "lifecycle_state",
            "workspace_root",
            "handoff_dir",
        )
        missing = [k for k in required if k not in data]
        if missing:
            raise ValueError(f"Missing required Seam-4 fields: {missing}")
        return cls(
            environment_id=data["environment_id"],
            node_id=data["node_id"],
            session_id=data["session_id"],
            lease_id=data["lease_id"],
            kind=data["kind"],
            provider=data["provider"],
            os=data["os"],
            arch=data["arch"],
            capabilities=tuple(data["capabilities"]),
            lifecycle_state=data["lifecycle_state"],
            workspace_root=data["workspace_root"],
            handoff_dir=data["handoff_dir"],
            capability_details=dict(data.get("capability_details") or {}),
            network_policy=str(data.get("network_policy") or "isolated"),
            provider_ref=data.get("provider_ref"),
            created_at=float(data.get("created_at", time.time())),
            updated_at=float(data.get("updated_at", time.time())),
            lease_expires_at=(
                None if data.get("lease_expires_at") is None else float(data["lease_expires_at"])
            ),
            last_error=data.get("last_error"),
            security_tier=str(data.get("security_tier") or "UNVERIFIED"),
            security_evidence=dict(data.get("security_evidence") or {}),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True)
class ToolExecutionContext:
    """Verified per-call execution binding returned by `assert_tool_binding`."""

    scope_id: str
    capability: str
    environment_id: str
    node_id: str
    session_id: str
    lease_id: str
    kind: str
    provider: str
    os: str
    arch: str
    workspace_root: str
    handoff_dir: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope_id": self.scope_id,
            "capability": self.capability,
            "environment_id": self.environment_id,
            "node_id": self.node_id,
            "session_id": self.session_id,
            "lease_id": self.lease_id,
            "kind": self.kind,
            "provider": self.provider,
            "os": self.os,
            "arch": self.arch,
            "workspace_root": self.workspace_root,
            "handoff_dir": self.handoff_dir,
        }


@dataclass(frozen=True)
class EnvironmentSwitchReceipt:
    """Auditable record of an explicit cross-environment switch."""

    switch_id: str
    scope_id: str
    from_environment_id: str
    to_environment_id: str
    reason: str
    actor: str
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "switch_id": self.switch_id,
            "scope_id": self.scope_id,
            "from_environment_id": self.from_environment_id,
            "to_environment_id": self.to_environment_id,
            "reason": self.reason,
            "actor": self.actor,
            "timestamp": self.timestamp,
        }


@dataclass(frozen=True)
class CrossEnvironmentTransferReceipt:
    """Auditable record of an explicit cross-environment file transfer."""

    transfer_id: str
    source_environment_id: str
    target_environment_id: str
    source_path: str
    target_path: str
    sha256: str
    size_bytes: int
    reason: str
    actor: str
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "transfer_id": self.transfer_id,
            "source_environment_id": self.source_environment_id,
            "target_environment_id": self.target_environment_id,
            "source_path": self.source_path,
            "target_path": self.target_path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "reason": self.reason,
            "actor": self.actor,
            "timestamp": self.timestamp,
        }


def _safe_resolve_under_root(root_dir: Path, relative_path: str) -> Path:
    """Resolve `relative_path` strictly inside `root_dir`, rejecting traversal and symlink escapes."""
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("relative_path must be a non-empty string")
    rel = Path(relative_path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError(f"Unsafe relative path: {relative_path!r}")
    resolved_root = root_dir.resolve()
    current = resolved_root
    for part in rel.parts:
        candidate = current / part
        if candidate.is_symlink():
            raise ValueError(f"Symlink component rejected in path: {relative_path!r}")
        current = candidate
    resolved = current.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"Path escapes root {resolved_root}: {relative_path!r}") from exc
    return resolved


def _sha256_file(path: Path) -> tuple[str, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    digest = hashlib.sha256()
    total = 0
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Expected regular file: {path}")
        with os.fdopen(fd, "rb", closefd=True) as fh:
            while chunk := fh.read(65536):
                digest.update(chunk)
                total += len(chunk)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return digest.hexdigest(), total


class EnvironmentRegistry:
    """Thread-safe, optionally persisted Seam-4 EnvironmentBinding registry & lease authority."""

    def __init__(self, *, state_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        self._state_path = Path(state_path) if state_path is not None else None
        self._bindings: dict[str, EnvironmentBinding] = {}
        # scope_id (task_id or session_id) -> selected environment_id
        self._selections: dict[str, str] = {}
        # lock_key -> {owner_id, lease_id, acquired_at}
        self._surface_locks: dict[str, dict[str, Any]] = {}
        self._switches: list[dict[str, Any]] = []
        self._transfers: list[dict[str, Any]] = []
        if self._state_path is not None and self._state_path.exists():
            self._load()

    def _load(self) -> None:
        assert self._state_path is not None
        raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        if raw.get("contract") != SEAM_CONTRACT_VERSION:
            raise ValueError(f"Unexpected registry contract version: {raw.get('contract')!r}")
        self._bindings = {
            env_id: EnvironmentBinding.from_dict(item)
            for env_id, item in (raw.get("bindings") or {}).items()
        }
        self._selections = dict(raw.get("selections") or {})
        self._surface_locks = dict(raw.get("surface_locks") or {})
        self._switches = list(raw.get("switches") or [])
        self._transfers = list(raw.get("transfers") or [])

    def _persist(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "contract": SEAM_CONTRACT_VERSION,
            "bindings": {k: v.to_dict() for k, v in self._bindings.items()},
            "selections": dict(self._selections),
            "surface_locks": dict(self._surface_locks),
            "switches": list(self._switches),
            "transfers": list(self._transfers),
        }
        tmp = self._state_path.with_name(f".{self._state_path.name}.{secrets.token_hex(6)}.tmp")
        data = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._state_path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _clone(self, binding: EnvironmentBinding) -> EnvironmentBinding:
        return EnvironmentBinding.from_dict(binding.to_dict())

    def _require(self, environment_id: str) -> EnvironmentBinding:
        binding = self._bindings.get(environment_id)
        if binding is None:
            raise EnvironmentNotFoundError(
                f"Unknown environment_id: {environment_id!r}",
                environment_id=environment_id,
            )
        return binding

    def _transition(
        self,
        binding: EnvironmentBinding,
        new_state: str,
        *,
        error_message: str | None = None,
    ) -> None:
        if new_state not in VALID_LIFECYCLE_STATES:
            raise LifecycleTransitionError(
                f"Invalid lifecycle state: {new_state!r}",
                environment_id=binding.environment_id,
            )
        allowed = VALID_LIFECYCLE_TRANSITIONS[binding.lifecycle_state]
        if new_state not in allowed:
            raise LifecycleTransitionError(
                f"Cannot transition {binding.environment_id} from "
                f"{binding.lifecycle_state!r} to {new_state!r}",
                environment_id=binding.environment_id,
                details={"from": binding.lifecycle_state, "to": new_state},
            )
        binding.lifecycle_state = new_state
        binding.updated_at = time.time()
        if error_message is not None:
            binding.last_error = error_message
        elif new_state in ("ready", "running"):
            binding.last_error = None

    # --- Lifecycle Operations: create, ready, connect, stop, destroy, reap ---

    def create(
        self,
        *,
        kind: str,
        provider: str,
        os_name: str,
        arch: str,
        session_id: str,
        workspace_root: str,
        handoff_dir: str,
        node_id: str = "node:local",
        environment_id: str | None = None,
        lease_id: str | None = None,
        capabilities: Sequence[str] = (),
        capability_details: Mapping[str, Mapping[str, Any]] | None = None,
        network_policy: str = "isolated",
        provider_ref: str | None = None,
        lease_ttl_seconds: float | None = 1800.0,
        metadata: Mapping[str, Any] | None = None,
    ) -> EnvironmentBinding:
        now = time.time()
        env_id = environment_id or make_environment_id(kind)
        resolved_lease = lease_id or make_lease_id()
        expires_at = None if lease_ttl_seconds is None else now + float(lease_ttl_seconds)
        binding = EnvironmentBinding(
            environment_id=env_id,
            node_id=node_id,
            session_id=session_id,
            lease_id=resolved_lease,
            kind=kind,
            provider=provider,
            os=os_name,
            arch=arch,
            capabilities=tuple(capabilities),
            lifecycle_state="creating",
            workspace_root=workspace_root,
            handoff_dir=handoff_dir,
            capability_details={k: dict(v) for k, v in (capability_details or {}).items()},
            network_policy=network_policy,
            provider_ref=provider_ref,
            created_at=now,
            updated_at=now,
            lease_expires_at=expires_at,
            metadata=dict(metadata or {}),
        )
        with self._lock:
            if env_id in self._bindings:
                raise LeaseConflictError(
                    f"Environment already registered: {env_id!r}",
                    environment_id=env_id,
                )
            self._bindings[env_id] = binding
            self._persist()
            return self._clone(binding)

    def ready(
        self,
        environment_id: str,
        *,
        capabilities: Sequence[str] | None = None,
        capability_details: Mapping[str, Mapping[str, Any]] | None = None,
        os_name: str | None = None,
        arch: str | None = None,
        provider_ref: str | None = None,
    ) -> EnvironmentBinding:
        with self._lock:
            binding = self._require(environment_id)
            next_os = normalize_os(os_name) if os_name is not None else binding.os
            next_arch = normalize_arch(arch) if arch is not None else binding.arch
            next_caps = (
                normalize_capabilities(capabilities)
                if capabilities is not None
                else binding.capabilities
            )
            _validate_provider_kind_capabilities(
                kind=binding.kind,
                provider=binding.provider,
                capabilities=next_caps,
            )
            self._transition(binding, "ready")
            binding.os = next_os
            binding.arch = next_arch
            binding.capabilities = next_caps
            if capability_details is not None:
                binding.capability_details = {k: dict(v) for k, v in capability_details.items()}
            if provider_ref is not None:
                binding.provider_ref = provider_ref
            self._persist()
            return self._clone(binding)

    def connect(
        self,
        environment_id: str,
        *,
        session_id: str | None = None,
        scope_id: str | None = None,
        lease_ttl_seconds: float | None = None,
        rotate_lease: bool = False,
        allow_switch: bool = False,
        switch_reason: str = "explicit_connect",
        actor: str = "system",
    ) -> EnvironmentBinding:
        with self._lock:
            binding = self._require(environment_id)
            if binding.lifecycle_state not in ("ready", "running"):
                raise LifecycleTransitionError(
                    f"Environment {environment_id!r} must be ready/running to connect "
                    f"(current: {binding.lifecycle_state!r})",
                    environment_id=environment_id,
                    details={"lifecycle_state": binding.lifecycle_state},
                )
            if binding.is_lease_expired():
                raise LeaseConflictError(
                    f"Lease expired for environment {environment_id!r}",
                    environment_id=environment_id,
                    details={"lease_id": binding.lease_id},
                )
            if session_id is not None and session_id.strip():
                binding.session_id = session_id.strip()
            if rotate_lease:
                binding.lease_id = make_lease_id()
            if lease_ttl_seconds is not None:
                binding.lease_expires_at = time.time() + float(lease_ttl_seconds)
            self._transition(binding, "running")
            if scope_id is not None:
                self._select_unlocked(
                    scope_id,
                    environment_id,
                    allow_switch=allow_switch,
                    reason=switch_reason,
                    actor=actor,
                )
            self._persist()
            return self._clone(binding)

    def mark_error(self, environment_id: str, reason: str) -> EnvironmentBinding:
        with self._lock:
            binding = self._require(environment_id)
            self._transition(binding, "error", error_message=str(reason))
            self._release_locks_for_env_unlocked(environment_id)
            self._persist()
            return self._clone(binding)

    def set_provider_ref(self, environment_id: str, provider_ref: str) -> EnvironmentBinding:
        with self._lock:
            binding = self._require(environment_id)
            binding.provider_ref = str(provider_ref)
            binding.updated_at = time.time()
            self._persist()
            return self._clone(binding)

    def stop(self, environment_id: str) -> EnvironmentBinding:
        with self._lock:
            binding = self._require(environment_id)
            if binding.lifecycle_state == "stopped":
                return self._clone(binding)
            if binding.lifecycle_state != "stopping":
                self._transition(binding, "stopping")
            self._transition(binding, "stopped")
            self._release_locks_for_env_unlocked(environment_id)
            self._persist()
            return self._clone(binding)

    def destroy(self, environment_id: str) -> EnvironmentBinding:
        with self._lock:
            binding = self._require(environment_id)
            if binding.lifecycle_state != "destroyed":
                self._transition(binding, "destroyed")
            self._release_locks_for_env_unlocked(environment_id)
            for scope_id, selected_id in list(self._selections.items()):
                if selected_id == environment_id:
                    del self._selections[scope_id]
            self._persist()
            return self._clone(binding)

    def reap(
        self,
        *,
        now: float | None = None,
        reap_stopped: bool = False,
        reap_errors: bool = True,
    ) -> list[dict[str, Any]]:
        """Reap expired or dead environments without touching healthy active ones."""
        current = time.time() if now is None else now
        reaped: list[dict[str, Any]] = []
        with self._lock:
            for env_id, binding in list(self._bindings.items()):
                if binding.lifecycle_state == "destroyed":
                    continue
                reason: str | None = None
                if binding.is_lease_expired(now=current):
                    reason = "lease_expired"
                elif reap_errors and binding.lifecycle_state == "error":
                    reason = "error_state"
                elif reap_stopped and binding.lifecycle_state == "stopped":
                    reason = "stopped_reaped"
                if reason is None:
                    continue
                previous_state = binding.lifecycle_state
                self._transition(binding, "destroyed")
                self._release_locks_for_env_unlocked(env_id)
                for scope_id, selected_id in list(self._selections.items()):
                    if selected_id == env_id:
                        del self._selections[scope_id]
                reaped.append({
                    "environment_id": env_id,
                    "provider": binding.provider,
                    "kind": binding.kind,
                    "previous_state": previous_state,
                    "reason": reason,
                    "reaped_at": current,
                })
            if reaped:
                self._persist()
        return reaped

    # --- Query & Selection ---

    def get(self, environment_id: str) -> EnvironmentBinding | None:
        with self._lock:
            binding = self._bindings.get(environment_id)
            return self._clone(binding) if binding is not None else None

    def list_bindings(
        self,
        *,
        kind: str | None = None,
        provider: str | None = None,
        include_destroyed: bool = False,
    ) -> list[EnvironmentBinding]:
        with self._lock:
            rows = []
            for binding in self._bindings.values():
                if not include_destroyed and binding.lifecycle_state == "destroyed":
                    continue
                if kind is not None and binding.kind != kind:
                    continue
                if provider is not None and binding.provider != provider:
                    continue
                rows.append(self._clone(binding))
            return rows

    def _select_unlocked(
        self,
        scope_id: str,
        environment_id: str,
        *,
        allow_switch: bool = False,
        reason: str = "explicit_switch",
        actor: str = "system",
    ) -> EnvironmentSwitchReceipt | None:
        if not isinstance(scope_id, str) or not scope_id.strip():
            raise ValueError("scope_id must be a non-empty string")
        target = self._require(environment_id)
        if target.lifecycle_state == "destroyed":
            raise LifecycleTransitionError(
                f"Cannot select destroyed environment {environment_id!r}",
                environment_id=environment_id,
            )
        current_id = self._selections.get(scope_id)
        if current_id is None or current_id == environment_id:
            self._selections[scope_id] = environment_id
            return None
        current = self._bindings.get(current_id)
        if not allow_switch:
            if current is not None and current.kind in ISOLATED_KINDS and target.kind == "host":
                raise SilentHostFallbackError(
                    f"Silent fallback from {current.kind} environment {current_id!r} "
                    f"to host environment {environment_id!r} is forbidden for scope {scope_id!r}",
                    environment_id=current_id,
                    details={
                        "scope_id": scope_id,
                        "selected_environment_id": current_id,
                        "attempted_environment_id": environment_id,
                    },
                )
            raise EnvironmentMismatchError(
                f"Scope {scope_id!r} is bound to {current_id!r}; explicit switch required "
                f"to change to {environment_id!r}",
                environment_id=current_id,
                details={
                    "scope_id": scope_id,
                    "selected_environment_id": current_id,
                    "attempted_environment_id": environment_id,
                },
            )
        receipt = EnvironmentSwitchReceipt(
            switch_id=f"switch:{secrets.token_hex(8)}",
            scope_id=scope_id,
            from_environment_id=current_id,
            to_environment_id=environment_id,
            reason=str(reason or "explicit_switch"),
            actor=str(actor or "system"),
            timestamp=time.time(),
        )
        self._selections[scope_id] = environment_id
        self._switches.append(receipt.to_dict())
        return receipt

    def select_environment(
        self,
        scope_id: str,
        environment_id: str,
        *,
        allow_switch: bool = False,
        reason: str = "explicit_switch",
        actor: str = "system",
    ) -> EnvironmentSwitchReceipt | None:
        with self._lock:
            receipt = self._select_unlocked(
                scope_id,
                environment_id,
                allow_switch=allow_switch,
                reason=reason,
                actor=actor,
            )
            self._persist()
            return receipt

    def get_selected_environment(self, scope_id: str) -> EnvironmentBinding | None:
        with self._lock:
            env_id = self._selections.get(scope_id)
            if env_id is None:
                return None
            binding = self._bindings.get(env_id)
            return self._clone(binding) if binding is not None else None

    # --- Single Selected Environment Enforcement across Shell, Files, Browser, GUI ---

    def assert_tool_binding(
        self,
        *,
        scope_id: str,
        capability: str,
        environment_id: str | None = None,
        lease_id: str | None = None,
        allow_host_fallback: bool = False,
        now: float | None = None,
    ) -> ToolExecutionContext:
        cap = str(capability or "").strip().lower()
        if cap not in VALID_CAPABILITIES:
            raise ValueError(f"Unknown tool capability: {capability!r}")

        with self._lock:
            selected_id = self._selections.get(scope_id)
            if selected_id is None:
                raise EnvironmentNotFoundError(
                    f"No selected environment bound for scope {scope_id!r}",
                    details={"scope_id": scope_id, "capability": cap},
                )
            binding = self._require(selected_id)

            if allow_host_fallback and binding.kind in ISOLATED_KINDS:
                raise SilentHostFallbackError(
                    f"Silent host fallback requested for {cap!r} on {binding.kind} "
                    f"environment {binding.environment_id!r} (scope {scope_id!r}); forbidden",
                    environment_id=binding.environment_id,
                    details={"scope_id": scope_id, "capability": cap},
                )

            if environment_id is not None and environment_id != binding.environment_id:
                attempted = self._bindings.get(environment_id)
                is_host_attempt = (
                    (attempted is not None and attempted.kind == "host")
                    or environment_id.startswith("env:host:")
                )
                if binding.kind in ISOLATED_KINDS and is_host_attempt:
                    raise SilentHostFallbackError(
                        f"Refused silent host fallback for {cap!r}: scope {scope_id!r} is bound "
                        f"to {binding.environment_id!r}, cannot execute on {environment_id!r}",
                        environment_id=binding.environment_id,
                        details={
                            "scope_id": scope_id,
                            "capability": cap,
                            "selected_environment_id": binding.environment_id,
                            "attempted_environment_id": environment_id,
                        },
                    )
                raise EnvironmentMismatchError(
                    f"Tool {cap!r} targets {environment_id!r}, but scope {scope_id!r} is bound "
                    f"to {binding.environment_id!r}; explicit switch or cross-environment transfer required",
                    environment_id=binding.environment_id,
                    details={
                        "scope_id": scope_id,
                        "capability": cap,
                        "selected_environment_id": binding.environment_id,
                        "attempted_environment_id": environment_id,
                    },
                )

            if binding.lifecycle_state not in ACTIVE_LIFECYCLE_STATES:
                raise LifecycleTransitionError(
                    f"Environment {binding.environment_id!r} is {binding.lifecycle_state!r}, "
                    f"cannot execute {cap!r}",
                    environment_id=binding.environment_id,
                    details={"lifecycle_state": binding.lifecycle_state, "capability": cap},
                )

            if binding.is_lease_expired(now=now):
                raise LeaseConflictError(
                    f"Environment lease {binding.lease_id!r} has expired for {binding.environment_id!r}",
                    environment_id=binding.environment_id,
                    details={"lease_id": binding.lease_id, "capability": cap},
                )

            if lease_id is not None and lease_id != binding.lease_id:
                raise LeaseConflictError(
                    f"Lease mismatch for {binding.environment_id!r}: expected {binding.lease_id!r}, "
                    f"got {lease_id!r}",
                    environment_id=binding.environment_id,
                    details={"expected_lease_id": binding.lease_id, "got_lease_id": lease_id},
                )

            if cap not in binding.capabilities:
                detail = binding.capability_details.get(cap) or {
                    "supported": False,
                    "reason": f"{binding.provider}_{binding.os}_does_not_support_{cap}",
                }
                raise CapabilityUnsupportedError(
                    f"Capability {cap!r} is unsupported in environment {binding.environment_id!r} "
                    f"({binding.provider}/{binding.os}): {detail.get('reason', 'unsupported')}; "
                    f"refusing host fallback",
                    environment_id=binding.environment_id,
                    details={
                        "capability": cap,
                        "provider": binding.provider,
                        "kind": binding.kind,
                        "os": binding.os,
                        "capability_detail": detail,
                    },
                )

            return ToolExecutionContext(
                scope_id=scope_id,
                capability=cap,
                environment_id=binding.environment_id,
                node_id=binding.node_id,
                session_id=binding.session_id,
                lease_id=binding.lease_id,
                kind=binding.kind,
                provider=binding.provider,
                os=binding.os,
                arch=binding.arch,
                workspace_root=binding.workspace_root,
                handoff_dir=binding.handoff_dir,
            )

    # --- Shared Surface Conflict Control (e.g. single desktop GUI mutex) ---

    def _surface_lock_key(self, binding: EnvironmentBinding, surface: str) -> str:
        clean_surface = str(surface or "").strip().lower()
        if binding.kind == "host" and clean_surface == "gui":
            # All host sessions on the same node share one physical desktop!
            return f"desktop:{binding.node_id}:host:gui"
        return f"surface:{binding.environment_id}:{clean_surface}"

    def _release_locks_for_env_unlocked(self, environment_id: str) -> None:
        for key, holder in list(self._surface_locks.items()):
            if holder.get("environment_id") == environment_id:
                del self._surface_locks[key]

    def acquire_surface_lock(
        self,
        environment_id: str,
        surface: str,
        *,
        owner_id: str,
        lease_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            binding = self._require(environment_id)
            key = self._surface_lock_key(binding, surface)
            existing = self._surface_locks.get(key)
            if existing is not None and existing["owner_id"] != owner_id:
                raise LeaseConflictError(
                    f"Surface {surface!r} on {environment_id!r} is already locked by "
                    f"{existing['owner_id']!r}",
                    environment_id=environment_id,
                    details={"lock_key": key, "holder": dict(existing)},
                )
            record = {
                "lock_key": key,
                "environment_id": environment_id,
                "node_id": binding.node_id,
                "surface": str(surface).strip().lower(),
                "owner_id": owner_id,
                "lease_id": lease_id or binding.lease_id,
                "acquired_at": time.time(),
            }
            self._surface_locks[key] = record
            self._persist()
            return dict(record)

    def release_surface_lock(
        self,
        environment_id: str,
        surface: str,
        *,
        owner_id: str | None = None,
    ) -> bool:
        with self._lock:
            binding = self._bindings.get(environment_id)
            if binding is None:
                return False
            key = self._surface_lock_key(binding, surface)
            existing = self._surface_locks.get(key)
            if existing is None:
                return False
            if owner_id is not None and existing["owner_id"] != owner_id:
                raise LeaseConflictError(
                    f"Cannot release surface lock owned by {existing['owner_id']!r}",
                    environment_id=environment_id,
                    details={"lock_key": key, "holder": dict(existing)},
                )
            del self._surface_locks[key]
            self._persist()
            return True

    # --- Explicit Auditable Cross-Environment Artifact Transfer ---

    def transfer_artifact(
        self,
        *,
        source_environment_id: str,
        target_environment_id: str,
        relative_path: str,
        source_area: str = "handoff",
        dest_name: str | None = None,
        reason: str = "explicit_artifact_handoff",
        actor: str = "system",
    ) -> CrossEnvironmentTransferReceipt:
        if source_environment_id == target_environment_id:
            raise CrossEnvironmentTransferError(
                "source_environment_id and target_environment_id must differ for cross-environment transfer",
                environment_id=source_environment_id,
            )
        if source_area not in ("handoff", "workspace"):
            raise ValueError(f"source_area must be 'handoff' or 'workspace', got {source_area!r}")

        with self._lock:
            src_env = self._require(source_environment_id)
            dst_env = self._require(target_environment_id)
            if dst_env.lifecycle_state == "destroyed":
                raise CrossEnvironmentTransferError(
                    f"Target environment {target_environment_id!r} is destroyed",
                    environment_id=target_environment_id,
                )
            src_root = Path(src_env.handoff_dir if source_area == "handoff" else src_env.workspace_root)
            dst_root = Path(dst_env.handoff_dir)
            if not src_root.is_dir():
                raise CrossEnvironmentTransferError(
                    f"Source directory unavailable: {src_root}",
                    environment_id=source_environment_id,
                )
            try:
                src_file = _safe_resolve_under_root(src_root, relative_path)
            except ValueError as exc:
                raise CrossEnvironmentTransferError(
                    str(exc),
                    environment_id=source_environment_id,
                ) from exc
            if not src_file.is_file():
                raise CrossEnvironmentTransferError(
                    f"Source artifact not found: {src_file}",
                    environment_id=source_environment_id,
                )

            target_rel = dest_name if dest_name is not None else src_file.name
            dst_root.mkdir(parents=True, exist_ok=True)
            try:
                dst_file = _safe_resolve_under_root(dst_root, target_rel)
            except ValueError as exc:
                raise CrossEnvironmentTransferError(
                    str(exc),
                    environment_id=target_environment_id,
                ) from exc
            dst_file.parent.mkdir(parents=True, exist_ok=True)

            src_sha, src_size = _sha256_file(src_file)
            tmp_dst = dst_file.with_name(f".transfer-{secrets.token_hex(6)}.tmp")
            try:
                shutil.copyfile(src_file, tmp_dst)
                os.replace(tmp_dst, dst_file)
            except BaseException:
                tmp_dst.unlink(missing_ok=True)
                raise
            dst_sha, dst_size = _sha256_file(dst_file)
            if dst_sha != src_sha or dst_size != src_size:
                raise CrossEnvironmentTransferError(
                    "Transferred artifact checksum mismatch",
                    environment_id=target_environment_id,
                )

            receipt = CrossEnvironmentTransferReceipt(
                transfer_id=f"xfer:{secrets.token_hex(8)}",
                source_environment_id=source_environment_id,
                target_environment_id=target_environment_id,
                source_path=str(src_file),
                target_path=str(dst_file),
                sha256=dst_sha,
                size_bytes=dst_size,
                reason=str(reason or "explicit_artifact_handoff"),
                actor=str(actor or "system"),
                timestamp=time.time(),
            )
            self._transfers.append(receipt.to_dict())
            self._persist()
            return receipt

    @property
    def switch_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._switches]

    @property
    def transfer_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._transfers]

    def verify_isolation(
        self,
        environment_id: str,
        *,
        mounts: Sequence[str] | None = None,
        listening_ports: Sequence[str | int] | None = None,
        host_home: str | None = None,
        strict: bool = False,
    ) -> dict[str, Any]:
        """Audit and persist `no_host_home_mount` + `no_public_cdp` isolation invariants."""
        with self._lock:
            binding = self._require(environment_id)
            report = audit_environment_isolation(
                binding,
                mounts=mounts,
                listening_ports=listening_ports,
                host_home=host_home,
            )
            binding.metadata["isolation_audit"] = dict(report)
            binding.updated_at = time.time()
            self._persist()
            if strict and not report["ok"]:
                raise EnvironmentIsolationError(
                    f"Isolation check failed for {environment_id!r}: {report['violations']}",
                    environment_id=environment_id,
                    details=report,
                )
            return report

    def attach_security_evidence(
        self,
        environment_id: str,
        *,
        security_tier: str,
        evidence: Mapping[str, Any],
    ) -> EnvironmentBinding:
        """Persist verified MC01/MC06 security tier & evidence without silently upgrading Mac to CVM."""
        if security_tier not in VALID_SECURITY_TIERS:
            raise ValueError(f"Invalid security_tier {security_tier!r}")
        with self._lock:
            binding = self._require(environment_id)
            if security_tier == "HARDWARE_CVM" and (binding.os == "darwin" or binding.provider == "macos-host"):
                raise EnvironmentIsolationError(
                    "macOS host or Apple Virtualization cannot claim HARDWARE_CVM (SNP/TDX)",
                    environment_id=environment_id,
                )
            binding.security_tier = security_tier
            binding.security_evidence = dict(evidence)
            binding.updated_at = time.time()
            self._persist()
            return self._clone(binding)


def paired_remote_target(store, env_id: str, session_id: str, *, scope: tuple[str, str]):
    """Project a catalog entry and its verified installation into the Seam-4 identity.

    The returned transport stays host-side. Only the environment/node/lease IDs
    are persisted with a task. Re-reading the same lease detects re-pairing,
    reinstallation, and endpoint changes without consulting the UI selection.
    """
    env = store.get_environment(env_id)
    if env["kind"] not in ("cloud_pc", "remote_host", "cloud_vm") or not env.get("ssh_config"):
        raise EnvironmentNotFoundError("Remote environment unavailable", environment_id=env_id)
    spec = store._build_spec(env["ssh_config"])
    manager = store.cloud
    host = manager.installed_runtime(spec, env.get("install_job_id"))
    device = manager._attestation.get_device(env.get("paired_device_id")) if env.get("paired_device_id") else None
    if (device is None or device.revoked or (device.principal, device.profile) != scope
            or (device.device_id != host.get("paired_device_id")
                and not (device.last_verified_at and device.workspace_id == f"ws-{env_id}"))):
        raise LeaseConflictError("Remote environment needs a current device pairing", environment_id=env_id)
    provider = host.get("provider", "byo_ssh")
    kind = "remote_host" if provider == "byo_ssh" else "cloud_vm"
    node_key = hashlib.sha256(host["host_key"].encode()).hexdigest()[:24]
    lease_key = hashlib.sha256(json.dumps([
        env_id, provider, host["job_id"], host["runtime_dir"], sorted(host["ssh_fingerprints"]),
        device.device_id, device.epoch, device.key_fingerprint_sha256,
    ]).encode()).hexdigest()
    workspace = host["runtime_dir"] + "/state/workspace"
    binding = EnvironmentBinding(
        environment_id=make_environment_id(kind, env_id), node_id=f"node:ssh-{node_key}",
        session_id=session_id, lease_id=f"lease:{lease_key}",
        kind=kind, provider=provider, os=host["remote_os"], arch=host["remote_arch"],
        capabilities=("shell", "files"), lifecycle_state=host["status"],
        workspace_root=workspace, handoff_dir=workspace + "/downloads", provider_ref=env_id,
    )
    return binding, manager, spec, host
