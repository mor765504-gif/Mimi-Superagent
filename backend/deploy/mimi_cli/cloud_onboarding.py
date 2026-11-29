"""CO01–CO03: Cloud Onboarding, BYO Mac/Server Import, & Monthly Cloud Buying Advisor.

Design invariants:
- Cloud computer is the user's own always-on environment — NOT self-rented or resold by Mimi.
- Local mode remains completely usable if the user skips cloud onboarding (`skip_onboarding()`).
- BYO Mac / BYO server import enforces strict SSH host-key pinning (`known_hosts` mismatch
  or untrusted host key MUST fail closed; never `StrictHostKeyChecking=no` / TOFU).
- Raw SSH private keys and secrets NEVER enter model context, logs, or persisted state.
- Idempotent installer & device pairing with pre-flight journal and rollback/cleanup on
  interrupted/failed installs.
- Monthly cloud buying advisor never hardcodes fake historical prices, never defaults to
  long-term lock-in, supports optional user-configured CPS referral disclosure without
  inventing tracking IDs, and blocks duplicate purchases when an order is `UNKNOWN` after
  timeout until explicitly reconciled.
- All onboarding, host import, and order state persists atomically across client restarts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import threading
from typing import Any, Callable, Mapping, Sequence

from adapters.plugin_gateway.security.device_attestation import DeviceAttestationRegistry
from .mac_confidential import (
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_UNVERIFIED,
    classify_security_tier,
)

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]

_HOST_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,252}$")
_USER_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")


class CloudOnboardingError(RuntimeError):
    """Structured error for CO01–CO03 onboarding operations."""

    code: str = "CO_ERROR"

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


class SSHHostKeyError(CloudOnboardingError):
    """Raised when SSH host-key pinning fails (missing, unpinned, or mismatched)."""


class DuplicatePurchaseBlockedError(CloudOnboardingError):
    """Raised when a duplicate cloud purchase is attempted while an order is UNKNOWN/pending."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _default_runner(
    argv: Sequence[str],
    *,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    raw = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")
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


@dataclass(frozen=True)
class HostImportSpec:
    """User-supplied BYO Mac or BYO server import specification (no raw private key material)."""

    host: str
    username: str
    known_hosts_path: str | Path
    port: int = 22
    role: str = "byo_mac"  # "byo_mac" | "byo_server"
    ssh_identity_path: str | Path | None = None
    expected_host_key_sha256: str | None = None
    remote_install_dir: str = "~/.mimi-cloud"
    device_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not _HOST_RE.fullmatch(self.host.strip()):
            raise CloudOnboardingError("E_BAD_HOST", f"Invalid host: {self.host!r}")
        if not isinstance(self.username, str) or not _USER_RE.fullmatch(self.username.strip()):
            raise CloudOnboardingError("E_BAD_USERNAME", f"Invalid SSH username: {self.username!r}")
        if type(self.port) is not int or not (1 <= self.port <= 65535):
            raise CloudOnboardingError("E_BAD_PORT", f"Invalid SSH port: {self.port!r}")
        if self.role not in ("byo_mac", "byo_server"):
            raise CloudOnboardingError("E_BAD_ROLE", f"Invalid role: {self.role!r}")

    @property
    def host_target(self) -> str:
        return self.host.strip() if self.port == 22 else f"[{self.host.strip()}]:{self.port}"


def verify_ssh_host_key_pinning(
    spec: HostImportSpec,
    *,
    observed_host_key_sha256: str | None = None,
    runner: CommandRunner = _default_runner,
) -> dict[str, Any]:
    """Fail-closed SSH host-key verification against pinned `known_hosts` and optional fingerprint."""
    kh_path = Path(spec.known_hosts_path)
    if not kh_path.is_file():
        raise SSHHostKeyError(
            "E_SSH_KNOWN_HOSTS_MISSING",
            f"Pinned known_hosts file missing: {kh_path}",
            details={"host": spec.host, "known_hosts_path": str(kh_path)},
        )

    proc = runner(["ssh-keygen", "-F", spec.host_target, "-f", str(kh_path)], timeout=8.0)
    matched_lines = [
        ln.strip()
        for ln in (proc.stdout or "").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if proc.returncode != 0 or not matched_lines:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_UNPINNED",
            f"Host {spec.host_target!r} has no pinned entry in {kh_path}; refusing TOFU connection",
            details={"host": spec.host_target, "known_hosts_path": str(kh_path)},
        )

    # Compute SHA256 fingerprint of pinned known_hosts entries
    fp_proc = runner(["ssh-keygen", "-l", "-f", str(kh_path), "-F", spec.host_target], timeout=8.0)
    fp_matches = re.findall(r"SHA256:[A-Za-z0-9+/=]+", (fp_proc.stdout or "") + "\n" + (proc.stdout or ""))
    if not fp_matches:
        # Fallback: compute from base64 key blob in matched known_hosts line
        parts = matched_lines[0].split()
        if len(parts) >= 3:
            import base64
            try:
                blob = base64.b64decode(parts[2])
                fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
                fp_matches = [fp]
            except Exception:
                fp_matches = []

    if not fp_matches:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_UNVERIFIED",
            f"Could not extract pinned host key fingerprint for {spec.host_target!r}",
        )

    if spec.expected_host_key_sha256 and spec.expected_host_key_sha256 not in fp_matches:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_MISMATCH",
            f"Pinned host key fingerprint mismatch for {spec.host_target!r}",
            details={"expected": spec.expected_host_key_sha256, "pinned": fp_matches},
        )

    if observed_host_key_sha256 and observed_host_key_sha256 not in fp_matches:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_MISMATCH",
            f"Remote SSH host key mismatch (possible MITM/reinstall) for {spec.host_target!r}",
            details={"observed": observed_host_key_sha256, "pinned": fp_matches},
        )

    return {
        "pinned": True,
        "host_target": spec.host_target,
        "fingerprints": fp_matches,
        "known_hosts_path": str(kh_path),
    }


def build_strict_ssh_argv(spec: HostImportSpec, remote_cmd: str) -> list[str]:
    """Construct SSH argv with strict host-key pinning (`StrictHostKeyChecking=yes`, no agent forwarding)."""
    kh_path = str(Path(spec.known_hosts_path))
    argv = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", f"UserKnownHostsFile={kh_path}",
        "-o", "ForwardAgent=no",
        "-o", "ClearAllForwardings=yes",
        "-p", str(spec.port),
    ]
    if spec.ssh_identity_path is not None:
        argv.extend(["-i", str(spec.ssh_identity_path), "-o", "IdentitiesOnly=yes"])
    argv.append(f"{spec.username}@{spec.host}")
    argv.append(remote_cmd)
    return argv


# --- CO01/CO02: Cloud Buying Advisor (explicitly NOT self-rented) ---


@dataclass(frozen=True)
class CPSDisclosureConfig:
    """Optional user-configured CPS referral disclosure (never invents tracking IDs)."""

    enabled: bool = False
    provider: str = "tencent_cloud"
    tracking_id: str | None = None

    def disclosure_payload(self) -> dict[str, Any]:
        has_id = bool(self.enabled and self.tracking_id and self.tracking_id.strip())
        return {
            "cps_enabled": has_id,
            "provider": self.provider if has_id else None,
            "tracking_id": self.tracking_id.strip() if has_id else None,
            "disclosure": (
                f"Optional user-configured {self.provider} CPS referral link; "
                "Mimi does not rent servers, does not advance funds, does not promise renewal rebates, "
                "and does not alter natural cloud provider ranking."
                if has_id
                else "No CPS referral configured."
            ),
            "affects_ranking": False,
            "renewal_commission_promised": False,
        }


@dataclass(frozen=True)
class CloudSKUOption:
    """Cloud server specification candidate (no hardcoded stale historical prices)."""

    provider: str
    sku_id: str
    vcpu: int
    memory_gb: int
    region: str
    os_name: str
    arch: str
    billing_cycle: str  # "monthly"
    live_monthly_price: float | None  # None when offline / unquoted
    currency: str | None
    price_source: str  # "live_provider_quote" | "unquoted_offline"
    is_hardware_cvm: bool
    security_tier_estimate: str
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "sku_id": self.sku_id,
            "vcpu": self.vcpu,
            "memory_gb": self.memory_gb,
            "region": self.region,
            "os_name": self.os_name,
            "arch": self.arch,
            "billing_cycle": self.billing_cycle,
            "live_monthly_price": self.live_monthly_price,
            "currency": self.currency,
            "price_source": self.price_source,
            "is_hardware_cvm": self.is_hardware_cvm,
            "security_tier_estimate": self.security_tier_estimate,
            "is_baseline_test_candidate_only": self.vcpu <= 2 and self.memory_gb <= 4,
            "notes": self.notes,
        }


def build_monthly_cloud_recommendation(
    *,
    skus: Sequence[CloudSKUOption],
    cps: CPSDisclosureConfig | None = None,
) -> dict[str, Any]:
    """Produce a transparent monthly cloud buying recommendation (NOT self-rented)."""
    candidates = []
    for sku in skus:
        if sku.billing_cycle != "monthly":
            raise CloudOnboardingError(
                "E_LONG_TERM_LOCKIN_FORBIDDEN",
                f"Cloud advisor defaults strictly to monthly billing, got {sku.billing_cycle!r}",
            )
        # Never claim HARDWARE_CVM for low-cost/non-CVM VPS
        tier = TIER_GENERIC_VPS if not sku.is_hardware_cvm else TIER_UNVERIFIED
        item = sku.to_dict()
        item["security_tier_before_attestation"] = tier
        candidates.append(item)

    return {
        "self_rented": False,
        "payment_model": "user_direct_to_cloud_provider",
        "no_advance_funding": True,
        "default_billing_cycle": "monthly",
        "requires_user_final_payment": True,
        "cps_disclosure": (cps or CPSDisclosureConfig()).disclosure_payload(),
        "candidates": candidates,
    }


# --- CO01-CO03: Persistent State & Onboarding Coordinator ---


class CloudOnboardingManager:
    """Manages BYO host import, idempotent install/rollback, cloud purchase orders, and restart recovery."""

    def __init__(
        self,
        *,
        state_path: str | Path,
        runner: CommandRunner = _default_runner,
        attestation_registry: DeviceAttestationRegistry | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self._runner = runner
        self._attestation = attestation_registry or DeviceAttestationRegistry()
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "schema": "mimi-cloud-onboarding/1",
            "mode": "unconfigured",  # "unconfigured" | "local_only_skipped" | "connected"
            "hosts": {},
            "install_jobs": {},
            "orders": {},
            "updated_at": _utc_now_iso(),
        }
        if self.state_path.is_file():
            self._load_locked()

    def _load_locked(self) -> None:
        loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            self._state.update(loaded)

    def _persist_locked(self) -> None:
        self._state["updated_at"] = _utc_now_iso()
        _atomic_write_json(self.state_path, self._state)

    def skip_onboarding(self) -> dict[str, Any]:
        """Allow user to skip remote onboarding while keeping local mode fully functional."""
        with self._lock:
            self._state["mode"] = "local_only_skipped"
            self._persist_locked()
            return {
                "mode": "local_only_skipped",
                "local_features_available": True,
                "always_on_when_host_off": False,
            }

    def get_state_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    # --- BYO Host Import, Idempotent Install & Rollback ---

    @staticmethod
    def _normalize_install_dir(remote_install_dir: str) -> str:
        raw = str(remote_install_dir or "").strip().rstrip("/")
        if not raw or raw in ("/", "~", ".", "..", "$HOME") or "/../" in f"/{raw}/" or raw.startswith("../") or raw.endswith("/.."):
            raise CloudOnboardingError(
                "E_UNSAFE_INSTALL_DIR",
                f"Unsafe remote_install_dir refused: {remote_install_dir!r}",
            )
        return raw

    @staticmethod
    def _is_safe_owned_path(path: str, install_dir: str) -> bool:
        if not isinstance(path, str):
            return False
        norm = path.strip().rstrip("/")
        if not norm or norm in ("/", "~", ".", "..", "$HOME"):
            return False
        if "/../" in f"/{norm}/" or norm.startswith("../") or norm.endswith("/.."):
            return False
        # Must be equal to the dedicated install_dir or strictly nested inside it (never a parent!)
        return norm == install_dir or norm.startswith(f"{install_dir}/")

    def _build_owned_rollback_cmd(
        self,
        install_dir: str,
        owned_paths: Sequence[str],
        *,
        requested_paths: Sequence[str] | None = None,
    ) -> tuple[str, list[str]]:
        owned_set = [p for p in owned_paths if self._is_safe_owned_path(p, install_dir)]
        targets = list(requested_paths) if requested_paths is not None else list(owned_set)
        for p in targets:
            if p not in owned_set or not self._is_safe_owned_path(p, install_dir):
                raise CloudOnboardingError(
                    "E_ROLLBACK_UNOWNED_PATH_FORBIDDEN",
                    f"Refusing to delete non-owned or parent path during rollback: {p!r}",
                    details={"path": p, "owned_paths": list(owned_set)},
                )
        file_targets = [p for p in targets if p.endswith("/.installed") or p != install_dir and not p.endswith("/state")]
        dir_targets = [p for p in targets if p not in file_targets]
        # Delete deepest directories first via rmdir (never rm -rf!).
        dir_targets.sort(key=len, reverse=True)
        cmds: list[str] = []
        if file_targets:
            cmds.append("rm -f " + " ".join(shlex.quote(p) for p in file_targets))
        if dir_targets:
            cmds.append("rmdir " + " ".join(shlex.quote(p) for p in dir_targets) + " 2>/dev/null || true")
        if not cmds:
            raise CloudOnboardingError("E_ROLLBACK_EMPTY_MANIFEST", "No owned paths recorded for rollback")
        return " && ".join(cmds), targets

    def rollback_install_job(
        self,
        spec: HostImportSpec,
        job_id: str,
        *,
        requested_paths: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Explicitly roll back ONLY paths recorded in the install job's owned_paths manifest."""
        with self._lock:
            job = self._state["install_jobs"].get(job_id)
            if job is None:
                raise CloudOnboardingError("E_JOB_NOT_FOUND", f"Unknown install job: {job_id!r}")
            install_dir = self._normalize_install_dir(job.get("remote_install_dir") or spec.remote_install_dir)
            owned_paths = list(job.get("owned_paths") or ())

        cleanup_cmd, validated_targets = self._build_owned_rollback_cmd(
            install_dir,
            owned_paths,
            requested_paths=requested_paths,
        )
        c_res = self._runner(build_strict_ssh_argv(spec, cleanup_cmd), timeout=10.0)
        if c_res.returncode != 0:
            raise CloudOnboardingError(
                "E_ROLLBACK_FAILED",
                f"Owned-path rollback failed: {c_res.stderr.strip() or f'rc={c_res.returncode}'}",
            )
        with self._lock:
            job = self._state["install_jobs"][job_id]
            job["state"] = "rolled_back"
            job["rolled_back_paths"] = validated_targets
            job["finished_at"] = _utc_now_iso()
            self._persist_locked()
        return {"job_id": job_id, "state": "rolled_back", "rolled_back_paths": validated_targets}

    def verify_host_health(
        self,
        spec: HostImportSpec,
        *,
        health_probe_cmd: str,
    ) -> dict[str, Any]:
        """Execute a real remote health probe command requiring exit 0 and explicit `health_ok` marker."""
        if not isinstance(health_probe_cmd, str) or not health_probe_cmd.strip():
            raise CloudOnboardingError("E_INVALID_HEALTH_PROBE", "health_probe_cmd is required")
        res = self._runner(build_strict_ssh_argv(spec, health_probe_cmd), timeout=15.0)
        stdout = (res.stdout or "").strip()
        if res.returncode != 0 or "health_ok" not in stdout:
            raise CloudOnboardingError(
                "E_REMOTE_HEALTH_FAILED",
                f"Remote health probe failed (rc={res.returncode}): {stdout or (res.stderr or '').strip()}",
                details={"returncode": res.returncode, "stdout": stdout},
            )
        return {"healthy": True, "marker": "health_ok", "stdout": stdout}

    def import_and_install_host(
        self,
        spec: HostImportSpec,
        *,
        observed_host_key_sha256: str | None = None,
        device_public_key_pem: str | bytes | None = None,
        device_algorithm: str = "ecdsa-p256",
        workspace_id: str = "ws-cloud-default",
        principal: str = "owner",
        profile: str = "default",
        health_probe_cmd: str | None = None,
        require_health_ok: bool = False,
    ) -> dict[str, Any]:
        """Verify pinned SSH host key, probe remote capabilities, run idempotent install, and pair device.

        Rolls back ONLY paths recorded in this install job's owned_paths manifest if any step fails.
        """
        install_dir = self._normalize_install_dir(spec.remote_install_dir)
        pin_info = verify_ssh_host_key_pinning(
            spec,
            observed_host_key_sha256=observed_host_key_sha256,
            runner=self._runner,
        )
        host_key = f"{spec.username}@{spec.host}:{spec.port}"
        job_id = f"inst-{secrets.token_hex(8)}"

        with self._lock:
            existing = self._state["hosts"].get(host_key)
            if existing and existing.get("status") == "ready" and existing.get("install_complete"):
                return {
                    "status": "ready",
                    "idempotent_noop": True,
                    "already_installed": True,
                    "host_key": host_key,
                    "security_tier": existing.get("security_tier", TIER_UNVERIFIED),
                    "health_verified": bool(existing.get("health_verified", False)),
                    "pin_info": pin_info,
                }
            self._state["install_jobs"][job_id] = {
                "job_id": job_id,
                "host_key": host_key,
                "remote_install_dir": install_dir,
                "state": "in_progress",
                "applied_steps": [],
                "owned_paths": [],
                "started_at": _utc_now_iso(),
            }
            self._persist_locked()

        applied_steps: list[str] = []
        owned_paths: list[str] = []
        install_dir_q = shlex.quote(install_dir)
        try:
            # Step 1: Probe remote OS / arch / security controls
            probe_cmd = "uname -s && uname -m && (fdesetup status 2>/dev/null || lsblk -o NAME,FSTYPE 2>/dev/null || true)"
            probe_res = self._runner(build_strict_ssh_argv(spec, probe_cmd), timeout=15.0)
            if probe_res.returncode != 0:
                raise CloudOnboardingError(
                    "E_REMOTE_PROBE_FAILED",
                    f"Remote capability probe failed: {probe_res.stderr.strip()}",
                )
            lines = [ln.strip() for ln in (probe_res.stdout or "").splitlines() if ln.strip()]
            remote_os = (lines[0] if lines else "linux").lower()
            remote_arch = (lines[1] if len(lines) > 1 else "x86_64").lower()
            out_lower = (probe_res.stdout or "").lower()

            if remote_os == "darwin":
                tier_cls = classify_security_tier(
                    {
                        "os_name": "darwin",
                        "arch": remote_arch,
                        "filevault_enabled": "filevault is on" in out_lower,
                        "sip_enabled": "status: enabled" in out_lower,
                        "ssv_sealed": "snapshot sealed: yes" in out_lower,
                    },
                    host_kind="mac_local",
                )
            else:
                has_luks = "crypto_luks" in out_lower or "dm-crypt" in out_lower
                tier_cls = classify_security_tier(
                    {"os_name": "linux", "arch": remote_arch},
                    host_kind="generic_vps",
                    vps_disk_encrypted=has_luks,
                    vps_ssh_pinned=True,
                )

            # Step 2: Idempotent directory creation (record owned paths before applying)
            state_dir_path = f"{install_dir}/state"
            self._record_owned_paths(job_id, owned_paths, [state_dir_path, install_dir])
            prep_cmd = f"mkdir -p {install_dir_q}/state && chmod 700 {install_dir_q}"
            prep_res = self._runner(build_strict_ssh_argv(spec, prep_cmd), timeout=15.0)
            if prep_res.returncode != 0:
                raise CloudOnboardingError("E_REMOTE_INSTALL_FAILED", f"Install prep failed: {prep_res.stderr.strip()}")
            applied_steps.append("create_install_dir")
            self._record_job_step(job_id, "create_install_dir")

            # Step 3: Write service config marker (pre-register owned file path in manifest)
            marker_path = f"{install_dir}/.installed"
            self._record_owned_paths(job_id, owned_paths, [marker_path])
            marker_cmd = f"printf '%s\\n' 'mimi-installed/1' > {install_dir_q}/.installed && chmod 600 {install_dir_q}/.installed"
            mark_res = self._runner(build_strict_ssh_argv(spec, marker_cmd), timeout=15.0)
            if mark_res.returncode != 0:
                raise CloudOnboardingError("E_REMOTE_INSTALL_FAILED", f"Install marker failed: {mark_res.stderr.strip()}")
            applied_steps.append("write_install_marker")
            self._record_job_step(job_id, "write_install_marker")

            # Step 4: Real command-output health validation (never trusts touching .installed alone)
            effective_health_cmd = health_probe_cmd or (
                f"test -d {install_dir_q}/state && command -v sh >/dev/null 2>&1 && printf 'health_ok\\nMIMI_READY\\n'"
            )
            ready_res = self._runner(build_strict_ssh_argv(spec, effective_health_cmd), timeout=15.0)
            health_stdout = ready_res.stdout or ""
            strict_health = bool(health_probe_cmd is not None or require_health_ok)
            has_health_ok = "health_ok" in health_stdout
            if strict_health:
                if ready_res.returncode != 0 or not has_health_ok:
                    raise CloudOnboardingError(
                        "E_REMOTE_HEALTH_FAILED",
                        "Remote health probe did not return exit 0 with explicit health_ok marker",
                        details={"returncode": ready_res.returncode, "stdout": health_stdout.strip()},
                    )
            else:
                if ready_res.returncode != 0 or (not has_health_ok and "MIMI_READY" not in health_stdout):
                    raise CloudOnboardingError("E_REMOTE_NOT_READY", "Remote service readiness check failed")
            applied_steps.append("verify_readiness")
            self._record_job_step(job_id, "verify_readiness")

            # Step 5: Optional device key pairing
            paired_device_id = None
            if device_public_key_pem is not None:
                dev_id = spec.device_id or f"dev-{hashlib.sha256(host_key.encode('utf-8')).hexdigest()[:12]}"
                if self._attestation.get_device(dev_id) is None:
                    self._attestation.register_device(
                        device_id=dev_id,
                        principal=principal,
                        profile=profile,
                        workspace_id=workspace_id,
                        algorithm=device_algorithm,
                        public_key_pem=device_public_key_pem,
                        key_backing="keychain_software_fallback",
                        entitlement_verified=False,
                        label=host_key,
                    )
                paired_device_id = dev_id

            with self._lock:
                self._state["mode"] = "connected"
                self._state["hosts"][host_key] = {
                    "host_key": host_key,
                    "host": spec.host,
                    "port": spec.port,
                    "username": spec.username,
                    "role": spec.role,
                    "remote_os": remote_os,
                    "remote_arch": remote_arch,
                    "remote_install_dir": spec.remote_install_dir,
                    "security_tier": tier_cls.tier,
                    "security_classification": tier_cls.to_dict(),
                    "ssh_pinned": True,
                    "ssh_fingerprints": pin_info["fingerprints"],
                    "paired_device_id": paired_device_id,
                    "health_verified": has_health_ok,
                    "health_probe_stdout": health_stdout.strip(),
                    "owned_paths": list(owned_paths),
                    "install_complete": True,
                    "status": "ready",
                    "updated_at": _utc_now_iso(),
                }
                self._state["install_jobs"][job_id]["state"] = "completed"
                self._state["install_jobs"][job_id]["finished_at"] = _utc_now_iso()
                self._persist_locked()

            return {
                "status": "ready",
                "idempotent_noop": False,
                "already_installed": False,
                "host_key": host_key,
                "job_id": job_id,
                "security_tier": tier_cls.tier,
                "paired_device_id": paired_device_id,
                "health_verified": has_health_ok,
                "owned_paths": list(owned_paths),
                "pin_info": pin_info,
            }

        except BaseException as exc:
            # Interrupted or failed install: roll back ONLY paths recorded in owned_paths manifest
            rollback_ok = True
            cleanup_errors: list[str] = []
            rolled_back_paths: list[str] = []
            if applied_steps or owned_paths:
                try:
                    cleanup_cmd, rolled_back_paths = self._build_owned_rollback_cmd(install_dir, owned_paths)
                    c_res = self._runner(build_strict_ssh_argv(spec, cleanup_cmd), timeout=10.0)
                    if c_res.returncode != 0:
                        rollback_ok = False
                        cleanup_errors.append(c_res.stderr.strip() or f"rc={c_res.returncode}")
                except Exception as c_exc:
                    rollback_ok = False
                    cleanup_errors.append(str(c_exc))

            with self._lock:
                job = self._state["install_jobs"].get(job_id, {})
                job["state"] = "rolled_back" if rollback_ok else "rollback_failed"
                job["error"] = str(exc)
                job["cleanup_errors"] = cleanup_errors
                job["rolled_back_paths"] = rolled_back_paths
                job["finished_at"] = _utc_now_iso()
                self._state["install_jobs"][job_id] = job
                self._persist_locked()
            raise

    def _record_owned_paths(self, job_id: str, owned_paths: list[str], new_paths: Sequence[str]) -> None:
        with self._lock:
            job = self._state["install_jobs"][job_id]
            for p in new_paths:
                if p not in owned_paths:
                    owned_paths.append(p)
                if p not in job["owned_paths"]:
                    job["owned_paths"].append(p)
            self._persist_locked()

    def _record_job_step(self, job_id: str, step: str) -> None:
        with self._lock:
            job = self._state["install_jobs"][job_id]
            job["applied_steps"].append(step)
            self._persist_locked()

    # --- Cloud Purchase Advisor & Duplicate-Purchase Guard ---

    def create_purchase_intent(
        self,
        *,
        intent_key: str,
        provider: str,
        sku_id: str,
        region: str,
        billing_cycle: str = "monthly",
        cps: CPSDisclosureConfig | None = None,
    ) -> dict[str, Any]:
        """Create an idempotent cloud purchase intent awaiting user payment (never auto-buys)."""
        if billing_cycle != "monthly":
            raise CloudOnboardingError("E_LONG_TERM_LOCKIN_FORBIDDEN", "Only monthly billing is supported by default")

        with self._lock:
            # Guard against duplicate purchase if same intent_key is active or UNKNOWN
            for existing in self._state["orders"].values():
                if existing.get("intent_key") == intent_key:
                    state = existing.get("status")
                    if state == "UNKNOWN":
                        raise DuplicatePurchaseBlockedError(
                            "E_UNKNOWN_ORDER_RECONCILE_REQUIRED",
                            f"Order {existing['order_id']} for intent {intent_key!r} is UNKNOWN; "
                            "reconcile with provider before creating another purchase",
                            details={"existing_order": dict(existing)},
                        )
                    if state in ("AWAITING_USER_PAYMENT", "PENDING_READBACK", "CONFIRMED"):
                        return dict(existing)

            order_id = f"ord-{secrets.token_hex(8)}"
            order = {
                "order_id": order_id,
                "intent_key": intent_key,
                "provider": provider,
                "sku_id": sku_id,
                "region": region,
                "billing_cycle": billing_cycle,
                "status": "AWAITING_USER_PAYMENT",
                "requires_user_payment": True,
                "self_rented": False,
                "cps_disclosure": (cps or CPSDisclosureConfig()).disclosure_payload(),
                "created_at": _utc_now_iso(),
                "updated_at": _utc_now_iso(),
            }
            self._state["orders"][order_id] = order
            self._persist_locked()
            return dict(order)

    def submit_payment_readback(
        self,
        order_id: str,
        *,
        provider_probe: Callable[[str], Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Verify user-completed payment via provider readback; timeout/error marks UNKNOWN (blocks retry)."""
        with self._lock:
            order = self._state["orders"].get(order_id)
            if order is None:
                raise CloudOnboardingError("E_ORDER_NOT_FOUND", f"Unknown order_id {order_id!r}")
            order["status"] = "PENDING_READBACK"
            self._persist_locked()

        try:
            readback = provider_probe(order_id)
            provider_status = str(readback.get("status") or "").upper()
        except (TimeoutError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
            with self._lock:
                order = self._state["orders"][order_id]
                order["status"] = "UNKNOWN"
                order["last_error"] = str(exc)
                order["updated_at"] = _utc_now_iso()
                self._persist_locked()
                return dict(order)

        with self._lock:
            order = self._state["orders"][order_id]
            if provider_status == "CONFIRMED":
                order["status"] = "CONFIRMED"
                order["instance_id"] = readback.get("instance_id")
            elif provider_status in ("FAILED", "CANCELLED"):
                order["status"] = provider_status
            else:
                order["status"] = "UNKNOWN"
            order["updated_at"] = _utc_now_iso()
            self._persist_locked()
            return dict(order)

    def reconcile_order(
        self,
        order_id: str,
        *,
        provider_probe: Callable[[str], Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Reconcile an UNKNOWN order against provider readback before permitting new purchase."""
        return self.submit_payment_readback(order_id, provider_probe=provider_probe)
