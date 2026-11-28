"""MC01 + MC05: Mac Confidential Workspace probes, honest tier classification, and MLX/egress policy.

Security invariants:
- Strictly read-only local probes; never mutates system security settings (FileVault, SIP, etc.).
- Honest tier classification into `MAC_LOCAL_CONFIDENTIAL`, `GENERIC_VPS`, `HARDWARE_CVM`,
  or `UNVERIFIED`.
- Never upgrades unproven or missing attributes (e.g. FileVault Off -> cannot claim
  MAC_LOCAL_CONFIDENTIAL; macOS host -> NEVER claims HARDWARE_CVM / SNP / TDX).
- Honest Apple Silicon MLX native availability probe without faking GPU inference when
  `mlx` is absent.
- Strict inference egress classification (`local_mlx`, `external_api`, `mcp_external`) with
  fail-closed local-only enforcement and sanitized audit logging.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import platform
import re
import subprocess
import threading
from typing import Any, Callable, Mapping, Sequence

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]

TIER_MAC_LOCAL_CONFIDENTIAL = "MAC_LOCAL_CONFIDENTIAL"
TIER_GENERIC_VPS = "GENERIC_VPS"
TIER_HARDWARE_CVM = "HARDWARE_CVM"
TIER_UNVERIFIED = "UNVERIFIED"
VALID_SECURITY_TIERS = frozenset({
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_UNVERIFIED,
})

EGRESS_LOCAL_MLX = "local_mlx"
EGRESS_EXTERNAL_API = "external_api"
EGRESS_MCP_EXTERNAL = "mcp_external"
VALID_EGRESS_CLASSES = frozenset({
    EGRESS_LOCAL_MLX,
    EGRESS_EXTERNAL_API,
    EGRESS_MCP_EXTERNAL,
})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _default_runner(
    argv: Sequence[str],
    *,
    timeout: float = 8.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _run_cmd(
    argv: Sequence[str],
    *,
    runner: CommandRunner = _default_runner,
    timeout: float = 8.0,
) -> tuple[int, str, str]:
    try:
        proc = runner(argv, timeout=timeout)
        return int(proc.returncode), str(proc.stdout or ""), str(proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)


@dataclass(frozen=True)
class MacSecurityProbeResult:
    """Read-only macOS local hardware & OS security capability probe result."""

    os_name: str
    arch: str
    os_product: str | None
    os_version: str | None
    build_version: str | None
    hardware_model: str | None
    model_identifier: str | None
    chip: str | None
    memory_gb: int | None
    hardware_uuid: str | None
    filevault_enabled: bool | None
    filevault_status_raw: str
    sip_enabled: bool | None
    sip_status_raw: str
    ssv_sealed: bool | None
    apfs_encrypted_at_rest: bool | None
    hv_support: bool | None
    secure_enclave_hardware: bool
    secure_enclave_entitled: bool
    secure_enclave_status: str
    codesign_hardened_runtime: bool | None
    codesign_identifier: str | None
    codesign_team_id: str | None
    entitlements_present: tuple[str, ...] = ()
    unknown_reasons: tuple[str, ...] = ()
    probed_at: str = field(default_factory=_utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "os_name": self.os_name,
            "arch": self.arch,
            "os_product": self.os_product,
            "os_version": self.os_version,
            "build_version": self.build_version,
            "hardware_model": self.hardware_model,
            "model_identifier": self.model_identifier,
            "chip": self.chip,
            "memory_gb": self.memory_gb,
            "hardware_uuid": self.hardware_uuid,
            "filevault_enabled": self.filevault_enabled,
            "filevault_status_raw": self.filevault_status_raw,
            "sip_enabled": self.sip_enabled,
            "sip_status_raw": self.sip_status_raw,
            "ssv_sealed": self.ssv_sealed,
            "apfs_encrypted_at_rest": self.apfs_encrypted_at_rest,
            "hv_support": self.hv_support,
            "secure_enclave_hardware": self.secure_enclave_hardware,
            "secure_enclave_entitled": self.secure_enclave_entitled,
            "secure_enclave_status": self.secure_enclave_status,
            "codesign_hardened_runtime": self.codesign_hardened_runtime,
            "codesign_identifier": self.codesign_identifier,
            "codesign_team_id": self.codesign_team_id,
            "entitlements_present": list(self.entitlements_present),
            "unknown_reasons": list(self.unknown_reasons),
            "probed_at": self.probed_at,
        }


@dataclass(frozen=True)
class SecurityTierClassification:
    """Honest security tier classification with explicit evidence & unmet controls."""

    tier: str
    is_hardware_cvm: bool
    is_mac_confidential: bool
    verified_controls: tuple[str, ...]
    missing_or_unproven: tuple[str, ...]
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "is_hardware_cvm": self.is_hardware_cvm,
            "is_mac_confidential": self.is_mac_confidential,
            "verified_controls": list(self.verified_controls),
            "missing_or_unproven": list(self.missing_or_unproven),
            "notes": self.notes,
        }


def _parse_sw_vers(output: str) -> tuple[str | None, str | None, str | None]:
    vals: dict[str, str] = {}
    for line in output.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            vals[k.strip()] = v.strip()
    return vals.get("ProductName"), vals.get("ProductVersion"), vals.get("BuildVersion")


def _parse_hardware_profiler(output: str) -> dict[str, Any]:
    info: dict[str, Any] = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip()
        val = v.strip()
        if key == "Model Name":
            info["model_name"] = val
        elif key == "Model Identifier":
            info["model_identifier"] = val
        elif key == "Chip":
            info["chip"] = val
        elif key == "Memory":
            m = re.match(r"(\d+)\s*GB", val, re.IGNORECASE)
            if m:
                info["memory_gb"] = int(m.group(1))
        elif key == "Hardware UUID":
            info["hardware_uuid"] = val
    return info


def _parse_diskutil_apfs(output: str) -> tuple[bool | None, bool | None]:
    """Parse root Snapshot Sealed / Sealed and FileVault Encrypted at rest from `diskutil apfs list`."""
    if not output.strip():
        return None, None
    ssv_sealed: bool | None = None
    encrypted_at_rest: bool | None = None

    # Look for Snapshot Mount Point: / and nearby Snapshot Sealed: Yes
    lines = output.splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("Snapshot Mount Point:") and stripped.endswith("/"):
            window = "\n".join(lines[max(0, idx - 3):min(len(lines), idx + 4)])
            if "Snapshot Sealed:" in window:
                ssv_sealed = "Snapshot Sealed:           Yes" in window or bool(
                    re.search(r"Snapshot Sealed:\s+Yes\b", window)
                )
        if re.search(r"FileVault:\s+Yes\b", stripped) or "Encrypted at rest" in stripped:
            encrypted_at_rest = True
        elif re.search(r"FileVault:\s+No\b", stripped) and encrypted_at_rest is None:
            encrypted_at_rest = False

    if ssv_sealed is None:
        if re.search(r"Snapshot Sealed:\s+Yes\b", output):
            ssv_sealed = True
        elif re.search(r"Snapshot Sealed:\s+No\b", output):
            ssv_sealed = False
    return ssv_sealed, encrypted_at_rest


def _parse_codesign(output: str) -> dict[str, Any]:
    if not output.strip():
        return {
            "hardened_runtime": None,
            "identifier": None,
            "team_id": None,
            "entitlements": (),
        }
    identifier = None
    team_id = None
    hardened_runtime = None
    for line in output.splitlines():
        if line.startswith("Identifier="):
            identifier = line.split("=", 1)[1].strip()
        elif line.startswith("TeamIdentifier="):
            val = line.split("=", 1)[1].strip()
            team_id = None if val == "not set" else val
        elif line.startswith("CodeDirectory "):
            hardened_runtime = "(runtime)" in line or "0x10000" in line

    entitlements = tuple(sorted(set(re.findall(r"<key>([^<]+)</key>", output) + re.findall(r"\[Key\]\s+([^\s\n]+)", output))))
    return {
        "hardened_runtime": hardened_runtime,
        "identifier": identifier,
        "team_id": team_id,
        "entitlements": entitlements,
    }


def probe_mac_security(
    *,
    runner: CommandRunner = _default_runner,
    codesign_target: str | Path | None = None,
    os_override: str | None = None,
) -> MacSecurityProbeResult:
    """Execute read-only macOS security & hardware capability probes without mutating system state."""
    unknown_reasons: list[str] = []

    raw_os = (os_override or platform.system()).strip().lower()
    os_name = "darwin" if raw_os in ("darwin", "macos") else raw_os

    rc_arch, out_arch, _ = _run_cmd(["uname", "-m"], runner=runner)
    arch = out_arch.strip() if rc_arch == 0 and out_arch.strip() else platform.machine()

    if os_name != "darwin":
        unknown_reasons.append("not_macos_host")
        return MacSecurityProbeResult(
            os_name=os_name,
            arch=arch,
            os_product=None,
            os_version=None,
            build_version=None,
            hardware_model=None,
            model_identifier=None,
            chip=None,
            memory_gb=None,
            hardware_uuid=None,
            filevault_enabled=None,
            filevault_status_raw="unavailable_non_macos",
            sip_enabled=None,
            sip_status_raw="unavailable_non_macos",
            ssv_sealed=None,
            apfs_encrypted_at_rest=None,
            hv_support=None,
            secure_enclave_hardware=False,
            secure_enclave_entitled=False,
            secure_enclave_status="UNAVAILABLE_NON_MACOS",
            codesign_hardened_runtime=None,
            codesign_identifier=None,
            codesign_team_id=None,
            entitlements_present=(),
            unknown_reasons=tuple(unknown_reasons),
        )

    rc_sw, out_sw, _ = _run_cmd(["sw_vers"], runner=runner)
    os_product, os_version, build_version = _parse_sw_vers(out_sw) if rc_sw == 0 else (None, None, None)
    if rc_sw != 0:
        unknown_reasons.append("sw_vers_failed")

    rc_fv, out_fv, err_fv = _run_cmd(["fdesetup", "status"], runner=runner)
    fv_raw = (out_fv or err_fv).strip()
    if rc_fv == 0:
        low_fv = fv_raw.lower()
        if "filevault is on" in low_fv:
            filevault_enabled: bool | None = True
        elif "filevault is off" in low_fv:
            filevault_enabled = False
        else:
            filevault_enabled = None
            unknown_reasons.append("filevault_status_unknown")
    else:
        filevault_enabled = None
        unknown_reasons.append("filevault_probe_failed")

    rc_sip, out_sip, err_sip = _run_cmd(["csrutil", "status"], runner=runner)
    sip_raw = (out_sip or err_sip).strip()
    if rc_sip == 0:
        low_sip = sip_raw.lower()
        if "status: enabled" in low_sip:
            sip_enabled: bool | None = True
        elif "status: disabled" in low_sip:
            sip_enabled = False
        else:
            sip_enabled = None
            unknown_reasons.append("sip_status_unknown")
    else:
        sip_enabled = None
        unknown_reasons.append("sip_probe_failed")

    rc_hv, out_hv, _ = _run_cmd(["sysctl", "-n", "kern.hv_support"], runner=runner)
    hv_support: bool | None = None
    if rc_hv == 0 and out_hv.strip() in ("0", "1"):
        hv_support = out_hv.strip() == "1"
    else:
        unknown_reasons.append("hv_support_unknown")

    rc_prof, out_prof, _ = _run_cmd(["system_profiler", "SPHardwareDataType"], runner=runner, timeout=12.0)
    hw_info = _parse_hardware_profiler(out_prof) if rc_prof == 0 else {}
    if rc_prof != 0:
        unknown_reasons.append("hardware_profiler_failed")

    rc_apfs, out_apfs, _ = _run_cmd(["diskutil", "apfs", "list"], runner=runner, timeout=12.0)
    ssv_sealed, apfs_encrypted = _parse_diskutil_apfs(out_apfs) if rc_apfs == 0 else (None, None)
    if rc_apfs != 0:
        unknown_reasons.append("diskutil_apfs_failed")
    elif ssv_sealed is None:
        unknown_reasons.append("ssv_seal_status_unknown")

    target = str(codesign_target) if codesign_target is not None else os.path.realpath(os.sys.executable)
    rc_cs, out_cs, err_cs = _run_cmd(["codesign", "-dv", "--entitlements", "-", target], runner=runner)
    cs_combined = f"{out_cs}\n{err_cs}"
    if rc_cs == 0:
        cs_info = _parse_codesign(cs_combined)
    else:
        cs_info = {"hardened_runtime": None, "identifier": None, "team_id": None, "entitlements": ()}
        unknown_reasons.append("codesign_unverified")

    is_apple_silicon = arch.lower() in ("arm64", "aarch64") or (
        isinstance(hw_info.get("chip"), str) and "apple" in hw_info["chip"].lower()
    )
    has_app_id = "com.apple.application-identifier" in cs_info["entitlements"]
    if is_apple_silicon and has_app_id:
        sep_status = "SEP_HARDWARE_AND_ENTITLEMENT_READY"
    elif is_apple_silicon:
        sep_status = "SEP_HARDWARE_PRESENT_NO_APP_ID_ENTITLEMENT"
    else:
        sep_status = "SEP_UNSUPPORTED_OR_UNPROVEN"

    return MacSecurityProbeResult(
        os_name=os_name,
        arch=arch,
        os_product=os_product,
        os_version=os_version,
        build_version=build_version,
        hardware_model=hw_info.get("model_name"),
        model_identifier=hw_info.get("model_identifier"),
        chip=hw_info.get("chip"),
        memory_gb=hw_info.get("memory_gb"),
        hardware_uuid=hw_info.get("hardware_uuid"),
        filevault_enabled=filevault_enabled,
        filevault_status_raw=fv_raw,
        sip_enabled=sip_enabled,
        sip_status_raw=sip_raw,
        ssv_sealed=ssv_sealed,
        apfs_encrypted_at_rest=apfs_encrypted,
        hv_support=hv_support,
        secure_enclave_hardware=is_apple_silicon,
        secure_enclave_entitled=bool(is_apple_silicon and has_app_id),
        secure_enclave_status=sep_status,
        codesign_hardened_runtime=cs_info["hardened_runtime"],
        codesign_identifier=cs_info["identifier"],
        codesign_team_id=cs_info["team_id"],
        entitlements_present=cs_info["entitlements"],
        unknown_reasons=tuple(unknown_reasons),
    )


def classify_security_tier(
    probe: MacSecurityProbeResult | Mapping[str, Any],
    *,
    host_kind: str = "mac_local",
    hardware_cvm_attestation_verified: bool = False,
    cvm_platform: str | None = None,
    vps_disk_encrypted: bool = False,
    vps_ssh_pinned: bool = False,
) -> SecurityTierClassification:
    """Classify host security tier honestly without upgrading unproven attributes.

    Rules:
    - A macOS host (`darwin` or `host_kind == "mac_local"`) NEVER classifies as `HARDWARE_CVM`.
    - `HARDWARE_CVM` requires `os_name == "linux"`, `cvm_platform in ("amd_sev_snp", "intel_tdx")`,
      AND `hardware_cvm_attestation_verified=True`.
    - `MAC_LOCAL_CONFIDENTIAL` requires `os_name == "darwin"`, `arch in ("arm64", "aarch64")`,
      `filevault_enabled is True`, `sip_enabled is True`, and `ssv_sealed is True`.
    - Anything missing required proofs falls back honestly to `GENERIC_VPS` (if Linux VPS controls
      verified) or `UNVERIFIED`.
    """
    if isinstance(probe, MacSecurityProbeResult):
        os_name = probe.os_name
        arch = probe.arch
        fv = probe.filevault_enabled
        sip = probe.sip_enabled
        ssv = probe.ssv_sealed
        hv = probe.hv_support
        sep_hw = probe.secure_enclave_hardware
        sep_ent = probe.secure_enclave_entitled
        hardened = probe.codesign_hardened_runtime
    else:
        os_name = str(probe.get("os_name") or "").lower()
        arch = str(probe.get("arch") or "").lower()
        fv = probe.get("filevault_enabled")
        sip = probe.get("sip_enabled")
        ssv = probe.get("ssv_sealed")
        hv = probe.get("hv_support")
        sep_hw = bool(probe.get("secure_enclave_hardware"))
        sep_ent = bool(probe.get("secure_enclave_entitled"))
        hardened = probe.get("codesign_hardened_runtime")

    verified: list[str] = []
    missing: list[str] = []

    if os_name == "darwin" or host_kind == "mac_local":
        if hardware_cvm_attestation_verified or cvm_platform in ("amd_sev_snp", "intel_tdx"):
            missing.append("macos_cannot_claim_hardware_snp_tdx_cvm")
        if arch in ("arm64", "aarch64"):
            verified.append("apple_silicon_arm64")
        else:
            missing.append(f"non_arm64_arch:{arch or 'unknown'}")
        if fv is True:
            verified.append("filevault_on")
        elif fv is False:
            missing.append("filevault_off")
        else:
            missing.append("filevault_unknown")
        if sip is True:
            verified.append("sip_enabled")
        elif sip is False:
            missing.append("sip_disabled")
        else:
            missing.append("sip_unknown")
        if ssv is True:
            verified.append("ssv_sealed")
        elif ssv is False:
            missing.append("ssv_unsealed")
        else:
            missing.append("ssv_unknown")
        if hv is True:
            verified.append("hypervisor_framework_supported")
        if sep_hw:
            verified.append("secure_enclave_hardware_present")
        if sep_ent:
            verified.append("secure_enclave_app_id_entitled")
        else:
            missing.append("secure_enclave_entitlement_absent")
        if hardened is True:
            verified.append("hardened_runtime")

        required_mac_ok = (
            os_name == "darwin"
            and arch in ("arm64", "aarch64")
            and fv is True
            and sip is True
            and ssv is True
        )
        if required_mac_ok:
            return SecurityTierClassification(
                tier=TIER_MAC_LOCAL_CONFIDENTIAL,
                is_hardware_cvm=False,
                is_mac_confidential=True,
                verified_controls=tuple(verified),
                missing_or_unproven=tuple(missing),
                notes=(
                    "Physical Apple Silicon Mac with FileVault, SIP, and SSV verified. "
                    "Trusts physical device & OS; NOT equivalent to hardware SNP/TDX CVM or Apple PCC."
                ),
            )
        return SecurityTierClassification(
            tier=TIER_UNVERIFIED,
            is_hardware_cvm=False,
            is_mac_confidential=False,
            verified_controls=tuple(verified),
            missing_or_unproven=tuple(missing),
            notes=(
                "Mac host missing one or more mandatory confidentiality controls "
                "(FileVault ON, SIP enabled, SSV sealed, Apple Silicon); classified UNVERIFIED."
            ),
        )

    # Linux / remote server / CVM path
    if host_kind == "hardware_cvm" or cvm_platform in ("amd_sev_snp", "intel_tdx"):
        if os_name == "linux" and cvm_platform in ("amd_sev_snp", "intel_tdx") and hardware_cvm_attestation_verified:
            verified.extend([f"cvm_platform:{cvm_platform}", "attestation_verified"])
            return SecurityTierClassification(
                tier=TIER_HARDWARE_CVM,
                is_hardware_cvm=True,
                is_mac_confidential=False,
                verified_controls=tuple(verified),
                missing_or_unproven=(),
                notes="Verified Linux confidential VM (AMD SEV-SNP or Intel TDX) with attested measurement.",
            )
        missing.append("cvm_attestation_unverified_or_unsupported")
        if vps_disk_encrypted and vps_ssh_pinned:
            verified.extend(["vps_disk_encrypted", "ssh_host_key_pinned"])
            return SecurityTierClassification(
                tier=TIER_GENERIC_VPS,
                is_hardware_cvm=False,
                is_mac_confidential=False,
                verified_controls=tuple(verified),
                missing_or_unproven=tuple(missing),
                notes="CVM attestation failed/absent; downgraded to GENERIC_VPS (no CVM isolation claimed).",
            )
        return SecurityTierClassification(
            tier=TIER_UNVERIFIED,
            is_hardware_cvm=False,
            is_mac_confidential=False,
            verified_controls=tuple(verified),
            missing_or_unproven=tuple(missing),
            notes="Hardware CVM attestation not verified; fail-closed as UNVERIFIED.",
        )

    if host_kind == "generic_vps":
        if vps_disk_encrypted:
            verified.append("vps_disk_encrypted")
        else:
            missing.append("vps_disk_encryption_unverified")
        if vps_ssh_pinned:
            verified.append("ssh_host_key_pinned")
        else:
            missing.append("ssh_host_key_unpinned")
        if vps_disk_encrypted and vps_ssh_pinned:
            return SecurityTierClassification(
                tier=TIER_GENERIC_VPS,
                is_hardware_cvm=False,
                is_mac_confidential=False,
                verified_controls=tuple(verified),
                missing_or_unproven=tuple(missing),
                notes="Standard VPS with disk encryption and SSH host-key pinning; host admin still trusted.",
            )
        return SecurityTierClassification(
            tier=TIER_UNVERIFIED,
            is_hardware_cvm=False,
            is_mac_confidential=False,
            verified_controls=tuple(verified),
            missing_or_unproven=tuple(missing),
            notes="VPS missing disk encryption or SSH host-key pinning; classified UNVERIFIED.",
        )

    missing.append(f"unverified_host_kind:{host_kind}")
    return SecurityTierClassification(
        tier=TIER_UNVERIFIED,
        is_hardware_cvm=False,
        is_mac_confidential=False,
        verified_controls=tuple(verified),
        missing_or_unproven=tuple(missing),
        notes="Insufficient attestation evidence; classified UNVERIFIED.",
    )


# --- MC05: MLX Native Availability Probe & Inference Egress Policy ---


@dataclass(frozen=True)
class MLXAvailabilityProbe:
    """Honest Apple Silicon MLX native availability report."""

    available: bool
    os_name: str
    arch: str
    mlx_installed: bool
    mlx_lm_installed: bool
    metal_gpu_available: bool
    mlx_version: str | None
    reason: str
    claims_pcc_hardware_isolation: bool = False  # Always False on consumer Mac

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "os_name": self.os_name,
            "arch": self.arch,
            "mlx_installed": self.mlx_installed,
            "mlx_lm_installed": self.mlx_lm_installed,
            "metal_gpu_available": self.metal_gpu_available,
            "mlx_version": self.mlx_version,
            "reason": self.reason,
            "claims_pcc_hardware_isolation": self.claims_pcc_hardware_isolation,
        }


def probe_mlx_availability(
    *,
    find_spec_fn: Callable[[str], Any] = importlib.util.find_spec,
    import_module_fn: Callable[[str], Any] | None = None,
    os_override: str | None = None,
    arch_override: str | None = None,
) -> MLXAvailabilityProbe:
    """Probe real Apple Silicon MLX availability without faking GPU inference."""
    os_name = (os_override or platform.system()).strip().lower()
    arch = (arch_override or platform.machine()).strip().lower()

    if os_name != "darwin" or arch not in ("arm64", "aarch64"):
        return MLXAvailabilityProbe(
            available=False,
            os_name=os_name,
            arch=arch,
            mlx_installed=False,
            mlx_lm_installed=False,
            metal_gpu_available=False,
            mlx_version=None,
            reason=f"mlx_requires_macos_arm64_got_{os_name}_{arch}",
        )

    mlx_spec = find_spec_fn("mlx")
    mlx_lm_spec = find_spec_fn("mlx_lm")
    if mlx_spec is None:
        return MLXAvailabilityProbe(
            available=False,
            os_name="darwin",
            arch="arm64",
            mlx_installed=False,
            mlx_lm_installed=mlx_lm_spec is not None,
            metal_gpu_available=False,
            mlx_version=None,
            reason="mlx_package_not_installed",
        )

    loader = import_module_fn or importlib.import_module
    try:
        mx = loader("mlx.core")
        mlx_mod = loader("mlx")
        ver = getattr(mlx_mod, "__version__", None)
        metal_mod = getattr(mx, "metal", None)
        metal_ok = bool(metal_mod.is_available()) if metal_mod is not None and hasattr(metal_mod, "is_available") else False
    except Exception as exc:
        return MLXAvailabilityProbe(
            available=False,
            os_name="darwin",
            arch="arm64",
            mlx_installed=True,
            mlx_lm_installed=mlx_lm_spec is not None,
            metal_gpu_available=False,
            mlx_version=None,
            reason=f"mlx_import_or_metal_probe_failed:{type(exc).__name__}",
        )

    return MLXAvailabilityProbe(
        available=metal_ok,
        os_name="darwin",
        arch="arm64",
        mlx_installed=True,
        mlx_lm_installed=mlx_lm_spec is not None,
        metal_gpu_available=metal_ok,
        mlx_version=str(ver) if ver else None,
        reason="mlx_metal_ready" if metal_ok else "mlx_installed_but_metal_unavailable",
    )


@dataclass(frozen=True)
class EgressDecision:
    """Classification and authorization outcome for an inference or MCP call."""

    egress_class: str
    allowed: bool
    plaintext_leaves_device: bool
    provider: str
    endpoint: str
    reason: str
    claims_zero_access_pcc: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "egress_class": self.egress_class,
            "allowed": self.allowed,
            "plaintext_leaves_device": self.plaintext_leaves_device,
            "provider": self.provider,
            "endpoint": self.endpoint,
            "reason": self.reason,
            "claims_zero_access_pcc": self.claims_zero_access_pcc,
        }


class InferenceEgressPolicy:
    """Enforces local_mlx vs external_api vs mcp_external egress boundaries with audit logging."""

    def __init__(
        self,
        *,
        local_only: bool = False,
        allow_external_api: bool = True,
        allow_mcp_external: bool = True,
        allowed_external_providers: Sequence[str] | None = None,
        mlx_probe: MLXAvailabilityProbe | None = None,
    ) -> None:
        self.local_only = bool(local_only)
        self.allow_external_api = bool(allow_external_api) and not self.local_only
        self.allow_mcp_external = bool(allow_mcp_external) and not self.local_only
        self.allowed_external_providers = (
            frozenset(p.strip().lower() for p in allowed_external_providers if p.strip())
            if allowed_external_providers is not None
            else None
        )
        self._mlx_probe = mlx_probe
        self._lock = threading.RLock()
        self._audit_log: list[dict[str, Any]] = []

    def classify_route(
        self,
        *,
        target_kind: str,
        provider: str,
        endpoint: str = "",
        mgrs_authorized: bool = False,
    ) -> EgressDecision:
        kind = str(target_kind or "").strip().lower()
        prov = str(provider or "").strip().lower()
        ep = str(endpoint or "").strip()

        if kind in ("local_mlx", "mlx"):
            probe = self._mlx_probe or probe_mlx_availability()
            allowed = probe.available
            reason = "local_mlx_metal_verified" if allowed else f"local_mlx_unavailable:{probe.reason}"
            decision = EgressDecision(
                egress_class=EGRESS_LOCAL_MLX,
                allowed=allowed,
                plaintext_leaves_device=False,
                provider=prov or "mlx",
                endpoint=ep or "local://mlx-metal",
                reason=reason,
                claims_zero_access_pcc=False,
            )
        elif kind in ("mcp", "mcp_external"):
            if not self.allow_mcp_external:
                decision = EgressDecision(
                    egress_class=EGRESS_MCP_EXTERNAL,
                    allowed=False,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason="local_only_policy_blocks_mcp_external",
                )
            elif not mgrs_authorized:
                decision = EgressDecision(
                    egress_class=EGRESS_MCP_EXTERNAL,
                    allowed=False,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason="mcp_external_requires_mgrs_authorization",
                )
            else:
                decision = EgressDecision(
                    egress_class=EGRESS_MCP_EXTERNAL,
                    allowed=True,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason="mcp_external_authorized_plaintext_egress",
                )
        else:
            if not self.allow_external_api:
                decision = EgressDecision(
                    egress_class=EGRESS_EXTERNAL_API,
                    allowed=False,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason="local_only_policy_blocks_external_api",
                )
            elif self.allowed_external_providers is not None and prov not in self.allowed_external_providers:
                decision = EgressDecision(
                    egress_class=EGRESS_EXTERNAL_API,
                    allowed=False,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason=f"external_provider_not_allowlisted:{prov}",
                )
            elif not mgrs_authorized:
                decision = EgressDecision(
                    egress_class=EGRESS_EXTERNAL_API,
                    allowed=False,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason="external_api_requires_mgrs_authorization",
                )
            else:
                decision = EgressDecision(
                    egress_class=EGRESS_EXTERNAL_API,
                    allowed=True,
                    plaintext_leaves_device=True,
                    provider=prov,
                    endpoint=ep,
                    reason="external_api_authorized_plaintext_egress",
                )

        with self._lock:
            self._audit_log.append({
                "timestamp": _utc_now_iso(),
                **decision.to_dict(),
            })
        return decision

    def audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._audit_log]
