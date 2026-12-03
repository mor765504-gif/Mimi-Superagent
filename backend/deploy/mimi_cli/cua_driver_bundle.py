"""Pinned Cua Driver delivery, diagnostics, permissions, and lifecycle for Mimi.

VNext17 W08 / Seam-4 closure:
- Pins official trycua/cua ``cua-driver-rs`` release >= 0.20.0 with exact
  per-platform SHA-256 digests, MIT license, and third-party notices.
- Delivers Cua Driver into Mimi's isolated runtime (``<runtime_root>/cua-driver``
  and ``<runtime_root>/bin/cua-driver``) without requiring manual user PATH
  modifications or mutating ``/Applications`` / ``~/.local/bin``.
- Resolves ``HERMES_CUA_DRIVER_CMD`` deterministically under Finder/Dock narrow
  PATH while preserving Hermes's fail-closed override semantics.
- Performs honest, read-only macOS Accessibility & Screen Recording diagnostics
  with guided recovery (never bypasses OS TCC permissions).
- Supports atomic upgrade, rollback, clean uninstall, and ownership-verified
  daemon stop without terminating unrelated user processes.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager, suppress
import ctypes
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform as _platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
import urllib.error
import urllib.request
import zipfile

UPSTREAM_REPO = "trycua/cua"
PINNED_VERSION = "0.62.1"
PINNED_TAG = f"cua-driver-rs-v{PINNED_VERSION}"
PINNED_COMMIT = "3f69010ccd901a04ecf7b009b2b95400c3cb4ab8"
PINNED_RELEASE_DATE = "2026-11-26"
PINNED_LICENSE = "MIT"
PINNED_LICENSE_FILE = "LICENSE.md"
PINNED_COPYRIGHT = "Copyright (c) 2025 Cua AI, Inc."
PINNED_SHA256SUMS_SHA256 = "2676897f69c49d937b0fd0652c106f23234e910d78228286b456b2dcf781a726"

MIN_CONTRACT_VERSION: Tuple[int, int, int] = (0, 20, 0)
REQUIRED_MANIFEST_ARGS: Dict[str, frozenset[str]] = {
    "mcp": frozenset({"--socket", "--grant"}),
    "serve": frozenset({
        "--socket",
        "--permission-mode",
        "--capability-manifest",
        "--approve-capability-manifest",
        "--embedded",
    }),
    "stop": frozenset({"--socket"}),
}

CUA_DRIVER_CMD_ENV = "HERMES_CUA_DRIVER_CMD"
CUA_TELEMETRY_ENV = "CUA_DRIVER_RS_TELEMETRY_ENABLED"
CUA_DRIVER_BUNDLE_ID = "com.trycua.driver"
CUA_DRIVER_TEAM_IDS: Tuple[str, ...] = ("4YEC26S9KF", "YCK386LBJ7")

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?")
_SAFE_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$")
_SECRET_ENV_PATTERNS = (
    "API_KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "BEARER",
)
_RELEASE_BASE_URL = f"https://github.com/{UPSTREAM_REPO}/releases/download/{PINNED_TAG}"

# Exact upstream assets verified against trycua/cua release-manifest.json and SHA256SUMS
# for tag cua-driver-rs-v0.62.1 (commit 3f69010ccd901a04ecf7b009b2b95400c3cb4ab8).
# Honest verification discipline: only darwin-arm64 was executed on real hardware in this run.
RELEASE_ASSETS: Dict[str, Dict[str, Any]] = {
    "darwin-arm64": {
        "os": "darwin",
        "arch": "arm64",
        "asset_name": f"cua-driver-rs-{PINNED_VERSION}-darwin-universal.tar.gz",
        "url": f"{_RELEASE_BASE_URL}/cua-driver-rs-{PINNED_VERSION}-darwin-universal.tar.gz",
        "sha256": "62101fc3245f532face891649ec3b803f0b6c96a78ffefa6602e45fcc315f815",
        "bytes": 70861638,
        "format": "tar.gz",
        "contains_app_bundle": True,
        "support_tier": "verified",
        "verified_on": "Apple Silicon macOS (darwin arm64, Kernel 27.2.0)",
        "notes": "Universal Mach-O (arm64 + x86_64) signed CuaDriver.app (com.trycua.driver, Team YCK386LBJ7).",
    },
    "darwin-x86_64": {
        "os": "darwin",
        "arch": "x86_64",
        "asset_name": f"cua-driver-rs-{PINNED_VERSION}-darwin-universal.tar.gz",
        "url": f"{_RELEASE_BASE_URL}/cua-driver-rs-{PINNED_VERSION}-darwin-universal.tar.gz",
        "sha256": "62101fc3245f532face891649ec3b803f0b6c96a78ffefa6602e45fcc315f815",
        "bytes": 70861638,
        "format": "tar.gz",
        "contains_app_bundle": True,
        "support_tier": "declared_unverified",
        "verified_on": None,
        "notes": "Upstream universal archive includes x86_64 slice; not executed on Intel macOS in this run.",
    },
    "linux-arm64": {
        "os": "linux",
        "arch": "arm64",
        "asset_name": f"cua-driver-rs-{PINNED_VERSION}-linux-arm64.tar.gz",
        "url": f"{_RELEASE_BASE_URL}/cua-driver-rs-{PINNED_VERSION}-linux-arm64.tar.gz",
        "sha256": "c978fead29507cad468302f2afac7805fed26bf7856009f0daf1e623b861db23",
        "bytes": 28375338,
        "format": "tar.gz",
        "contains_app_bundle": False,
        "support_tier": "declared_unverified",
        "verified_on": None,
        "notes": "Upstream Linux alpha prebuilt; not executed on Linux arm64 in this run.",
    },
    "linux-x86_64": {
        "os": "linux",
        "arch": "x86_64",
        "asset_name": f"cua-driver-rs-{PINNED_VERSION}-linux-x86_64.tar.gz",
        "url": f"{_RELEASE_BASE_URL}/cua-driver-rs-{PINNED_VERSION}-linux-x86_64.tar.gz",
        "sha256": "c708658d5baaa0e4276ad575fb8525c07aff0bc1460050d600540c2abdfe6a9c",
        "bytes": 30478494,
        "format": "tar.gz",
        "contains_app_bundle": False,
        "support_tier": "declared_unverified",
        "verified_on": None,
        "notes": "Upstream Linux alpha prebuilt; not executed on Linux x86_64 in this run.",
    },
    "windows-arm64": {
        "os": "windows",
        "arch": "arm64",
        "asset_name": f"cua-driver-rs-{PINNED_VERSION}-windows-arm64.zip",
        "url": f"{_RELEASE_BASE_URL}/cua-driver-rs-{PINNED_VERSION}-windows-arm64.zip",
        "sha256": "fd8d8680ccbd4b9ce84558589e494e428652a9fdc7cbeddfa3f09369bd4990d5",
        "bytes": 30460240,
        "format": "zip",
        "contains_app_bundle": False,
        "support_tier": "declared_unverified",
        "verified_on": None,
        "notes": "Upstream Windows prebuilt; not executed on Windows arm64 in this run.",
    },
    "windows-x86_64": {
        "os": "windows",
        "arch": "x86_64",
        "asset_name": f"cua-driver-rs-{PINNED_VERSION}-windows-x86_64.zip",
        "url": f"{_RELEASE_BASE_URL}/cua-driver-rs-{PINNED_VERSION}-windows-x86_64.zip",
        "sha256": "8acaf2517f73ab5f759343fea34096aa3d6b2d8047ff05025073f59636418828",
        "bytes": 32722272,
        "format": "zip",
        "contains_app_bundle": False,
        "support_tier": "declared_unverified",
        "verified_on": None,
        "notes": "Upstream Windows prebuilt; not executed on Windows x86_64 in this run.",
    },
}

# Verified directly from THIRD_PARTY_NOTICES.md inside cua-driver-rs-0.62.1-darwin-universal.tar.gz
THIRD_PARTY_NOTICES: Tuple[Dict[str, str], ...] = (
    {
        "name": "trope-cua",
        "url": "https://github.com/voctory/trope-cua",
        "license": "MIT",
        "copyright": "Copyright (c) 2026 Victor Vannara",
    },
    {
        "name": "Interface-Agent",
        "url": "https://github.com/francedot/Interface-Agent",
        "license": "MIT",
        "copyright": "Copyright (c) 2024 Francesco Bonacci",
    },
    {
        "name": "yabai",
        "url": "https://github.com/koekeishiya/yabai",
        "license": "MIT",
        "copyright": "Copyright (c) 2019 Asmund Vikane",
    },
    {
        "name": "QuickJS-ng",
        "url": "https://github.com/quickjs-ng/quickjs",
        "license": "MIT",
        "copyright": "Copyright (c) 2017-2026 Fabrice Bellard et al.",
    },
    {
        "name": "rquickjs",
        "url": "https://github.com/DelSkayn/rquickjs",
        "license": "MIT",
        "copyright": "Copyright (c) 2020 Mees Delzenne; 2025 Rquickjs Contributors",
    },
    {
        "name": "T3 Code",
        "url": "https://github.com/pingdotgg/t3code",
        "license": "MIT",
        "copyright": "Copyright (c) 2026 T3 Tools Inc.",
    },
)


def current_platform_key(
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> str:
    """Return normalized ``<os>-<arch>`` key (e.g. ``darwin-arm64``)."""
    raw_sys = (system or _platform.system() or "").strip().lower()
    if raw_sys in ("darwin", "macos"):
        os_name = "darwin"
    elif raw_sys == "linux":
        os_name = "linux"
    elif raw_sys in ("windows", "win32"):
        os_name = "windows"
    else:
        os_name = raw_sys or "unknown"

    raw_arch = (machine or _platform.machine() or "").strip().lower()
    if raw_arch in ("arm64", "aarch64"):
        arch_name = "arm64"
    elif raw_arch in ("x86_64", "amd64"):
        arch_name = "x86_64"
    else:
        arch_name = raw_arch or "unknown"
    return f"{os_name}-{arch_name}"


def asset_for_platform(platform_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    key = platform_key or current_platform_key()
    spec = RELEASE_ASSETS.get(key)
    return dict(spec, platform_key=key) if spec is not None else None


def dependency_inventory() -> Dict[str, Any]:
    """Return the pinned Cua Driver dependency, license, and platform inventory."""
    return {
        "component": "cua-driver",
        "upstream_repo": UPSTREAM_REPO,
        "pinned_version": PINNED_VERSION,
        "pinned_tag": PINNED_TAG,
        "pinned_commit": PINNED_COMMIT,
        "pinned_release_date": PINNED_RELEASE_DATE,
        "minimum_contract_version": ".".join(str(x) for x in MIN_CONTRACT_VERSION),
        "license": PINNED_LICENSE,
        "license_file": PINNED_LICENSE_FILE,
        "copyright": PINNED_COPYRIGHT,
        "sha256sums_sha256": PINNED_SHA256SUMS_SHA256,
        "macos_bundle_id": CUA_DRIVER_BUNDLE_ID,
        "macos_team_ids": list(CUA_DRIVER_TEAM_IDS),
        "third_party_notices": [dict(item) for item in THIRD_PARTY_NOTICES],
        "platform_assets": {k: dict(v) for k, v in RELEASE_ASSETS.items()},
        "verified_platforms": sorted(
            k for k, v in RELEASE_ASSETS.items() if v.get("support_tier") == "verified"
        ),
        "declared_unverified_platforms": sorted(
            k for k, v in RELEASE_ASSETS.items() if v.get("support_tier") != "verified"
        ),
    }


def sanitized_driver_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Build a child env for ``cua-driver`` with provider secrets stripped and telemetry off."""
    source = os.environ if base_env is None else base_env
    cleaned: Dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        if any(pat in upper for pat in _SECRET_ENV_PATTERNS):
            continue
        cleaned[key] = str(value)
    cleaned.setdefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    cleaned[CUA_TELEMETRY_ENV] = "0"
    return cleaned


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: Dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(tmp):
            with suppress(OSError):
                os.unlink(tmp)


def _atomic_symlink(target: str, link_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = link_path.parent / f".{link_path.name}.{os.urandom(8).hex()}"
    try:
        os.symlink(target, tmp)
        os.replace(tmp, link_path)
    finally:
        if tmp.is_symlink() or tmp.exists():
            with suppress(OSError):
                tmp.unlink()


def _ensure_private_dir(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError(f"cua_driver_symlink_directory_refused: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise ValueError(f"cua_driver_private_directory_required: {path}")
    if st.st_mode & 0o077:
        os.chmod(path, 0o700)
    return path


def _driver_store_root(runtime_root: Path) -> Path:
    return Path(runtime_root).expanduser().resolve() / "cua-driver"


def _runtime_bin_link(runtime_root: Path) -> Path:
    name = "cua-driver.exe" if sys.platform == "win32" else "cua-driver"
    return Path(runtime_root).expanduser().resolve() / "bin" / name


@contextmanager
def _driver_lock(runtime_root: Path):
    store = _ensure_private_dir(_driver_store_root(runtime_root))
    lock_path = store / ".install.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("cua_driver_lock_unsafe")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("cua_driver_operation_in_progress") from exc
        yield store
    finally:
        os.close(fd)


def _runtime_root_from_mimi_root(mimi_root: Optional[Path]) -> Optional[Path]:
    if mimi_root is None:
        return None
    root = Path(mimi_root).expanduser().resolve()
    if (root / "cua-driver").exists() or root.name == "runtime":
        return root
    return root / "runtime"


def _executable_ok(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _has_path_sep(value: str) -> bool:
    return os.sep in value or (os.altsep is not None and os.altsep in value)


def resolve_cua_driver(
    *,
    mimi_root: Optional[Path] = None,
    override: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    include_system_fallbacks: bool = True,
) -> Dict[str, Any]:
    """Resolve ``cua-driver`` deterministically with explicit source attribution.

    Precedence:
    1. Explicit ``override`` or ``HERMES_CUA_DRIVER_CMD`` (authoritative: fails
       closed if set to an invalid path rather than silently falling back).
    2. Mimi's private isolated runtime bin (``<runtime>/bin/cua-driver``,
       ``<runtime>/cua-driver/current/...``, and ``<mimi_root>/tools/paths/cua-driver/cua-driver``).
    3. ``PATH`` and canonical upstream install directories (when ``include_system_fallbacks=True``).
    """
    source_env = os.environ if env is None else env
    configured = (override if override is not None else source_env.get(CUA_DRIVER_CMD_ENV, "")).strip()
    if configured:
        expanded = os.path.expanduser(configured)
        found = shutil.which(expanded, path=source_env.get("PATH"))
        if found:
            chosen = expanded if _has_path_sep(expanded) else found
            return {
                "found": True,
                "binary": chosen,
                "realpath": os.path.realpath(chosen),
                "source": "override" if override is not None else "env:HERMES_CUA_DRIVER_CMD",
                "authoritative_override": True,
                "error": None,
            }
        return {
            "found": False,
            "binary": None,
            "realpath": None,
            "source": "override" if override is not None else "env:HERMES_CUA_DRIVER_CMD",
            "authoritative_override": True,
            "error": f"HERMES_CUA_DRIVER_CMD does not resolve to an executable: {configured}",
        }

    candidates: List[Tuple[str, Path]] = []
    if mimi_root is not None:
        base = Path(mimi_root).expanduser()
        rt = _runtime_root_from_mimi_root(base)
        if rt is not None:
            exe_name = "cua-driver.exe" if sys.platform == "win32" else "cua-driver"
            candidates.append(("mimi_runtime_bin", rt / "bin" / exe_name))
            candidates.append((
                "mimi_runtime_current_app",
                rt / "cua-driver" / "current" / "CuaDriver.app" / "Contents" / "MacOS" / "cua-driver",
            ))
            candidates.append(("mimi_runtime_current_bin", rt / "cua-driver" / "current" / exe_name))
        if base.name != "runtime":
            candidates.append(("mimi_tools_slot", base / "tools" / "paths" / "cua-driver" / "cua-driver"))

    for source_tag, path in candidates:
        if _executable_ok(path):
            return {
                "found": True,
                "binary": str(path),
                "realpath": os.path.realpath(path),
                "source": source_tag,
                "authoritative_override": False,
                "error": None,
            }

    if include_system_fallbacks:
        path_val = source_env.get("PATH", "")
        on_path = shutil.which("cua-driver", path=path_val)
        if on_path:
            return {
                "found": True,
                "binary": on_path,
                "realpath": os.path.realpath(on_path),
                "source": "PATH",
                "authoritative_override": False,
                "error": None,
            }
        home = Path(source_env.get("HOME") or str(Path.home()))
        fallback_paths: List[Tuple[str, Path]] = []
        if sys.platform == "darwin":
            fallback_paths.extend([
                ("applications_bundle", Path("/Applications/CuaDriver.app/Contents/MacOS/cua-driver")),
                ("user_local_bin", home / ".local" / "bin" / "cua-driver"),
                ("cargo_bin", home / ".cargo" / "bin" / "cua-driver"),
                ("homebrew_arm64", Path("/opt/homebrew/bin/cua-driver")),
                ("homebrew_x86_64", Path("/usr/local/bin/cua-driver")),
            ])
        elif sys.platform == "win32":
            local_app = Path(source_env.get("LOCALAPPDATA") or str(home / "AppData" / "Local"))
            fallback_paths.extend([
                ("local_appdata", local_app / "Programs" / "Cua" / "cua-driver" / "bin" / "cua-driver.exe"),
                ("user_local_bin", home / ".local" / "bin" / "cua-driver.exe"),
            ])
        else:
            fallback_paths.extend([
                ("user_local_bin", home / ".local" / "bin" / "cua-driver"),
                ("cargo_bin", home / ".cargo" / "bin" / "cua-driver"),
                ("usr_local_bin", Path("/usr/local/bin/cua-driver")),
            ])
        for source_tag, path in fallback_paths:
            if _executable_ok(path):
                return {
                    "found": True,
                    "binary": str(path),
                    "realpath": os.path.realpath(path),
                    "source": source_tag,
                    "authoritative_override": False,
                    "error": None,
                }

    return {
        "found": False,
        "binary": None,
        "realpath": None,
        "source": "not_found",
        "authoritative_override": False,
        "error": "cua-driver is not installed in Mimi's isolated runtime or on PATH",
    }


def build_runtime_env(
    mimi_root: Path,
    base_env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Return environment updates wiring ``HERMES_CUA_DRIVER_CMD`` to Mimi's runtime."""
    env = dict(os.environ if base_env is None else base_env)
    resolved = resolve_cua_driver(mimi_root=mimi_root, env=env, include_system_fallbacks=False)
    rt = _runtime_root_from_mimi_root(mimi_root)
    if resolved["found"] and resolved["binary"]:
        env[CUA_DRIVER_CMD_ENV] = resolved["binary"]
    if rt is not None:
        bin_dir = str(rt / "bin")
        current_path = env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        parts = [p for p in current_path.split(os.pathsep) if p]
        if bin_dir not in parts:
            env["PATH"] = os.pathsep.join([bin_dir, *parts])
    env.setdefault(CUA_TELEMETRY_ENV, "0")
    return env


def verify_manifest_contract(
    binary: str,
    *,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """Probe ``<binary> manifest`` and verify Hermes's >= 0.20.0 runtime contract."""
    try:
        proc = subprocess.run(
            [binary, "manifest"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=sanitized_driver_env(),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ready": False, "version": None, "reason": f"manifest_exec_failed: {exc}", "manifest": None}

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip().splitlines()
        msg = detail[-1][:200] if detail else f"exit {proc.returncode}"
        return {"ready": False, "version": None, "reason": f"manifest_failed: {msg}", "manifest": None}

    try:
        manifest = json.loads((proc.stdout or "").strip())
    except (ValueError, TypeError):
        return {"ready": False, "version": None, "reason": "manifest_invalid_json", "manifest": None}
    if not isinstance(manifest, dict):
        return {"ready": False, "version": None, "reason": "manifest_not_object", "manifest": None}

    version_str = str(manifest.get("binary_version") or "").strip()
    match = _SEMVER_RE.fullmatch(version_str)
    if not match:
        return {"ready": False, "version": version_str or None, "reason": "manifest_version_missing", "manifest": manifest}
    ver_tuple = tuple(int(part) for part in match.groups())
    if ver_tuple < MIN_CONTRACT_VERSION:
        return {
            "ready": False,
            "version": version_str,
            "reason": f"version_below_minimum: {version_str} < {'.'.join(map(str, MIN_CONTRACT_VERSION))}",
            "manifest": manifest,
        }

    invocation = manifest.get("mcp_invocation")
    args = invocation.get("args") if isinstance(invocation, dict) else None
    if not (isinstance(args, list) and all(isinstance(a, str) for a in args)):
        return {"ready": False, "version": version_str, "reason": "manifest_missing_mcp_invocation", "manifest": manifest}

    advertised: Dict[str, set[str]] = {}
    for cmd in manifest.get("subcommands") or []:
        if isinstance(cmd, dict) and isinstance(cmd.get("name"), str):
            advertised[cmd["name"]] = {
                arg["name"]
                for arg in (cmd.get("args") or [])
                if isinstance(arg, dict) and isinstance(arg.get("name"), str)
            }
    missing = [
        f"{verb} {flag}"
        for verb, flags in REQUIRED_MANIFEST_ARGS.items()
        for flag in sorted(flags - advertised.get(verb, set()))
    ]
    if missing:
        return {
            "ready": False,
            "version": version_str,
            "reason": "manifest_missing_contract_flags: " + ", ".join(missing),
            "manifest": manifest,
        }

    return {
        "ready": True,
        "version": version_str,
        "reason": "",
        "manifest": manifest,
    }


def resolve_app_bundle(binary_path: str) -> Optional[Path]:
    """Return the enclosing ``CuaDriver.app`` bundle for *binary_path*, if any."""
    real = os.path.realpath(binary_path)
    head, marker, _ = real.partition(".app/Contents/MacOS/")
    if not marker:
        return None
    bundle = Path(head + ".app")
    exe = bundle / "Contents" / "MacOS" / "cua-driver"
    return bundle if _executable_ok(exe) else None


def verify_macos_app_signature(
    app_bundle: Path,
    *,
    allow_unsigned_test: bool = False,
) -> Dict[str, Any]:
    """Verify macOS ``CuaDriver.app`` signature, bundle ID, and official TeamIdentifier."""
    if sys.platform != "darwin":
        return {"verified": False, "skipped": True, "reason": "not_darwin", "bundle_id": None, "team_id": None}
    codesign = shutil.which("codesign") or "/usr/bin/codesign"
    if not os.access(codesign, os.X_OK):
        return {"verified": False, "skipped": False, "reason": "codesign_missing", "bundle_id": None, "team_id": None}

    verify = subprocess.run(
        [codesign, "--verify", "--deep", "--strict", str(app_bundle)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    if verify.returncode != 0:
        if allow_unsigned_test:
            return {
                "verified": False,
                "skipped": False,
                "allow_unsigned_test": True,
                "reason": "unsigned_test_fixture",
                "bundle_id": None,
                "team_id": None,
            }
        return {
            "verified": False,
            "skipped": False,
            "reason": f"codesign_verify_failed: {(verify.stderr or verify.stdout).strip()[:200]}",
            "bundle_id": None,
            "team_id": None,
        }

    dv = subprocess.run(
        [codesign, "-dv", str(app_bundle)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        stdin=subprocess.DEVNULL,
    )
    fields: Dict[str, str] = {}
    for line in reversed((dv.stderr or "").splitlines()):
        key, sep, val = line.partition("=")
        if sep:
            fields[key.strip()] = val.strip()
    bundle_id = fields.get("Identifier", "")
    team_id = fields.get("TeamIdentifier", "")
    if bundle_id != CUA_DRIVER_BUNDLE_ID:
        return {
            "verified": False,
            "skipped": False,
            "reason": f"bundle_id_mismatch: got {bundle_id!r}, expected {CUA_DRIVER_BUNDLE_ID!r}",
            "bundle_id": bundle_id or None,
            "team_id": team_id or None,
        }
    if team_id not in CUA_DRIVER_TEAM_IDS:
        if allow_unsigned_test and team_id in ("", "not set"):
            return {
                "verified": False,
                "skipped": False,
                "allow_unsigned_test": True,
                "reason": "adhoc_unsigned_test_fixture",
                "bundle_id": bundle_id,
                "team_id": team_id or None,
            }
        return {
            "verified": False,
            "skipped": False,
            "reason": f"team_id_mismatch: got {team_id!r}, expected one of {CUA_DRIVER_TEAM_IDS!r}",
            "bundle_id": bundle_id,
            "team_id": team_id or None,
        }
    return {
        "verified": True,
        "skipped": False,
        "reason": "",
        "bundle_id": bundle_id,
        "team_id": team_id,
    }


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    dest_real = dest.resolve()
    with tarfile.open(archive, "r:*") as tf:
        for member in tf.getmembers():
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"archive_path_traversal_refused: {member.name}")
            target = (dest_real / rel).resolve()
            if not target.is_relative_to(dest_real):
                raise ValueError(f"archive_path_escape_refused: {member.name}")
            if member.issym():
                link_target = Path(member.linkname)
                if link_target.is_absolute():
                    raise ValueError(f"archive_absolute_symlink_refused: {member.name}")
                resolved_link = (target.parent / link_target).resolve()
                if not resolved_link.is_relative_to(dest_real):
                    raise ValueError(f"archive_symlink_escape_refused: {member.name}")
            elif member.islnk():
                raise ValueError(f"archive_hardlink_refused: {member.name}")
            elif not (member.isdir() or member.isfile()):
                raise ValueError(f"archive_special_file_refused: {member.name}")
        # Manual extraction keeps symlink/mode semantics without tarfile filter version drift.
        for member in tf.getmembers():
            target = dest_real / Path(member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.issym():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_symlink() or target.exists():
                    target.unlink()
                os.symlink(member.linkname, target)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src_fh = tf.extractfile(member)
                if src_fh is None:
                    raise ValueError(f"archive_unreadable_member: {member.name}")
                with src_fh, target.open("wb") as out_fh:
                    shutil.copyfileobj(src_fh, out_fh, 1024 * 1024)
                os.chmod(target, member.mode & 0o777)


def _safe_extract_zip(archive: Path, dest: Path) -> None:
    dest_real = dest.resolve()
    with zipfile.ZipFile(archive, "r") as zf:
        for info in zf.infolist():
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"archive_path_traversal_refused: {info.filename}")
            target = (dest_real / rel).resolve()
            if not target.is_relative_to(dest_real):
                raise ValueError(f"archive_path_escape_refused: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_fh, target.open("wb") as out_fh:
                    shutil.copyfileobj(src_fh, out_fh, 1024 * 1024)
                unix_mode = (info.external_attr >> 16) & 0o777
                if unix_mode:
                    os.chmod(target, unix_mode)


def _locate_extracted_payload(extract_dir: Path, *, platform_key: str) -> Dict[str, Optional[Path]]:
    """Locate CuaDriver.app / bare binary / LICENSE / THIRD_PARTY_NOTICES in extracted tree."""
    is_darwin = platform_key.startswith("darwin-")
    is_windows = platform_key.startswith("windows-")
    exe_name = "cua-driver.exe" if is_windows else "cua-driver"

    app_bundle: Optional[Path] = None
    binary: Optional[Path] = None
    license_file: Optional[Path] = None
    notices_file: Optional[Path] = None
    cursor_theme: Optional[Path] = None

    for candidate in sorted(extract_dir.rglob("CuaDriver.app")):
        if candidate.is_dir() and _executable_ok(candidate / "Contents" / "MacOS" / "cua-driver"):
            app_bundle = candidate
            break

    if is_darwin:
        if app_bundle is not None:
            binary = app_bundle / "Contents" / "MacOS" / "cua-driver"
    else:
        for candidate in sorted(extract_dir.rglob(exe_name)):
            if candidate.is_file() and ".app/" not in candidate.as_posix():
                if not is_windows:
                    candidate.chmod(candidate.stat().st_mode | 0o700)
                binary = candidate
                break

    for candidate in sorted(extract_dir.rglob("LICENSE*")):
        if candidate.is_file() and ".app/" not in candidate.as_posix():
            license_file = candidate
            break
    for candidate in sorted(extract_dir.rglob("THIRD_PARTY_NOTICES.md")):
        if candidate.is_file() and ".app/" not in candidate.as_posix():
            notices_file = candidate
            break
    for candidate in sorted(extract_dir.rglob("cua-cursor-theme")):
        if candidate.is_file() and ".app/" not in candidate.as_posix():
            cursor_theme = candidate
            break

    return {
        "app_bundle": app_bundle,
        "binary": binary,
        "license_file": license_file,
        "notices_file": notices_file,
        "cursor_theme": cursor_theme,
    }


def _copy_app_bundle(src_app: Path, dst_app: Path) -> None:
    if sys.platform == "darwin" and shutil.which("/usr/bin/ditto"):
        subprocess.run(
            ["/usr/bin/ditto", str(src_app), str(dst_app)],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
    else:
        shutil.copytree(src_app, dst_app, symlinks=True)


def _download_archive(url: str, destination: Path, timeout: float = 180.0) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "mimi-cua-driver-installer/1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, destination.open("wb") as out:
        shutil.copyfileobj(resp, out, 1024 * 1024)


def _process_lstart(pid: int) -> str:
    if sys.platform == "win32" or pid <= 1:
        return ""
    try:
        ps = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if ps.returncode != 0:
            return ""
        st = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "stat="],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if st.returncode != 0 or st.stdout.strip().startswith("Z"):
            return ""
        return ps.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _process_command(pid: int) -> str:
    if sys.platform == "win32" or pid <= 1:
        return ""
    try:
        ps = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return ps.stdout.strip() if ps.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def register_managed_daemon(
    runtime_root: Path,
    *,
    daemon_id: str,
    pid: int,
    socket_path: Optional[Path] = None,
    binary_path: Optional[Path] = None,
) -> Path:
    """Record a Mimi-owned cua-driver daemon with PID + start stamp for safe teardown."""
    if not _SAFE_VERSION_RE.fullmatch(daemon_id):
        raise ValueError("invalid_daemon_id")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        raise ValueError("invalid_daemon_pid")
    store = _ensure_private_dir(_driver_store_root(runtime_root))
    daemons_dir = _ensure_private_dir(store / "daemons")
    started = _process_lstart(pid)
    command = _process_command(pid)
    record = {
        "version": 1,
        "daemon_id": daemon_id,
        "pid": pid,
        "started": started,
        "command": command,
        "runtime_root": str(Path(runtime_root).expanduser().resolve()),
        "socket_path": str(Path(socket_path).expanduser().resolve()) if socket_path else None,
        "binary_path": str(Path(binary_path).expanduser().resolve()) if binary_path else None,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    path = daemons_dir / f"{daemon_id}.json"
    _atomic_write_json(path, record, mode=0o600)
    return path


def _is_owned_daemon_process(record: Dict[str, Any], runtime_root: Path) -> Tuple[bool, str]:
    """Return ``(is_owned_and_alive, reason)`` — fail closed to avoid killing unrelated processes."""
    pid = record.get("pid")
    started = record.get("started")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False, "invalid_pid"
    if not isinstance(started, str) or not started:
        return False, "missing_start_stamp"
    if record.get("runtime_root") != str(runtime_root.resolve()):
        return False, "runtime_root_mismatch"
    live_started = _process_lstart(pid)
    if not live_started:
        return False, "already_exited"
    if live_started != started:
        return False, "pid_reused_skip"
    live_cmd = _process_command(pid)
    expected_bin = str(record.get("binary_path") or "")
    expected_sock = str(record.get("socket_path") or "")
    rt_str = str(runtime_root.resolve())
    # Verify the command line matches either our runtime root, our binary path, or our socket path.
    if (
        (expected_bin and expected_bin in live_cmd)
        or (expected_sock and expected_sock in live_cmd)
        or (rt_str in live_cmd)
    ):
        return True, "verified_owned"
    return False, "command_identity_mismatch_skip"


def stop_managed_daemons(
    runtime_root: Path,
    *,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Stop ONLY Mimi-managed cua-driver daemons scoped to *runtime_root*.

    Never runs broad ``pkill``/``killall`` and never terminates a PID whose
    ``lstart`` or command line does not prove Mimi ownership.
    """
    rt = Path(runtime_root).expanduser().resolve()
    store = _driver_store_root(rt)
    daemons_dir = store / "daemons"
    result: Dict[str, Any] = {
        "runtime_root": str(rt),
        "stopped_pids": [],
        "already_exited_pids": [],
        "skipped_unowned": [],
        "removed_sockets": [],
        "errors": [],
    }
    if not daemons_dir.is_dir():
        return result

    for entry in sorted(daemons_dir.glob("*.json")):
        if entry.is_symlink():
            result["skipped_unowned"].append({"file": str(entry), "reason": "symlink_refused"})
            continue
        try:
            record = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            result["errors"].append(f"unreadable_record:{entry.name}:{exc}")
            continue
        if not isinstance(record, dict):
            result["errors"].append(f"invalid_record:{entry.name}")
            continue

        pid = record.get("pid")
        sock_raw = record.get("socket_path")
        bin_raw = record.get("binary_path")
        owned, reason = _is_owned_daemon_process(record, rt)
        if not owned:
            if reason == "already_exited":
                result["already_exited_pids"].append(pid)
                if isinstance(sock_raw, str) and sock_raw:
                    sock_p = Path(sock_raw)
                    if sock_p.is_relative_to(rt) and sock_p.exists() and not sock_p.is_dir():
                        with suppress(OSError):
                            sock_p.unlink()
                            result["removed_sockets"].append(str(sock_p))
                with suppress(OSError):
                    entry.unlink()
            else:
                result["skipped_unowned"].append({"pid": pid, "file": entry.name, "reason": reason})
            continue

        # 1. Try graceful driver stop --socket first when a managed socket exists.
        if isinstance(sock_raw, str) and sock_raw and isinstance(bin_raw, str) and _executable_ok(Path(bin_raw)):
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    [bin_raw, "stop", "--socket", sock_raw],
                    capture_output=True,
                    text=True,
                    timeout=min(3.0, timeout),
                    env=sanitized_driver_env(),
                    stdin=subprocess.DEVNULL,
                )

        # 2. Wait briefly for graceful exit, then SIGTERM, then SIGKILL only on verified owned PID.
        deadline = time.monotonic() + max(0.2, min(1.5, timeout / 2.0))
        while time.monotonic() < deadline and _process_lstart(pid) == record.get("started"):
            time.sleep(0.05)

        if _process_lstart(pid) == record.get("started"):
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
            term_deadline = time.monotonic() + max(0.5, timeout)
            while time.monotonic() < term_deadline and _process_lstart(pid) == record.get("started"):
                time.sleep(0.05)

        if _process_lstart(pid) == record.get("started"):
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
            kill_deadline = time.monotonic() + 2.0
            while time.monotonic() < kill_deadline and _process_lstart(pid) == record.get("started"):
                time.sleep(0.05)

        if _process_lstart(pid) == record.get("started"):
            result["errors"].append(f"failed_to_stop_pid:{pid}")
        else:
            result["stopped_pids"].append(pid)
            if isinstance(sock_raw, str) and sock_raw:
                sock_p = Path(sock_raw)
                if sock_p.is_relative_to(rt) and sock_p.exists() and not sock_p.is_dir():
                    with suppress(OSError):
                        sock_p.unlink()
                        result["removed_sockets"].append(str(sock_p))
            with suppress(OSError):
                entry.unlink()

    return result


def _read_state(store: Path) -> Dict[str, Any]:
    path = store / "state.json"
    if not path.is_file():
        return {"schema_version": 1, "active_version": None, "previous_version": None, "history": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"schema_version": 1, "active_version": None, "previous_version": None, "history": []}
    except (OSError, ValueError):
        return {"schema_version": 1, "active_version": None, "previous_version": None, "history": []}


def install_bundle(
    runtime_root: Path,
    *,
    archive_path: Optional[Path] = None,
    version: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    download_url: Optional[str] = None,
    platform_key: Optional[str] = None,
    allow_unsigned_test: bool = False,
    allow_unverified_sha256: bool = False,
) -> Dict[str, Any]:
    """Install or upgrade the pinned Cua Driver into ``<runtime_root>/cua-driver``.

    Preserves the prior active release under ``releases/<prev>`` for atomic
    rollback, stops only Mimi-managed daemons before swap, verifies archive
    SHA-256, macOS code signature, and >= 0.20.0 manifest contract, and links
    ``<runtime_root>/bin/cua-driver`` into the isolated bundle.
    """
    rt = Path(runtime_root).expanduser().resolve()
    _ensure_private_dir(rt)
    _ensure_private_dir(rt / "bin")
    plat_key = platform_key or current_platform_key()
    asset = asset_for_platform(plat_key)
    target_version = (version or PINNED_VERSION).strip()
    if not _SAFE_VERSION_RE.fullmatch(target_version):
        raise ValueError(f"invalid_cua_driver_version: {target_version!r}")

    if asset is None and archive_path is None:
        raise ValueError(f"unsupported_platform_for_cua_driver: {plat_key}")

    resolved_sha = (expected_sha256 or (asset["sha256"] if asset else "")).strip().lower()
    if not allow_unverified_sha256 and not re.fullmatch(r"[0-9a-f]{64}", resolved_sha):
        raise ValueError("cua_driver_expected_sha256_required")

    with _driver_lock(rt) as store:
        releases_dir = _ensure_private_dir(store / "releases")
        state = _read_state(store)
        prior_version = state.get("active_version")
        current_link = store / "current"
        bin_link = _runtime_bin_link(rt)
        prior_current_target = os.readlink(current_link) if current_link.is_symlink() else None
        prior_bin_target = os.readlink(bin_link) if bin_link.is_symlink() else None

        stage_dir = Path(tempfile.mkdtemp(prefix=".stage-", dir=store))
        os.chmod(stage_dir, 0o700)
        try:
            if archive_path is not None:
                archive = Path(archive_path).expanduser().resolve(strict=True)
                if not archive.is_file():
                    raise ValueError(f"cua_driver_archive_missing: {archive}")
                source_kind = "local_archive"
                source_ref = str(archive)
            else:
                url = download_url or (asset["url"] if asset else "")
                if not url:
                    raise ValueError("cua_driver_download_url_missing")
                suffix = ".zip" if url.endswith(".zip") else ".tar.gz"
                archive = stage_dir / f"download{suffix}"
                try:
                    _download_archive(url, archive)
                except (OSError, urllib.error.URLError) as exc:
                    raise RuntimeError(f"cua_driver_download_failed: {exc}") from exc
                source_kind = "pinned_release_url"
                source_ref = url

            actual_sha = sha256_file(archive)
            if not allow_unverified_sha256 and actual_sha != resolved_sha:
                raise ValueError(
                    f"cua_driver_archive_sha256_mismatch: expected={resolved_sha} actual={actual_sha}"
                )

            extract_dir = stage_dir / "extracted"
            extract_dir.mkdir(mode=0o700)
            if archive.name.endswith(".zip") or zipfile.is_zipfile(archive):
                _safe_extract_zip(archive, extract_dir)
            else:
                _safe_extract_tar(archive, extract_dir)

            located = _locate_extracted_payload(extract_dir, platform_key=plat_key)
            staged_release = stage_dir / "release"
            staged_release.mkdir(mode=0o700)

            is_darwin = plat_key.startswith("darwin-")
            if is_darwin:
                src_app = located["app_bundle"]
                if src_app is None:
                    raise ValueError("cua_driver_macos_app_bundle_missing")
                dst_app = staged_release / "CuaDriver.app"
                _copy_app_bundle(src_app, dst_app)
                staged_binary = dst_app / "Contents" / "MacOS" / "cua-driver"
                if not _executable_ok(staged_binary):
                    raise ValueError("cua_driver_macos_binary_missing")
                sig_info = verify_macos_app_signature(dst_app, allow_unsigned_test=allow_unsigned_test)
                if not sig_info["verified"] and not (allow_unsigned_test and sig_info.get("allow_unsigned_test")):
                    raise ValueError(f"cua_driver_signature_invalid: {sig_info['reason']}")
                binary_relpath = "CuaDriver.app/Contents/MacOS/cua-driver"
                app_relpath: Optional[str] = "CuaDriver.app"
            else:
                src_bin = located["binary"]
                if src_bin is None or not src_bin.is_file():
                    raise ValueError("cua_driver_binary_missing")
                exe_name = "cua-driver.exe" if plat_key.startswith("windows-") else "cua-driver"
                staged_binary = staged_release / exe_name
                shutil.copy2(src_bin, staged_binary)
                if not plat_key.startswith("windows-"):
                    staged_binary.chmod(0o755)
                sig_info = {"verified": False, "skipped": True, "reason": "non_darwin_platform", "bundle_id": None, "team_id": None}
                binary_relpath = exe_name
                app_relpath = None

            if located["cursor_theme"] is not None:
                shutil.copy2(located["cursor_theme"], staged_release / "cua-cursor-theme")
            if located["license_file"] is not None:
                shutil.copy2(located["license_file"], staged_release / "LICENSE")
            if located["notices_file"] is not None:
                shutil.copy2(located["notices_file"], staged_release / "THIRD_PARTY_NOTICES.md")

            contract = verify_manifest_contract(str(staged_binary))
            if not contract["ready"]:
                raise ValueError(f"cua_driver_contract_failed: {contract['reason']}")
            reported_version = contract["version"] or target_version
            if version is None and reported_version != target_version:
                # Honor exact version reported by the verified binary while keeping safe dir name.
                if _SAFE_VERSION_RE.fullmatch(reported_version):
                    target_version = reported_version

            binary_sha = sha256_file(staged_binary)
            receipt = {
                "schema_version": 1,
                "version": target_version,
                "reported_version": reported_version,
                "tag": PINNED_TAG if target_version == PINNED_VERSION else f"cua-driver-rs-v{target_version}",
                "commit": PINNED_COMMIT if target_version == PINNED_VERSION else None,
                "license": PINNED_LICENSE,
                "platform_key": plat_key,
                "support_tier": asset["support_tier"] if asset else "local_unverified",
                "source_kind": source_kind,
                "source_ref": source_ref,
                "archive_sha256": actual_sha,
                "sha256_verified": not allow_unverified_sha256,
                "binary_sha256": binary_sha,
                "binary_relpath": binary_relpath,
                "app_bundle_relpath": app_relpath,
                "codesign": sig_info,
                "contract_verified": True,
                "installed_at": datetime.now(timezone.utc).isoformat(),
            }
            _atomic_write_json(staged_release / "install-receipt.json", receipt, mode=0o600)

            # Stop only Mimi-managed daemons right before activating the new version.
            daemon_stop = stop_managed_daemons(rt)

            dest_release = releases_dir / target_version
            backup_same_version: Optional[Path] = None
            if dest_release.exists():
                backup_same_version = releases_dir / f".replaced-{target_version}-{os.urandom(4).hex()}"
                os.rename(dest_release, backup_same_version)

            try:
                os.rename(staged_release, dest_release)
                _atomic_symlink(f"releases/{target_version}", current_link)
                active_binary_rel = f"../cua-driver/current/{binary_relpath}"
                _atomic_symlink(active_binary_rel, bin_link)
                # Verify post-swap resolution & contract via the live bin link.
                post_contract = verify_manifest_contract(str(bin_link))
                if not post_contract["ready"]:
                    raise ValueError(f"cua_driver_post_swap_contract_failed: {post_contract['reason']}")
                new_previous = prior_version if prior_version and prior_version != target_version else state.get("previous_version")
                history = [v for v in (state.get("history") or []) if isinstance(v, str) and v != target_version]
                history.append(target_version)
                new_state = {
                    "schema_version": 1,
                    "active_version": target_version,
                    "previous_version": new_previous,
                    "history": history[-10:],
                    "binary": str(bin_link),
                    "binary_realpath": os.path.realpath(bin_link),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                _atomic_write_json(store / "state.json", new_state, mode=0o600)
                _atomic_write_json(
                    store / "env.json",
                    {
                        "schema_version": 1,
                        CUA_DRIVER_CMD_ENV: str(bin_link),
                        CUA_TELEMETRY_ENV: "0",
                        "runtime_bin": str(rt / "bin"),
                        "version": target_version,
                    },
                    mode=0o600,
                )
            except BaseException:
                # Roll back symlinks and replaced directory on swap failure.
                if prior_current_target is not None:
                    _atomic_symlink(prior_current_target, current_link)
                elif current_link.is_symlink():
                    with suppress(OSError):
                        current_link.unlink()
                if prior_bin_target is not None:
                    _atomic_symlink(prior_bin_target, bin_link)
                elif bin_link.is_symlink():
                    with suppress(OSError):
                        bin_link.unlink()
                if dest_release.exists():
                    shutil.rmtree(dest_release, ignore_errors=True)
                if backup_same_version is not None and backup_same_version.exists():
                    os.rename(backup_same_version, dest_release)
                raise
            else:
                if backup_same_version is not None and backup_same_version.exists():
                    shutil.rmtree(backup_same_version, ignore_errors=True)

            return {
                "state": "installed",
                "version": target_version,
                "previous_version": new_state["previous_version"],
                "binary": str(bin_link),
                "binary_realpath": os.path.realpath(bin_link),
                "hermes_cua_driver_cmd": str(bin_link),
                "receipt": receipt,
                "stopped_daemons": daemon_stop,
            }
        finally:
            if stage_dir.exists():
                shutil.rmtree(stage_dir, ignore_errors=True)


def upgrade_bundle(
    runtime_root: Path,
    *,
    archive_path: Optional[Path] = None,
    version: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    download_url: Optional[str] = None,
    platform_key: Optional[str] = None,
    allow_unsigned_test: bool = False,
    allow_unverified_sha256: bool = False,
) -> Dict[str, Any]:
    """Upgrade Mimi's isolated Cua Driver while retaining the previous release for rollback."""
    result = install_bundle(
        runtime_root,
        archive_path=archive_path,
        version=version,
        expected_sha256=expected_sha256,
        download_url=download_url,
        platform_key=platform_key,
        allow_unsigned_test=allow_unsigned_test,
        allow_unverified_sha256=allow_unverified_sha256,
    )
    result["operation"] = "upgrade"
    return result


def rollback_bundle(
    runtime_root: Path,
    *,
    target_version: Optional[str] = None,
    allow_unsigned_test: bool = False,
) -> Dict[str, Any]:
    """Roll back Mimi's isolated Cua Driver to the previously preserved release."""
    rt = Path(runtime_root).expanduser().resolve()
    with _driver_lock(rt) as store:
        state = _read_state(store)
        current_version = state.get("active_version")
        chosen = (target_version or state.get("previous_version") or "").strip()
        if not chosen or not _SAFE_VERSION_RE.fullmatch(chosen):
            raise ValueError("cua_driver_no_previous_release_for_rollback")
        if chosen == current_version:
            raise ValueError("cua_driver_rollback_target_already_active")

        release_dir = store / "releases" / chosen
        receipt_path = release_dir / "install-receipt.json"
        if not release_dir.is_dir() or not receipt_path.is_file():
            raise ValueError(f"cua_driver_rollback_release_missing: {chosen}")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        binary_relpath = receipt.get("binary_relpath")
        if not isinstance(binary_relpath, str) or not binary_relpath:
            raise ValueError("cua_driver_rollback_receipt_invalid")
        target_binary = release_dir / binary_relpath
        if not _executable_ok(target_binary):
            raise ValueError("cua_driver_rollback_binary_missing")
        if receipt.get("binary_sha256") and sha256_file(target_binary) != receipt["binary_sha256"]:
            raise ValueError("cua_driver_rollback_binary_digest_mismatch")

        app_rel = receipt.get("app_bundle_relpath")
        if sys.platform == "darwin" and isinstance(app_rel, str) and app_rel:
            sig = verify_macos_app_signature(release_dir / app_rel, allow_unsigned_test=allow_unsigned_test)
            if not sig["verified"] and not (allow_unsigned_test and sig.get("allow_unsigned_test")):
                raise ValueError(f"cua_driver_rollback_signature_invalid: {sig['reason']}")

        contract = verify_manifest_contract(str(target_binary))
        if not contract["ready"]:
            raise ValueError(f"cua_driver_rollback_contract_failed: {contract['reason']}")

        daemon_stop = stop_managed_daemons(rt)
        current_link = store / "current"
        bin_link = _runtime_bin_link(rt)
        _atomic_symlink(f"releases/{chosen}", current_link)
        _atomic_symlink(f"../cua-driver/current/{binary_relpath}", bin_link)

        new_state = {
            "schema_version": 1,
            "active_version": chosen,
            "previous_version": current_version,
            "history": state.get("history") or [chosen],
            "binary": str(bin_link),
            "binary_realpath": os.path.realpath(bin_link),
            "rolled_back_from": current_version,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(store / "state.json", new_state, mode=0o600)
        _atomic_write_json(
            store / "env.json",
            {
                "schema_version": 1,
                CUA_DRIVER_CMD_ENV: str(bin_link),
                CUA_TELEMETRY_ENV: "0",
                "runtime_bin": str(rt / "bin"),
                "version": chosen,
            },
            mode=0o600,
        )
        return {
            "state": "rolled_back",
            "version": chosen,
            "rolled_back_from": current_version,
            "binary": str(bin_link),
            "binary_realpath": os.path.realpath(bin_link),
            "stopped_daemons": daemon_stop,
        }


def uninstall_bundle(runtime_root: Path) -> Dict[str, Any]:
    """Remove Mimi's isolated Cua Driver cleanly without touching user data or other installs."""
    rt = Path(runtime_root).expanduser().resolve()
    store = _driver_store_root(rt)
    bin_link = _runtime_bin_link(rt)
    removed_paths: List[str] = []

    if not store.exists() and not bin_link.is_symlink():
        return {
            "state": "uninstalled",
            "already_absent": True,
            "removed_paths": [],
            "stopped_daemons": stop_managed_daemons(rt),
            "preserved": ["user config/state/data", "/Applications/CuaDriver.app", "~/.cua-driver", "~/.local/bin"],
        }

    with _driver_lock(rt):
        daemon_stop = stop_managed_daemons(rt)
        if bin_link.is_symlink():
            target_real = Path(os.path.realpath(bin_link))
            raw_target = os.readlink(bin_link)
            # Only unlink if the symlink targets Mimi's own cua-driver store.
            if "cua-driver" in raw_target or target_real.is_relative_to(store):
                bin_link.unlink()
                removed_paths.append(str(bin_link))
        for child in sorted(store.iterdir()):
            if child.name == ".install.lock":
                continue
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
            removed_paths.append(str(child))
    # Remove the store directory + lock file after releasing flock.
    with suppress(OSError):
        (store / ".install.lock").unlink(missing_ok=True)
    with suppress(OSError):
        store.rmdir()
        removed_paths.append(str(store))

    return {
        "state": "uninstalled",
        "already_absent": False,
        "removed_paths": removed_paths,
        "stopped_daemons": daemon_stop,
        "preserved": ["user config/state/data", "/Applications/CuaDriver.app", "~/.cua-driver", "~/.local/bin"],
    }


def _probe_macos_host_tcc() -> Dict[str, Any]:
    """Read-only macOS TCC status for the current process chain (never prompts or bypasses)."""
    if sys.platform != "darwin":
        return {"supported": False, "accessibility": None, "screen_recording": None, "error": None}
    out: Dict[str, Any] = {
        "supported": True,
        "accessibility": None,
        "screen_recording": None,
        "error": None,
    }
    try:
        app_services = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        out["accessibility"] = bool(app_services.AXIsProcessTrusted())
    except Exception as exc:
        out["error"] = f"ax_probe_failed: {exc}"
    try:
        core_graphics = ctypes.CDLL(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        core_graphics.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        out["screen_recording"] = bool(core_graphics.CGPreflightScreenCaptureAccess())
    except Exception as exc:
        out["error"] = (f"{out['error']}; " if out["error"] else "") + f"screen_recording_probe_failed: {exc}"
    return out


def _probe_driver_permissions_cli(binary: str, timeout: float = 8.0) -> Optional[Dict[str, Any]]:
    try:
        proc = subprocess.run(
            [binary, "permissions", "status", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=sanitized_driver_env(),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw = (proc.stdout or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _probe_driver_doctor_cli(binary: str, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
    try:
        proc = subprocess.run(
            [binary, "doctor", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=sanitized_driver_env(),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw = (proc.stdout or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _probe_driver_mcp_direct_permissions(binary: str, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
    """Run a bounded stdio JSON-RPC ``check_permissions`` call in direct mode (read-only)."""
    proc: Optional[subprocess.Popen[str]] = None
    try:
        proc = subprocess.Popen(
            [binary, "mcp", "--direct"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=sanitized_driver_env(),
        )
        assert proc.stdin is not None and proc.stdout is not None

        def rpc(msg_id: int, method: str, params: Any) -> Dict[str, Any]:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                return {}
            parsed = json.loads(line)
            return parsed if isinstance(parsed, dict) else {}

        rpc(1, "initialize", {})
        resp = rpc(2, "tools/call", {"name": "check_permissions", "arguments": {}})
        result = resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        return None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    finally:
        if proc is not None:
            with suppress(Exception):
                if proc.stdin:
                    proc.stdin.close()
            try:
                proc.wait(timeout=min(3.0, timeout))
            except subprocess.TimeoutExpired:
                proc.kill()
                with suppress(Exception):
                    proc.wait(timeout=2.0)


def _macos_recovery_steps(
    *,
    accessibility: Optional[bool],
    screen_recording: Optional[bool],
    screen_recording_capturable: Optional[bool],
    attribution: str,
    binary: Optional[str],
) -> List[Dict[str, str]]:
    steps: List[Dict[str, str]] = []
    if accessibility is False:
        steps.append({
            "permission": "accessibility",
            "action": "Grant Accessibility in System Settings -> Privacy & Security -> Accessibility.",
            "target": "Mimi (host app / terminal) for embedded runtime, or CuaDriver (com.trycua.driver) for standalone daemon.",
            "stale_grant_recovery": f"If already toggled ON after an upgrade, run: tccutil reset Accessibility {CUA_DRIVER_BUNDLE_ID}",
            "attribution": attribution,
        })
    if screen_recording is False or screen_recording_capturable is False:
        steps.append({
            "permission": "screen_recording",
            "action": "Grant Screen Recording in System Settings -> Privacy & Security -> Screen & System Audio Recording, then restart Mimi.",
            "target": "Mimi (host app / terminal) for embedded runtime, or CuaDriver (com.trycua.driver) for standalone daemon.",
            "stale_grant_recovery": f"If already toggled ON after an upgrade, run: tccutil reset ScreenCapture {CUA_DRIVER_BUNDLE_ID}",
            "attribution": attribution,
        })
    if steps and binary:
        steps.append({
            "permission": "verify",
            "action": f"Re-verify with: {CUA_DRIVER_CMD_ENV}={binary} cua-driver permissions status --json",
            "target": CUA_DRIVER_BUNDLE_ID,
            "stale_grant_recovery": f"Interactive grant helper (macOS standalone daemon): {binary} permissions grant",
            "attribution": attribution,
        })
    return steps


def probe_permissions(
    *,
    binary: Optional[str] = None,
    mimi_root: Optional[Path] = None,
    probe_mcp: bool = False,
) -> Dict[str, Any]:
    """Honest, read-only permission diagnostics (never bypasses OS TCC)."""
    plat_key = current_platform_key()
    asset = asset_for_platform(plat_key)
    resolved = (
        {"found": True, "binary": binary, "realpath": os.path.realpath(binary), "source": "explicit", "error": None}
        if binary
        else resolve_cua_driver(mimi_root=mimi_root)
    )
    if sys.platform != "darwin":
        return {
            "platform": sys.platform,
            "platform_key": plat_key,
            "support_tier": asset["support_tier"] if asset else "unsupported",
            "tcc_applicable": False,
            "accessibility": None,
            "screen_recording": None,
            "screen_recording_capturable": None,
            "ready": None if not resolved["found"] else True,
            "recovery": [],
            "note": "macOS TCC permissions do not apply on this OS; readiness depends on driver health and display session.",
        }

    host_tcc = _probe_macos_host_tcc()
    cli_perms = _probe_driver_permissions_cli(resolved["binary"]) if resolved["found"] and resolved["binary"] else None
    mcp_perms = (
        _probe_driver_mcp_direct_permissions(resolved["binary"])
        if probe_mcp and resolved["found"] and resolved["binary"]
        else None
    )

    # Prefer explicit boolean results from standalone daemon if known; otherwise report host TCC honestly.
    attribution = "host"
    ax: Optional[bool] = host_tcc["accessibility"]
    sr: Optional[bool] = host_tcc["screen_recording"]
    sr_cap: Optional[bool] = None

    if isinstance(cli_perms, dict) and isinstance(cli_perms.get("accessibility"), bool) and isinstance(cli_perms.get("screen_recording"), bool):
        attribution = "com.trycua.driver"
        ax = cli_perms["accessibility"]
        sr = cli_perms["screen_recording"]
        if isinstance(cli_perms.get("screen_recording_capturable"), bool):
            sr_cap = cli_perms["screen_recording_capturable"]
    elif isinstance(mcp_perms, dict):
        if isinstance(mcp_perms.get("accessibility"), bool):
            ax = mcp_perms["accessibility"]
        if isinstance(mcp_perms.get("screen_recording"), bool):
            sr = mcp_perms["screen_recording"]
        if isinstance(mcp_perms.get("screen_recording_capturable"), bool):
            sr_cap = mcp_perms["screen_recording_capturable"]
        src = mcp_perms.get("source")
        if isinstance(src, dict) and isinstance(src.get("attribution"), str):
            attribution = src["attribution"]

    ready = (ax is True) and (sr is True) and (sr_cap is not False)
    recovery = _macos_recovery_steps(
        accessibility=ax,
        screen_recording=sr,
        screen_recording_capturable=sr_cap,
        attribution=attribution,
        binary=resolved["binary"],
    )
    return {
        "platform": "darwin",
        "platform_key": plat_key,
        "support_tier": asset["support_tier"] if asset else "unsupported",
        "tcc_applicable": True,
        "attribution": attribution,
        "accessibility": ax,
        "screen_recording": sr,
        "screen_recording_capturable": sr_cap,
        "ready": ready if (ax is not None and sr is not None) else None,
        "host_tcc": host_tcc,
        "standalone_permissions_status": cli_perms,
        "mcp_direct_permissions": mcp_perms,
        "recovery": recovery,
    }


def diagnose_cua_driver(
    *,
    mimi_root: Optional[Path] = None,
    override: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    probe_mcp: bool = False,
    run_driver_doctor: bool = False,
) -> Dict[str, Any]:
    """Comprehensive read-only diagnosis of Mimi's Cua Driver installation & permissions."""
    plat_key = current_platform_key()
    asset = asset_for_platform(plat_key)
    resolved = resolve_cua_driver(mimi_root=mimi_root, override=override, env=env)
    rt = _runtime_root_from_mimi_root(mimi_root)
    managed_state = _read_state(_driver_store_root(rt)) if rt is not None else None

    if asset is None:
        return {
            "state": "unsupported",
            "reason": f"unsupported_platform:{plat_key}",
            "platform_key": plat_key,
            "support_tier": "unsupported",
            "pinned_version": PINNED_VERSION,
            "license": PINNED_LICENSE,
            "resolution": resolved,
            "contract": None,
            "codesign": None,
            "permissions": None,
            "driver_doctor": None,
            "managed_state": managed_state,
            "recovery": [
                {
                    "action": "Cua Driver prebuilts are only declared for darwin/linux/windows (arm64/x86_64), and only darwin-arm64 is verified in this release.",
                }
            ],
        }

    if not resolved["found"] or not resolved["binary"]:
        recovery = []
        if resolved["authoritative_override"]:
            recovery.append({
                "action": f"Fix or unset {CUA_DRIVER_CMD_ENV}, then re-run Mimi doctor.",
            })
        else:
            recovery.append({
                "action": (
                    "Install Mimi's pinned Cua Driver into the isolated runtime: "
                    "python3 -m deploy.mimi_cli.cua_driver_bundle install --runtime-root <MIMI_HOME>/runtime"
                ),
            })
        return {
            "state": "missing",
            "reason": "cua_driver_override_invalid" if resolved["authoritative_override"] else "cua_driver_not_installed",
            "platform_key": plat_key,
            "support_tier": asset["support_tier"],
            "pinned_version": PINNED_VERSION,
            "license": PINNED_LICENSE,
            "resolution": resolved,
            "contract": None,
            "codesign": None,
            "permissions": probe_permissions(mimi_root=mimi_root, probe_mcp=False),
            "driver_doctor": None,
            "managed_state": managed_state,
            "recovery": recovery,
        }

    binary = resolved["binary"]
    contract = verify_manifest_contract(binary)
    app_bundle = resolve_app_bundle(binary) if sys.platform == "darwin" else None
    codesign_info = verify_macos_app_signature(app_bundle) if app_bundle is not None else None
    perms = probe_permissions(binary=binary, mimi_root=mimi_root, probe_mcp=probe_mcp)
    driver_doc = _probe_driver_doctor_cli(binary) if run_driver_doctor else None

    recovery: List[Dict[str, str]] = []
    if not contract["ready"]:
        state = "incompatible"
        reason = contract["reason"]
        recovery.append({
            "action": f"Upgrade Mimi's isolated Cua Driver to pinned {PINNED_VERSION} (>= 0.20.0 required).",
        })
    elif sys.platform == "darwin" and app_bundle is not None and codesign_info and not codesign_info["verified"]:
        state = "degraded"
        reason = codesign_info["reason"]
        recovery.append({
            "action": f"Reinstall officially signed CuaDriver.app ({PINNED_VERSION}) into Mimi's isolated runtime.",
        })
    elif sys.platform == "darwin" and perms.get("ready") is False:
        state = "degraded"
        missing_perms = []
        if perms.get("accessibility") is False:
            missing_perms.append("accessibility")
        if perms.get("screen_recording") is False or perms.get("screen_recording_capturable") is False:
            missing_perms.append("screen_recording")
        reason = "macos_permissions_missing:" + ",".join(missing_perms) if missing_perms else "macos_permissions_not_ready"
        recovery.extend(perms.get("recovery") or [])
    elif sys.platform == "darwin" and perms.get("ready") is None:
        state = "unverified"
        reason = "macos_permissions_unverified"
        recovery.extend(perms.get("recovery") or [])
    elif asset["support_tier"] != "verified":
        state = "unverified"
        reason = f"platform_declared_unverified:{plat_key}"
    else:
        state = "healthy"
        reason = "cua_driver_ready"

    return {
        "state": state,
        "reason": reason,
        "platform_key": plat_key,
        "support_tier": asset["support_tier"],
        "pinned_version": PINNED_VERSION,
        "installed_version": contract.get("version"),
        "license": PINNED_LICENSE,
        "hermes_cua_driver_cmd": binary,
        "resolution": resolved,
        "contract": {k: v for k, v in contract.items() if k != "manifest"},
        "codesign": codesign_info,
        "permissions": perms,
        "driver_doctor": driver_doc,
        "managed_state": managed_state,
        "recovery": recovery,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Mimi pinned Cua Driver bundle manager and diagnostics.")
    sub = parser.add_subparsers(dest="command", required=True)

    for op in ("install", "upgrade"):
        p = sub.add_parser(op)
        p.add_argument("--runtime-root", type=Path, required=True)
        p.add_argument("--archive", type=Path, default=None)
        p.add_argument("--version", default=None)
        p.add_argument("--expected-sha256", default=None)
        p.add_argument("--download-url", default=None)
        p.add_argument("--allow-unsigned-test", action="store_true")
        p.add_argument("--allow-unverified-sha256", action="store_true")

    rb = sub.add_parser("rollback")
    rb.add_argument("--runtime-root", type=Path, required=True)
    rb.add_argument("--target-version", default=None)
    rb.add_argument("--allow-unsigned-test", action="store_true")

    un = sub.add_parser("uninstall")
    un.add_argument("--runtime-root", type=Path, required=True)

    st = sub.add_parser("stop-daemons")
    st.add_argument("--runtime-root", type=Path, required=True)

    diag = sub.add_parser("diagnose")
    diag.add_argument("--mimi-root", type=Path, default=None)
    diag.add_argument("--probe-mcp", action="store_true")
    diag.add_argument("--driver-doctor", action="store_true")

    perm = sub.add_parser("permissions")
    perm.add_argument("--mimi-root", type=Path, default=None)
    perm.add_argument("--probe-mcp", action="store_true")

    sub.add_parser("inventory")

    args = parser.parse_args(argv)
    try:
        if args.command == "install":
            out = install_bundle(
                args.runtime_root,
                archive_path=args.archive,
                version=args.version,
                expected_sha256=args.expected_sha256,
                download_url=args.download_url,
                allow_unsigned_test=args.allow_unsigned_test,
                allow_unverified_sha256=args.allow_unverified_sha256,
            )
            exit_code = 0
        elif args.command == "upgrade":
            out = upgrade_bundle(
                args.runtime_root,
                archive_path=args.archive,
                version=args.version,
                expected_sha256=args.expected_sha256,
                download_url=args.download_url,
                allow_unsigned_test=args.allow_unsigned_test,
                allow_unverified_sha256=args.allow_unverified_sha256,
            )
            exit_code = 0
        elif args.command == "rollback":
            out = rollback_bundle(
                args.runtime_root,
                target_version=args.target_version,
                allow_unsigned_test=args.allow_unsigned_test,
            )
            exit_code = 0
        elif args.command == "uninstall":
            out = uninstall_bundle(args.runtime_root)
            exit_code = 0
        elif args.command == "stop-daemons":
            out = stop_managed_daemons(args.runtime_root)
            exit_code = 0 if not out["errors"] else 1
        elif args.command == "diagnose":
            out = diagnose_cua_driver(
                mimi_root=args.mimi_root,
                probe_mcp=args.probe_mcp,
                run_driver_doctor=args.driver_doctor,
            )
            exit_code = 0 if out["state"] == "healthy" else 1
        elif args.command == "permissions":
            out = probe_permissions(mimi_root=args.mimi_root, probe_mcp=args.probe_mcp)
            exit_code = 0 if out.get("ready") is True else 1
        else:
            out = dependency_inventory()
            exit_code = 0
        print(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False))
        return exit_code
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"state": "failed", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
