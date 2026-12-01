"""Execution Environments, Cloud PC SSH/install/pair lifecycle, Remote Desktop, Continuity & Sync."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import sqlite3
import subprocess
import threading
from typing import Any, Callable, Mapping, Sequence

from adapters.plugin_gateway.security.device_attestation import DeviceAttestationRegistry
from deploy.mimi_cli.cloud_onboarding import (
    CloudOnboardingError,
    CloudOnboardingManager,
    HostImportSpec,
    build_strict_ssh_argv,
    verify_ssh_host_key_pinning,
)
from deploy.mimi_cli.mac_confidential import (
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_UNVERIFIED,
    classify_security_tier,
    probe_mac_security,
)


SECURITY_TIER_MAP: Mapping[str, dict[str, str]] = {
    TIER_MAC_LOCAL_CONFIDENTIAL: {
        "tier_id": "apple_silicon_sep",
        "confidential_tier": TIER_MAC_LOCAL_CONFIDENTIAL,
        "zh_label": "Apple Silicon 安全隔区 (SEP)",
        "en_label": "Apple Silicon Secure Enclave (SEP)",
        "zh_summary": "本机 Apple Silicon + FileVault + SIP + SSV 已验证；不等同硬件 CVM (SNP/TDX)。",
        "en_summary": "Local Apple Silicon with FileVault, SIP & SSV verified; NOT equivalent to hardware SNP/TDX CVM.",
    },
    TIER_GENERIC_VPS: {
        "tier_id": "standard_vps",
        "confidential_tier": TIER_GENERIC_VPS,
        "zh_label": "标准云主机 (VPS)",
        "en_label": "Standard VPS",
        "zh_summary": "已验证 SSH 主机密钥固定与磁盘加密，不具备硬件机密计算隔离。",
        "en_summary": "SSH host-key pinning & disk encryption verified; no hardware confidential computing isolation.",
    },
    TIER_HARDWARE_CVM: {
        "tier_id": "hardware_cvm_snp_tdx",
        "confidential_tier": TIER_HARDWARE_CVM,
        "zh_label": "硬件机密计算 (AMD SEV-SNP / Intel TDX)",
        "en_label": "Hardware Confidential VM (SNP / TDX)",
        "zh_summary": "已完成 Linux 机密虚机硬件度量远程证明。",
        "en_summary": "Verified Linux confidential VM with attested AMD SEV-SNP / Intel TDX measurement.",
    },
    TIER_UNVERIFIED: {
        "tier_id": "unverified",
        "confidential_tier": TIER_UNVERIFIED,
        "zh_label": "未验证环境",
        "en_label": "Unverified Environment",
        "zh_summary": "缺少必要的安全控制或远程证明，按未验证降级显示。",
        "en_summary": "Missing required security controls or attestation; honestly classified unverified.",
    },
}

_RAW_KEY_PATTERNS = (
    "-----BEGIN ",
    "PRIVATE KEY-----",
    "OPENSSH PRIVATE KEY",
)

_ENV_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,95}$")
_CLIENT_SURFACES = frozenset({"desktop_web", "macos_native", "ios_native"})

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


class EnvironmentsStoreError(RuntimeError):
    """Structured error raised by EnvironmentsStore."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = str(code)
        self.details = dict(details or {})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _default_ssh_runner(argv: Sequence[str], *, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _open_private_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if not db_path.exists():
        fd = os.open(str(db_path), os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _contains_raw_private_key(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    upper = text.upper()
    return any(pat in upper for pat in _RAW_KEY_PATTERNS)


def _tier_payload(tier_cls) -> dict[str, Any]:
    meta = SECURITY_TIER_MAP.get(tier_cls.tier, SECURITY_TIER_MAP[TIER_UNVERIFIED])
    return {
        **meta,
        "verified_controls": list(tier_cls.verified_controls),
        "missing_or_unproven": list(tier_cls.missing_or_unproven),
        "is_hardware_cvm": bool(tier_cls.is_hardware_cvm),
        "is_mac_confidential": bool(tier_cls.is_mac_confidential),
        "notes": tier_cls.notes,
    }


class EnvironmentsStore:
    """Authoritative store for Local, Cloud PC, Paired Devices, Remote Desktop, Continuity & Sync."""

    def __init__(
        self,
        state_root: Path,
        *,
        cloud_manager: CloudOnboardingManager | None = None,
        ssh_runner: CommandRunner | None = None,
        mac_probe_runner: CommandRunner | None = None,
        desktop_input_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.state_root = Path(state_root).expanduser().resolve()
        self.state_root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.state_root, 0o700)
        except OSError:
            pass
        self._ssh_runner = ssh_runner or _default_ssh_runner
        self._mac_probe_runner = mac_probe_runner
        self._desktop_input_handler = desktop_input_handler
        self.cloud = cloud_manager or CloudOnboardingManager(
            state_path=self.state_root / "cloud_onboarding.json",
            runner=self._ssh_runner,
            attestation_registry=DeviceAttestationRegistry(
                state_path=self.state_root / "device_attestation.json"
            ),
        )
        self._lock = threading.RLock()
        self._conn = _open_private_db(self.state_root / "environments_sync.sqlite3")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS environments (
                    env_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    label TEXT NOT NULL,
                    status TEXT NOT NULL,
                    os_name TEXT,
                    arch TEXT,
                    security_tier_json TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    ssh_spec_json TEXT,
                    paired_device_id TEXT,
                    install_job_id TEXT,
                    remote_desktop_json TEXT NOT NULL,
                    last_probed_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS env_runs (
                    run_id TEXT PRIMARY KEY,
                    env_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    seq INTEGER NOT NULL DEFAULT 0,
                    client_session_id TEXT,
                    client_connected INTEGER NOT NULL DEFAULT 1,
                    events_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sync_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    version INTEGER NOT NULL DEFAULT 1,
                    active_environment_id TEXT NOT NULL DEFAULT 'local',
                    theme_mode TEXT NOT NULL DEFAULT 'system',
                    color_theme TEXT NOT NULL DEFAULT 'mist-blue',
                    presentation_mode TEXT NOT NULL DEFAULT 'normal',
                    font_id TEXT NOT NULL DEFAULT 'sys',
                    last_client_surface TEXT NOT NULL DEFAULT 'desktop_web',
                    updated_at TEXT NOT NULL
                );
                """
            )
            now = _utc_now_iso()
            local_row = self._conn.execute("SELECT env_id FROM environments WHERE env_id = 'local'").fetchone()
            if local_row is None:
                sys_os = platform.system().lower() or "darwin"
                sys_arch = platform.machine().lower() or "arm64"
                unverified = _tier_payload(classify_security_tier(
                    {"os_name": sys_os, "arch": sys_arch},
                    host_kind="mac_local" if sys_os == "darwin" else "generic_vps",
                ))
                desktop_state = {
                    "supported": sys_os == "darwin",
                    "transport": "local_window" if sys_os == "darwin" else "unsupported",
                    "viewport": {"width": 1440, "height": 900, "scale": 2},
                    "frame": None,
                    "input_seq": 0,
                    "last_input_receipt": None,
                }
                self._conn.execute(
                    """
                    INSERT INTO environments (
                        env_id, kind, label, status, os_name, arch,
                        security_tier_json, capabilities_json, ssh_spec_json,
                        paired_device_id, install_job_id, remote_desktop_json,
                        last_probed_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, NULL, ?)
                    """,
                    (
                        "local",
                        "local",
                        "本机 / This Device",
                        "ready",
                        sys_os,
                        sys_arch,
                        json.dumps(unverified, ensure_ascii=False),
                        json.dumps({"shell": True, "files": True, "browser": True, "gui": sys_os == "darwin"}),
                        json.dumps(desktop_state, ensure_ascii=False),
                        now,
                    ),
                )
            sync_row = self._conn.execute("SELECT id FROM sync_config WHERE id = 1").fetchone()
            if sync_row is None:
                self._conn.execute(
                    """
                    INSERT INTO sync_config (
                        id, version, active_environment_id, theme_mode, color_theme,
                        presentation_mode, font_id, last_client_surface, updated_at
                    )
                    VALUES (1, 1, 'local', 'system', 'mist-blue', 'normal', 'sys', 'desktop_web', ?)
                    """,
                    (now,),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_env(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "env_id": row["env_id"],
            "kind": row["kind"],
            "label": row["label"],
            "status": row["status"],
            "os_name": row["os_name"],
            "arch": row["arch"],
            "security_tier": json.loads(row["security_tier_json"]),
            "capabilities": json.loads(row["capabilities_json"]),
            "ssh_config": json.loads(row["ssh_spec_json"]) if row["ssh_spec_json"] else None,
            "paired": bool(row["paired_device_id"]),
            "paired_device_id": row["paired_device_id"],
            "install_job_id": row["install_job_id"],
            "remote_desktop": json.loads(row["remote_desktop_json"]),
            "last_probed_at": row["last_probed_at"],
            "updated_at": row["updated_at"],
        }

    def list_state(self, *, paired_devices_extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM environments ORDER BY CASE WHEN env_id = 'local' THEN 0 ELSE 1 END, updated_at DESC").fetchall()
            envs = [self._row_to_env(r) for r in rows]
            sync_row = self._conn.execute("SELECT * FROM sync_config WHERE id = 1").fetchone()
            active_id = sync_row["active_environment_id"] if sync_row else "local"

        devices: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        att = self.cloud._attestation
        if hasattr(att, "list_devices"):
            raw_devs = att.list_devices()
        else:
            with att._lock:
                raw_devs = list(att._devices.values())
        for dev in raw_devs:
            d = dev.to_dict() if hasattr(dev, "to_dict") else dict(dev)
            did = d.get("device_id")
            if did:
                seen_ids.add(did)
            devices.append(d)
        for extra in (paired_devices_extra or []):
            did = extra.get("device_id")
            if did and did in seen_ids:
                continue
            if did:
                seen_ids.add(did)
            devices.append(dict(extra))

        return {
            "active_environment_id": active_id,
            "environments": envs,
            "local_environment": next((e for e in envs if e["env_id"] == "local"), None),
            "cloud_environments": [e for e in envs if e["kind"] == "cloud_pc"],
            "paired_devices": devices,
            "security_tiers": list(SECURITY_TIER_MAP.values()),
        }

    def get_environment(self, env_id: str) -> dict[str, Any]:
        eid = str(env_id or "").strip()
        if not eid or not _ENV_ID_RE.fullmatch(eid):
            raise EnvironmentsStoreError(400, "INVALID_ENV_ID", "Invalid environment id")
        with self._lock:
            row = self._conn.execute("SELECT * FROM environments WHERE env_id = ?", (eid,)).fetchone()
            if row is None:
                raise EnvironmentsStoreError(404, "ENV_NOT_FOUND", f"Environment '{eid}' not found")
            return self._row_to_env(row)

    def probe_local(self) -> dict[str, Any]:
        sys_os = platform.system().lower()
        if sys_os == "darwin" or self._mac_probe_runner is not None:
            runner_kwargs = {"runner": self._mac_probe_runner} if self._mac_probe_runner is not None else {}
            probe = probe_mac_security(**runner_kwargs)
            tier_cls = classify_security_tier(probe, host_kind="mac_local")
            os_name = probe.os_name
            arch = probe.arch
            caps = {"shell": True, "files": True, "browser": True, "gui": os_name == "darwin"}
        else:
            os_name = sys_os or "linux"
            arch = platform.machine().lower() or "x86_64"
            tier_cls = classify_security_tier({"os_name": os_name, "arch": arch}, host_kind="generic_vps")
            caps = {"shell": True, "files": True, "browser": False, "gui": False}

        now = _utc_now_iso()
        tier = _tier_payload(tier_cls)
        with self._lock:
            self._conn.execute(
                """
                UPDATE environments
                SET os_name = ?, arch = ?, security_tier_json = ?, capabilities_json = ?,
                    last_probed_at = ?, updated_at = ?
                WHERE env_id = 'local'
                """,
                (os_name, arch, json.dumps(tier, ensure_ascii=False), json.dumps(caps), now, now),
            )
            self._conn.commit()
        return self.get_environment("local")

    def set_active_environment(self, env_id: str) -> dict[str, Any]:
        env = self.get_environment(env_id)
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE sync_config SET active_environment_id = ?, version = version + 1, updated_at = ? WHERE id = 1",
                (env["env_id"], now),
            )
            self._conn.commit()
        return {"active_environment_id": env["env_id"], "environment": env}

    # --- Cloud PC Lifecycle ---

    @staticmethod
    def _build_spec(ssh_cfg: Mapping[str, Any]) -> HostImportSpec:
        for k, v in ssh_cfg.items():
            if _contains_raw_private_key(v):
                raise EnvironmentsStoreError(
                    400,
                    "RAW_PRIVATE_KEY_FORBIDDEN",
                    f"Raw SSH private key material in field '{k}' is forbidden; supply ssh_identity_path instead",
                )
        try:
            port = int(ssh_cfg.get("port", 22))
        except (TypeError, ValueError):
            raise EnvironmentsStoreError(400, "E_BAD_PORT", "SSH port must be an integer") from None
        try:
            return HostImportSpec(
                host=str(ssh_cfg.get("host") or "").strip(),
                username=str(ssh_cfg.get("username") or "").strip(),
                known_hosts_path=str(ssh_cfg.get("known_hosts_path") or "").strip(),
                port=port,
                role=str(ssh_cfg.get("role") or "byo_server").strip(),
                ssh_identity_path=ssh_cfg.get("ssh_identity_path"),
                expected_host_key_sha256=ssh_cfg.get("expected_host_key_sha256"),
                remote_install_dir=str(ssh_cfg.get("remote_install_dir") or "~/.mimi-cloud").strip(),
                device_id=ssh_cfg.get("device_id"),
            )
        except CloudOnboardingError as exc:
            raise EnvironmentsStoreError(400, exc.code, str(exc), exc.details) from None

    def import_cloud_pc(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        spec = self._build_spec(payload)
        raw_cvm_platform = payload.get("cvm_platform")
        cvm_platform = str(raw_cvm_platform).strip().lower() if isinstance(raw_cvm_platform, str) and raw_cvm_platform.strip() else None
        attestation_verified = bool(payload.get("hardware_cvm_attestation_verified", False))
        # Do not trust client claims before probe/attestation; start unverified until probed.
        initial_tier = _tier_payload(classify_security_tier(
            {"os_name": "linux", "arch": "x86_64"},
            host_kind="hardware_cvm" if cvm_platform else "generic_vps",
            cvm_platform=cvm_platform,
            hardware_cvm_attestation_verified=False,
            vps_disk_encrypted=False,
            vps_ssh_pinned=False,
        ))
        env_id = str(payload.get("env_id") or "").strip()
        if not env_id:
            digest = hashlib.sha256(f"{spec.username}@{spec.host}:{spec.port}".encode("utf-8")).hexdigest()[:10]
            env_id = f"cloud-{digest}"
        if not _ENV_ID_RE.fullmatch(env_id):
            raise EnvironmentsStoreError(400, "INVALID_ENV_ID", "Invalid env_id")

        label = str(payload.get("label") or f"{spec.username}@{spec.host}").strip()[:80]
        ssh_dict = {
            "host": spec.host,
            "port": spec.port,
            "username": spec.username,
            "known_hosts_path": str(spec.known_hosts_path),
            "ssh_identity_path": str(spec.ssh_identity_path) if spec.ssh_identity_path else None,
            "expected_host_key_sha256": spec.expected_host_key_sha256,
            "remote_install_dir": spec.remote_install_dir,
            "role": spec.role,
            "cvm_platform": cvm_platform,
            "requested_attestation": attestation_verified,
        }
        desktop_state = {
            "supported": False,
            "transport": "unsupported",
            "viewport": {"width": 1280, "height": 800, "scale": 1},
            "frame": None,
            "input_seq": 0,
            "last_input_receipt": None,
        }
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO environments (
                    env_id, kind, label, status, os_name, arch,
                    security_tier_json, capabilities_json, ssh_spec_json,
                    paired_device_id, install_job_id, remote_desktop_json,
                    last_probed_at, updated_at
                )
                VALUES (?, 'cloud_pc', ?, 'imported', NULL, NULL, ?, ?, ?, NULL, NULL, ?, NULL, ?)
                ON CONFLICT(env_id) DO UPDATE SET
                    label = excluded.label,
                    ssh_spec_json = excluded.ssh_spec_json,
                    updated_at = excluded.updated_at
                """,
                (
                    env_id,
                    label,
                    json.dumps(initial_tier, ensure_ascii=False),
                    json.dumps({"shell": False, "files": False, "browser": False, "gui": False}),
                    json.dumps(ssh_dict, ensure_ascii=False),
                    json.dumps(desktop_state, ensure_ascii=False),
                    now,
                ),
            )
            self._conn.commit()
        return self.get_environment(env_id)

    def probe_cloud_pc(self, env_id: str, *, observed_host_key_sha256: str | None = None,
                       attestation_report_verified: bool | None = None) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["kind"] != "cloud_pc" or not env.get("ssh_config"):
            raise EnvironmentsStoreError(400, "NOT_CLOUD_PC", "Target environment is not an imported Cloud PC")
        ssh_cfg = env["ssh_config"]
        spec = self._build_spec(ssh_cfg)
        try:
            pin_info = verify_ssh_host_key_pinning(
                spec,
                observed_host_key_sha256=observed_host_key_sha256,
                runner=self._ssh_runner,
            )
        except CloudOnboardingError as exc:
            raise EnvironmentsStoreError(403, exc.code, str(exc), exc.details) from None

        probe_cmd = (
            "uname -s && uname -m && "
            "(fdesetup status 2>/dev/null || lsblk -o NAME,FSTYPE 2>/dev/null || true) && "
            "(command -v Xvfb x11vnc wayvnc >/dev/null 2>&1 && echo GUI_SUPPORTED || echo GUI_UNSUPPORTED)"
        )
        res = self._ssh_runner(build_strict_ssh_argv(spec, probe_cmd), timeout=15.0)
        if res.returncode != 0:
            raise EnvironmentsStoreError(
                502,
                "E_REMOTE_PROBE_FAILED",
                f"Remote SSH probe failed: {(res.stderr or '').strip() or f'rc={res.returncode}'}",
            )
        stdout = res.stdout or ""
        lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
        remote_os = (lines[0] if lines else "linux").lower()
        remote_arch = (lines[1] if len(lines) > 1 else "x86_64").lower()
        out_lower = stdout.lower()
        gui_supported = "gui_supported" in out_lower and "gui_unsupported" not in out_lower

        cvm_platform = ssh_cfg.get("cvm_platform")
        attested = bool(attestation_report_verified) if attestation_report_verified is not None else False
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
                cvm_platform=cvm_platform,
                hardware_cvm_attestation_verified=attested,
            )
            gui_supported = True
        else:
            has_luks = "crypto_luks" in out_lower or "dm-crypt" in out_lower or "luks" in out_lower
            has_cvm_dev = "/dev/sev-guest" in out_lower or "/dev/tdx_guest" in out_lower or "cvm_attested=1" in out_lower
            tier_cls = classify_security_tier(
                {"os_name": "linux", "arch": remote_arch},
                host_kind="hardware_cvm" if (cvm_platform in ("amd_sev_snp", "intel_tdx") or has_cvm_dev) else "generic_vps",
                cvm_platform=cvm_platform or ("amd_sev_snp" if has_cvm_dev else None),
                hardware_cvm_attestation_verified=bool(attested or ("cvm_attested=1" in out_lower)),
                vps_disk_encrypted=has_luks,
                vps_ssh_pinned=bool(pin_info.get("pinned")),
            )

        caps = {
            "shell": True,
            "files": True,
            "browser": gui_supported or ("wpe" in out_lower or "chromium" in out_lower),
            "gui": gui_supported,
        }
        desktop = env["remote_desktop"]
        desktop["supported"] = gui_supported
        desktop["transport"] = "framebuffer_http" if gui_supported else "unsupported"
        now = _utc_now_iso()
        new_status = env["status"] if env["status"] in ("ready", "running", "stopped") else "probed"
        with self._lock:
            self._conn.execute(
                """
                UPDATE environments
                SET status = ?, os_name = ?, arch = ?, security_tier_json = ?,
                    capabilities_json = ?, remote_desktop_json = ?,
                    last_probed_at = ?, updated_at = ?
                WHERE env_id = ?
                """,
                (
                    new_status,
                    remote_os,
                    remote_arch,
                    json.dumps(_tier_payload(tier_cls), ensure_ascii=False),
                    json.dumps(caps),
                    json.dumps(desktop, ensure_ascii=False),
                    now,
                    now,
                    env["env_id"],
                ),
            )
            self._conn.commit()
        out = self.get_environment(env["env_id"])
        out["pin_info"] = pin_info
        return out

    def install_cloud_pc(self, env_id: str, *, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["kind"] != "cloud_pc" or not env.get("ssh_config"):
            raise EnvironmentsStoreError(400, "NOT_CLOUD_PC", "Target environment is not a Cloud PC")
        body = dict(payload or {})
        spec = self._build_spec(env["ssh_config"])
        try:
            install_res = self.cloud.import_and_install_host(
                spec,
                observed_host_key_sha256=body.get("observed_host_key_sha256"),
                device_public_key_pem=body.get("device_public_key_pem"),
                principal=str(body.get("principal") or "local-owner"),
                profile=str(body.get("profile") or "default"),
                health_probe_cmd=body.get("health_probe_cmd"),
                require_health_ok=bool(body.get("require_health_ok", False)),
            )
        except CloudOnboardingError as exc:
            status = 403 if "SSH_HOST_KEY" in exc.code else 502
            raise EnvironmentsStoreError(status, exc.code, str(exc), exc.details) from None

        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE environments
                SET status = 'ready',
                    install_job_id = COALESCE(?, install_job_id),
                    paired_device_id = COALESCE(?, paired_device_id),
                    capabilities_json = json_set(capabilities_json, '$.shell', json('true'), '$.files', json('true')),
                    updated_at = ?
                WHERE env_id = ?
                """,
                (
                    install_res.get("job_id"),
                    install_res.get("paired_device_id"),
                    now,
                    env["env_id"],
                ),
            )
            self._conn.commit()
        updated = self.get_environment(env["env_id"])
        updated["install_result"] = install_res
        return updated

    def start_cloud_pc(self, env_id: str) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["status"] not in ("ready", "running", "stopped"):
            raise EnvironmentsStoreError(409, "ENV_NOT_INSTALLED", "Cloud PC must be installed before starting")
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute("UPDATE environments SET status = 'running', updated_at = ? WHERE env_id = ?", (now, env["env_id"]))
            self._conn.commit()
        return self.get_environment(env["env_id"])

    def stop_cloud_pc(self, env_id: str) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["status"] not in ("ready", "running", "stopped"):
            raise EnvironmentsStoreError(409, "ENV_NOT_RUNNING", "Cloud PC is not started")
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute("UPDATE environments SET status = 'stopped', updated_at = ? WHERE env_id = ?", (now, env["env_id"]))
            self._conn.commit()
        return self.get_environment(env["env_id"])

    def pair_cloud_pc(self, env_id: str, *, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["kind"] != "cloud_pc" or env["status"] not in ("ready", "running", "stopped"):
            raise EnvironmentsStoreError(409, "ENV_NOT_READY_FOR_PAIR", "Install/probe Cloud PC before pairing")
        body = dict(payload or {})
        dev_id = str(body.get("device_id") or env.get("paired_device_id") or f"dev-{env['env_id']}")
        pub_pem = body.get("device_public_key_pem")
        if pub_pem is None:
            # Generate an ephemeral ECDSA/ed25519 placeholder public key if caller didn't pass one,
            # or register via attestation registry cleanly when valid PEM is supplied.
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            priv = ec.generate_private_key(ec.SECP256R1())
            pub_pem = priv.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        if self.cloud._attestation.get_device(dev_id) is None:
            self.cloud._attestation.register_device(
                device_id=dev_id,
                principal=str(body.get("principal") or "local-owner"),
                profile=str(body.get("profile") or "default"),
                workspace_id=f"ws-{env['env_id']}",
                algorithm=str(body.get("device_algorithm") or "ecdsa-p256"),
                public_key_pem=pub_pem,
                key_backing="keychain_software_fallback",
                entitlement_verified=False,
                label=env["label"],
            )
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE environments SET paired_device_id = ?, updated_at = ? WHERE env_id = ?",
                (dev_id, now, env["env_id"]),
            )
            self._conn.commit()
        return self.get_environment(env["env_id"])

    def rollback_cloud_pc(self, env_id: str) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["kind"] != "cloud_pc" or not env.get("ssh_config"):
            raise EnvironmentsStoreError(400, "NOT_CLOUD_PC", "Target environment is not a Cloud PC")
        job_id = env.get("install_job_id")
        if not job_id:
            raise EnvironmentsStoreError(409, "NO_INSTALL_JOB", "No install job recorded for rollback")
        spec = self._build_spec(env["ssh_config"])
        try:
            res = self.cloud.rollback_install_job(spec, job_id)
        except CloudOnboardingError as exc:
            raise EnvironmentsStoreError(502, exc.code, str(exc), exc.details) from None
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE environments SET status = 'rolled_back', updated_at = ? WHERE env_id = ?",
                (now, env["env_id"]),
            )
            self._conn.commit()
        return {"ok": True, "env_id": env["env_id"], "rollback": res}

    def remove_cloud_pc(self, env_id: str) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if env["env_id"] == "local":
            raise EnvironmentsStoreError(400, "CANNOT_REMOVE_LOCAL", "Local environment cannot be removed")
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute("DELETE FROM environments WHERE env_id = ?", (env["env_id"],))
            self._conn.execute(
                "UPDATE sync_config SET active_environment_id = CASE WHEN active_environment_id = ? THEN 'local' ELSE active_environment_id END, version = version + 1, updated_at = ? WHERE id = 1",
                (env["env_id"], now),
            )
            self._conn.commit()
        return {"ok": True, "env_id": env["env_id"], "removed": True}

    def revoke_paired_device(self, device_id: str, *, reason: str = "user_revoked") -> dict[str, Any]:
        did = str(device_id or "").strip()
        if not did:
            raise EnvironmentsStoreError(400, "INVALID_DEVICE_ID", "device_id is required")
        dev = self.cloud._attestation.get_device(did)
        if dev is None:
            raise EnvironmentsStoreError(404, "DEVICE_NOT_FOUND", f"Device '{did}' not found")
        revoked = self.cloud._attestation.revoke_device(did, reason=reason)
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE environments SET paired_device_id = NULL, updated_at = ? WHERE paired_device_id = ?",
                (now, did),
            )
            self._conn.commit()
        return {"ok": True, "device": revoked.to_dict()}

    # --- Remote Desktop Viewport + Frame & Input Readback ---

    def get_desktop(self, env_id: str) -> dict[str, Any]:
        env = self.get_environment(env_id)
        desktop = env["remote_desktop"]
        if not env["capabilities"].get("gui"):
            return {
                "env_id": env["env_id"],
                "supported": False,
                "reason": "GUI_UNSUPPORTED_HEADLESS",
                "transport": "unsupported",
                "viewport": desktop.get("viewport"),
                "frame": None,
                "last_input_receipt": None,
            }
        return {
            "env_id": env["env_id"],
            "supported": True,
            "reason": None,
            "transport": desktop.get("transport", "framebuffer_http"),
            "viewport": desktop.get("viewport"),
            "frame": desktop.get("frame"),
            "input_seq": desktop.get("input_seq", 0),
            "last_input_receipt": desktop.get("last_input_receipt"),
        }

    def push_desktop_frame(self, env_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if not env["capabilities"].get("gui"):
            raise EnvironmentsStoreError(409, "GUI_UNSUPPORTED", "Remote desktop GUI is not supported on this headless environment")
        width = int(payload.get("width") or env["remote_desktop"]["viewport"]["width"])
        height = int(payload.get("height") or env["remote_desktop"]["viewport"]["height"])
        if width < 64 or height < 64 or width > 7680 or height > 4320:
            raise EnvironmentsStoreError(400, "INVALID_VIEWPORT", "Viewport dimensions out of range")
        mime_type = str(payload.get("mime_type") or "image/png").strip()
        if mime_type not in ("image/png", "image/jpeg", "image/webp", "image/svg+xml"):
            raise EnvironmentsStoreError(400, "INVALID_FRAME_MIME", "Unsupported frame mime_type")
        raw_data = str(payload.get("frame_b64") or payload.get("content") or "")
        if not raw_data:
            raise EnvironmentsStoreError(400, "INVALID_FRAME", "frame_b64 or content is required")
        digest = hashlib.sha256(raw_data.encode("utf-8")).hexdigest()
        desktop = env["remote_desktop"]
        prev_seq = int((desktop.get("frame") or {}).get("frame_seq") or 0)
        next_seq = prev_seq + 1
        now = _utc_now_iso()
        desktop["viewport"] = {"width": width, "height": height, "scale": int(payload.get("scale") or 1)}
        desktop["frame"] = {
            "frame_seq": next_seq,
            "mime_type": mime_type,
            "width": width,
            "height": height,
            "content_sha256": digest,
            "byte_length": len(raw_data),
            "preview_data": raw_data[:16384] if len(raw_data) <= 16384 else None,
            "updated_at": now,
        }
        with self._lock:
            self._conn.execute(
                "UPDATE environments SET remote_desktop_json = ?, updated_at = ? WHERE env_id = ?",
                (json.dumps(desktop, ensure_ascii=False), now, env["env_id"]),
            )
            self._conn.commit()
        return self.get_desktop(env["env_id"])

    def send_desktop_input(self, env_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        env = self.get_environment(env_id)
        if not env["capabilities"].get("gui"):
            raise EnvironmentsStoreError(409, "GUI_UNSUPPORTED", "Remote desktop input rejected on headless environment")
        ev_type = str(payload.get("type") or "").strip().lower()
        if ev_type not in ("click", "move", "key", "text", "scroll"):
            raise EnvironmentsStoreError(400, "INVALID_INPUT_EVENT", "Input type must be click, move, key, text, or scroll")
        desktop = env["remote_desktop"]
        vp = desktop["viewport"]
        echo: dict[str, Any] = {"type": ev_type}
        if ev_type in ("click", "move", "scroll"):
            try:
                x = float(payload["x"])
                y = float(payload["y"])
            except (KeyError, TypeError, ValueError):
                raise EnvironmentsStoreError(400, "INVALID_COORDS", "Numeric x and y coordinates are required") from None
            if x < 0 or y < 0 or x > vp["width"] or y > vp["height"]:
                raise EnvironmentsStoreError(400, "COORDS_OUT_OF_BOUNDS", f"Coordinates ({x}, {y}) outside viewport {vp['width']}x{vp['height']}")
            echo["x"] = x
            echo["y"] = y
            if ev_type == "click":
                echo["button"] = str(payload.get("button") or "left")
        elif ev_type == "key":
            key = str(payload.get("key") or "").strip()
            if not key:
                raise EnvironmentsStoreError(400, "INVALID_KEY", "key is required")
            echo["key"] = key[:64]
        elif ev_type == "text":
            text = str(payload.get("text") or "")
            if not text or len(text) > 1000:
                raise EnvironmentsStoreError(400, "INVALID_TEXT", "text (1-1000 chars) is required")
            echo["text_length"] = len(text)
            echo["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

        adapter_ack = None
        if self._desktop_input_handler is not None:
            adapter_ack = self._desktop_input_handler(env["env_id"], dict(payload))

        next_input_seq = int(desktop.get("input_seq") or 0) + 1
        frame_seq = int((desktop.get("frame") or {}).get("frame_seq") or 0)
        now = _utc_now_iso()
        receipt = {
            "input_seq": next_input_seq,
            "client_seq": payload.get("client_seq"),
            "acked": True,
            "echo": echo,
            "adapter_ack": adapter_ack,
            "frame_seq_at_input": frame_seq,
            "timestamp": now,
        }
        desktop["input_seq"] = next_input_seq
        desktop["last_input_receipt"] = receipt
        with self._lock:
            self._conn.execute(
                "UPDATE environments SET remote_desktop_json = ?, updated_at = ? WHERE env_id = ?",
                (json.dumps(desktop, ensure_ascii=False), now, env["env_id"]),
            )
            self._conn.commit()
        return {"ok": True, "env_id": env["env_id"], "receipt": receipt, "desktop": self.get_desktop(env["env_id"])}

    # --- Reconnectable Background Run Continuity ---

    def start_run(self, env_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        env = self.get_environment(env_id)
        title = str(payload.get("title") or payload.get("command") or "Background Run").strip()[:160]
        client_session_id = str(payload.get("client_session_id") or f"client-{secrets.token_hex(4)}").strip()[:80]
        run_id = str(payload.get("run_id") or f"run-{secrets.token_hex(6)}").strip()
        now = _utc_now_iso()
        events = [{"seq": 1, "ts": now, "kind": "started", "message": f"Started on {env['env_id']}: {title}"}]
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO env_runs (run_id, env_id, title, status, seq, client_session_id, client_connected, events_json, started_at, updated_at)
                VALUES (?, ?, ?, 'running', 1, ?, 1, ?, ?, ?)
                """,
                (run_id, env["env_id"], title, client_session_id, json.dumps(events, ensure_ascii=False), now, now),
            )
            self._conn.commit()
        return self.get_run(env["env_id"], run_id)

    def get_run(self, env_id: str, run_id: str, *, since_seq: int = 0) -> dict[str, Any]:
        self.get_environment(env_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM env_runs WHERE run_id = ? AND env_id = ?",
                (run_id, env_id),
            ).fetchone()
        if row is None:
            raise EnvironmentsStoreError(404, "RUN_NOT_FOUND", f"Run '{run_id}' not found in '{env_id}'")
        all_events = json.loads(row["events_json"])
        filtered = [e for e in all_events if int(e.get("seq", 0)) > int(since_seq)]
        return {
            "run_id": row["run_id"],
            "env_id": row["env_id"],
            "title": row["title"],
            "status": row["status"],
            "seq": row["seq"],
            "client_session_id": row["client_session_id"],
            "client_connected": bool(row["client_connected"]),
            "events": filtered,
            "total_events": len(all_events),
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
        }

    def append_run_event(self, env_id: str, run_id: str, *, kind: str = "progress", message: str = "") -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM env_runs WHERE run_id = ? AND env_id = ?",
                (run_id, env_id),
            ).fetchone()
            if row is None:
                raise EnvironmentsStoreError(404, "RUN_NOT_FOUND", f"Run '{run_id}' not found")
            if row["status"] != "running":
                raise EnvironmentsStoreError(409, "RUN_NOT_ACTIVE", "Run is not active")
            events = json.loads(row["events_json"])
            next_seq = int(row["seq"]) + 1
            now = _utc_now_iso()
            events.append({"seq": next_seq, "ts": now, "kind": str(kind)[:32], "message": str(message)[:1000]})
            self._conn.execute(
                "UPDATE env_runs SET seq = ?, events_json = ?, updated_at = ? WHERE run_id = ?",
                (next_seq, json.dumps(events, ensure_ascii=False), now, run_id),
            )
            self._conn.commit()
        return self.get_run(env_id, run_id)

    def disconnect_client(self, env_id: str, run_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM env_runs WHERE run_id = ? AND env_id = ?",
                (run_id, env_id),
            ).fetchone()
            if row is None:
                raise EnvironmentsStoreError(404, "RUN_NOT_FOUND", f"Run '{run_id}' not found")
            now = _utc_now_iso()
            # Run stays 'running' on the execution environment even while client disconnects!
            self._conn.execute(
                "UPDATE env_runs SET client_connected = 0, updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            self._conn.commit()
        return self.get_run(env_id, run_id)

    def reconnect_client(self, env_id: str, run_id: str, *, client_session_id: str | None = None, since_seq: int = 0) -> dict[str, Any]:
        new_cid = str(client_session_id or f"client-{secrets.token_hex(4)}").strip()[:80]
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM env_runs WHERE run_id = ? AND env_id = ?",
                (run_id, env_id),
            ).fetchone()
            if row is None:
                raise EnvironmentsStoreError(404, "RUN_NOT_FOUND", f"Run '{run_id}' not found")
            events = json.loads(row["events_json"])
            next_seq = int(row["seq"]) + 1
            now = _utc_now_iso()
            events.append({"seq": next_seq, "ts": now, "kind": "reconnected", "message": f"Client {new_cid} reconnected"})
            self._conn.execute(
                "UPDATE env_runs SET client_connected = 1, client_session_id = ?, seq = ?, events_json = ?, updated_at = ? WHERE run_id = ?",
                (new_cid, next_seq, json.dumps(events, ensure_ascii=False), now, run_id),
            )
            self._conn.commit()
        return self.get_run(env_id, run_id, since_seq=since_seq)

    def stop_run(self, env_id: str, run_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM env_runs WHERE run_id = ? AND env_id = ?",
                (run_id, env_id),
            ).fetchone()
            if row is None:
                raise EnvironmentsStoreError(404, "RUN_NOT_FOUND", f"Run '{run_id}' not found")
            events = json.loads(row["events_json"])
            next_seq = int(row["seq"]) + 1
            now = _utc_now_iso()
            events.append({"seq": next_seq, "ts": now, "kind": "stopped", "message": "Stopped by user"})
            self._conn.execute(
                "UPDATE env_runs SET status = 'stopped', seq = ?, events_json = ?, updated_at = ? WHERE run_id = ?",
                (next_seq, json.dumps(events, ensure_ascii=False), now, run_id),
            )
            self._conn.commit()
        return self.get_run(env_id, run_id)

    # --- Cross-Client Config Sync (Mac / iOS / Web single backend state) ---

    def get_sync_state(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sync_config WHERE id = 1").fetchone()
            return {
                "version": row["version"],
                "active_environment_id": row["active_environment_id"],
                "appearance": {
                    "theme_mode": row["theme_mode"],
                    "color_theme": row["color_theme"],
                    "presentation_mode": row["presentation_mode"],
                    "font_id": row["font_id"],
                },
                "last_client_surface": row["last_client_surface"],
                "updated_at": row["updated_at"],
            }

    def update_sync_state(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        client_surface = str(payload.get("client_surface") or "desktop_web").strip().lower()
        if client_surface not in _CLIENT_SURFACES:
            raise EnvironmentsStoreError(400, "INVALID_CLIENT_SURFACE", "client_surface must be desktop_web, macos_native, or ios_native")
        expected_version = payload.get("expected_version")
        with self._lock:
            row = self._conn.execute("SELECT * FROM sync_config WHERE id = 1").fetchone()
            if expected_version is not None:
                if type(expected_version) is not int or expected_version < 0:
                    raise EnvironmentsStoreError(400, "INVALID_INPUT", "expected_version must be nonnegative integer")
                if expected_version != row["version"]:
                    raise EnvironmentsStoreError(
                        409,
                        "VERSION_CONFLICT",
                        "Settings sync state changed on another client; reload first",
                        self.get_sync_state(),
                    )
            active_env = row["active_environment_id"]
            if "active_environment_id" in payload and payload["active_environment_id"] is not None:
                target_env = self.get_environment(str(payload["active_environment_id"]))
                active_env = target_env["env_id"]

            appearance = payload.get("appearance") if isinstance(payload.get("appearance"), Mapping) else {}
            theme_mode = str(appearance.get("theme_mode") or row["theme_mode"]).strip().lower()
            if theme_mode not in ("system", "light", "dark"):
                raise EnvironmentsStoreError(400, "INVALID_THEME_MODE", "theme_mode must be system, light, or dark")
            color_theme = str(appearance.get("color_theme") or row["color_theme"]).strip().lower()
            if color_theme not in ("mist-blue", "quiet-violet"):
                raise EnvironmentsStoreError(400, "INVALID_COLOR_THEME", "color_theme must be mist-blue or quiet-violet")
            pres_mode = str(appearance.get("presentation_mode") or row["presentation_mode"]).strip().lower()
            if pres_mode not in ("normal", "performance"):
                raise EnvironmentsStoreError(400, "INVALID_PRESENTATION_MODE", "presentation_mode must be normal or performance")
            font_id = str(appearance.get("font_id") or row["font_id"]).strip().lower()
            if font_id not in ("sys", "round", "kai"):
                raise EnvironmentsStoreError(400, "INVALID_FONT", "font_id must be sys, round, or kai")

            now = _utc_now_iso()
            self._conn.execute(
                """
                UPDATE sync_config
                SET version = version + 1,
                    active_environment_id = ?,
                    theme_mode = ?,
                    color_theme = ?,
                    presentation_mode = ?,
                    font_id = ?,
                    last_client_surface = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (active_env, theme_mode, color_theme, pres_mode, font_id, client_surface, now),
            )
            self._conn.commit()
        return self.get_sync_state()
