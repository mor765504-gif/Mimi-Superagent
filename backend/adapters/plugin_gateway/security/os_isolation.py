"""Real OS-level isolation backend for V17P-W07 (macOS Seatbelt `/usr/bin/sandbox-exec`).

Security invariants:
- Deny-by-default SBPL (`(deny default)` + explicit `(deny network*)`) compiled per invocation.
- Resolves EVERY path with `os.path.realpath()` (macOS `/etc -> /private/etc`, `/var -> /private/var`,
  `/tmp -> /private/tmp`, and symlink escape prevention).
- Allowlists ONLY: minimal system/runtime executables & libs, explicitly granted read-only plugin
  bundle dirs, explicitly granted read-write plugin workdir/domain/scoped_tmpdir, and optional
  explicitly scoped Unix IPC sockets.
- Explicitly denies host `$HOME`/`/Users` (outside granted plugin workdir & read-only runtime),
  `/private/etc/hosts`, `~/.ssh`, `~/.aws`, `~/.hermes`, `~/.mimi`, unauthorized Unix domain
  sockets, and outbound network (unless explicitly granted by scoped policy).
- Strictly scrubs child `env` to minimal safe allowlist (`PATH`, `LANG`, `LC_ALL`, `TMPDIR`,
  `HOME` pointing to plugin scoped tmpdir) — ZERO host API keys or tokens.
- Enforces separate `build_script_approved` gate BEFORE spawning build scripts.
- Fails closed with `E_OS_ISOLATION_UNAVAILABLE` if `/usr/bin/sandbox-exec` (or a verified
  platform OS isolator) is absent or unverified. Never falls back to unsandboxed execution.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import platform as _platform
import re
import shutil
import subprocess
import sys

from adapters.plugin_gateway.contracts import (
    PluginContractError,
    contains_secret_literal,
    validate_plugin_id,
)

DEFAULT_SANDBOX_EXEC_PATH = "/usr/bin/sandbox-exec"

_FORBIDDEN_ENV_KEY_RE = re.compile(
    r"(?:^|_)(?:SECRET|TOKEN|KEY|PASS|PASSWORD|PWD|AUTH|CRED|CREDENTIAL|COOKIE|PRIVATE)(?:$|_)"
    r"|^(?:ASSISTHUB_|MIMI_|AWS_|OPENAI_|ANTHROPIC_|GOOGLE_|GEMINI_|DEEPSEEK_|GH_|GITHUB_|NPM_TOKEN)",
    re.IGNORECASE,
)

_SAFE_ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")

_SENSITIVE_HOME_SUBDIRS = (".ssh", ".aws", ".hermes", ".mimi", ".gnupg", ".codex", "Library/Keychains")


@dataclass(frozen=True)
class PlatformIsolationStatus:
    """Honest per-platform OS isolation verification status."""

    supported: bool
    platform_key: str
    backend: str
    status: str
    sandbox_exec_path: str | None
    platform_matrix: dict[str, str]

    def to_dict(self) -> dict:
        return {
            "supported": self.supported,
            "platform_key": self.platform_key,
            "backend": self.backend,
            "status": self.status,
            "sandbox_exec_path": self.sandbox_exec_path,
            "platform_matrix": dict(self.platform_matrix),
        }


def platform_supported(
    *,
    sandbox_exec_path: str = DEFAULT_SANDBOX_EXEC_PATH,
    platform_override: str | None = None,
    machine_override: str | None = None,
) -> PlatformIsolationStatus:
    """Report honest per-platform OS isolation status; unverified platforms fail closed."""
    plat = (platform_override or sys.platform).lower()
    mach = (machine_override or _platform.machine()).lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else ("x64" if mach in ("x86_64", "amd64") else mach)

    if plat == "darwin":
        has_seatbelt = bool(sandbox_exec_path) and os.path.isfile(sandbox_exec_path) and os.access(sandbox_exec_path, os.X_OK)
        key = f"macos-{arch}"
        status = "sandbox-exec_verified" if has_seatbelt else "sandbox-exec_missing_fails_closed"
        matrix = {
            "macos-arm64": "sandbox-exec_verified" if (has_seatbelt and arch == "arm64") else "sandbox-exec_unverified_on_this_host",
            "macos-x64": "sandbox-exec_verified" if (has_seatbelt and arch == "x64") else "sandbox-exec_unverified_on_this_host",
            "linux": "not_verified_fails_closed",
            "win32": "unsupported_fails_closed",
        }
        return PlatformIsolationStatus(
            supported=has_seatbelt,
            platform_key=key,
            backend="macos-seatbelt" if has_seatbelt else "none",
            status=status,
            sandbox_exec_path=sandbox_exec_path if has_seatbelt else None,
            platform_matrix=matrix,
        )

    if plat.startswith("linux"):
        matrix = {
            "macos-arm64": "sandbox-exec_unverified_on_this_host",
            "macos-x64": "sandbox-exec_unverified_on_this_host",
            "linux": "not_verified_fails_closed",
            "win32": "unsupported_fails_closed",
        }
        return PlatformIsolationStatus(
            supported=False,
            platform_key="linux",
            backend="none",
            status="not_verified_fails_closed",
            sandbox_exec_path=None,
            platform_matrix=matrix,
        )

    matrix = {
        "macos-arm64": "sandbox-exec_unverified_on_this_host",
        "macos-x64": "sandbox-exec_unverified_on_this_host",
        "linux": "not_verified_fails_closed",
        "win32": "unsupported_fails_closed",
    }
    return PlatformIsolationStatus(
        supported=False,
        platform_key=plat,
        backend="none",
        status="unsupported_fails_closed",
        sandbox_exec_path=None,
        platform_matrix=matrix,
    )


def _resolve_realpath(path: str | Path, *, label: str) -> str:
    raw = str(path)
    if not raw or "\x00" in raw or "\n" in raw or "\r" in raw or '"' in raw or "\\" in raw:
        raise PluginContractError("E_BAD_MANIFEST", f"Invalid characters in {label} path")
    resolved = os.path.realpath(raw)
    if not os.path.isabs(resolved):
        raise PluginContractError("E_BAD_MANIFEST", f"{label} must resolve to an absolute path")
    return resolved


def _is_same_or_child(path: str, parent: str) -> bool:
    p = path.rstrip("/") or "/"
    base = parent.rstrip("/") or "/"
    if base == "/":
        return True
    return p == base or p.startswith(base + "/")


def _real_host_home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def _assert_path_not_broad_or_sensitive(real_path: str, *, label: str) -> None:
    """Prevent granting broad host roots or sensitive directories as plugin directories."""
    real_home = _real_host_home()
    forbidden_exact = {
        "/",
        "/Users",
        "/home",
        "/private",
        "/private/etc",
        "/private/var",
        "/private/tmp",
        "/System",
        "/usr",
        "/Library",
        real_home,
    }
    norm = real_path.rstrip("/") or "/"
    if norm in forbidden_exact:
        raise PluginContractError(
            "E_GRANT_DENIED",
            f"Overbroad host path is forbidden for {label}",
            details={"label": label},
        )
    # Must never reside inside /private/etc or sensitive home subdirectories
    if _is_same_or_child(norm, "/private/etc"):
        raise PluginContractError(
            "E_GRANT_DENIED",
            f"Sensitive system directory is forbidden for {label}",
            details={"label": label},
        )
    for sub in _SENSITIVE_HOME_SUBDIRS:
        sensitive_dir = os.path.join(real_home, sub)
        if _is_same_or_child(norm, sensitive_dir) or _is_same_or_child(sensitive_dir, norm):
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Sensitive host directory {sub!r} is forbidden for {label}",
                details={"label": label},
            )


def _sbpl_quote(path: str) -> str:
    if any(ch in path for ch in ('"', "\\", "\n", "\r", "\x00")):
        raise PluginContractError("E_BAD_MANIFEST", "Unsafe characters in SBPL path")
    return f'"{path}"'


def _discover_runtime_read_entries(command: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Discover minimal read-only runtime (literals, subpaths) needed to exec command[0].

    Never grants broad `/Users` or `$HOME`; only grants dedicated interpreter/runtime prefixes
    (e.g. a Python venv containing `pyvenv.cfg`, a cpython/node install prefix with `bin/`+`lib/`).
    """
    if not command:
        raise PluginContractError("E_BAD_MANIFEST", "Isolated command must be non-empty")
    exe_arg = str(command[0])
    located = shutil.which(exe_arg) if not os.path.isabs(exe_arg) else exe_arg
    if not located or not os.path.exists(located):
        raise PluginContractError("E_BAD_MANIFEST", f"Executable not found: {exe_arg!r}")

    real_home = _real_host_home()
    broad_blocklist = {
        "/", "/Users", "/home", "/private", "/private/tmp", "/private/var",
        "/private/etc", real_home, os.path.join(real_home, ".local"),
    }

    literals: set[str] = set()
    subpaths: set[str] = set()

    abs_located = os.path.abspath(located)
    real_exe = os.path.realpath(abs_located)

    # Handle symlinked entrypoints (e.g. venv/bin/python or ~/.local/bin/node)
    if abs_located != real_exe:
        literals.add(abs_located)
        # Resolve parent dir realpath for symlink itself (e.g. /var -> /private/var)
        parent_real = os.path.realpath(os.path.dirname(abs_located))
        literals.add(os.path.join(parent_real, os.path.basename(abs_located)))
        # If symlink resides in a Python virtualenv (<venv>/bin/python with <venv>/pyvenv.cfg), allow <venv> read-only
        if os.path.basename(parent_real) == "bin":
            venv_root = os.path.dirname(parent_real)
            if venv_root not in broad_blocklist and os.path.isfile(os.path.join(venv_root, "pyvenv.cfg")):
                subpaths.add(venv_root)

    literals.add(real_exe)
    real_parent = os.path.dirname(real_exe)
    if os.path.basename(real_parent) == "bin":
        prefix = os.path.dirname(real_parent)
        if prefix not in broad_blocklist and (
            os.path.isdir(os.path.join(prefix, "lib"))
            or os.path.isfile(os.path.join(prefix, "pyvenv.cfg"))
            or os.path.basename(prefix).startswith(("node", "cpython", "python", "venv"))
        ):
            subpaths.add(prefix)
        elif real_parent not in broad_blocklist:
            subpaths.add(real_parent)
    elif real_parent not in broad_blocklist:
        subpaths.add(real_parent)

    return tuple(sorted(literals)), tuple(sorted(subpaths))


@dataclass(frozen=True)
class IsolationPolicy:
    """Scoped OS isolation policy for a single plugin execution or build step."""

    plugin_id: str
    scoped_tmpdir: Path
    read_only_dirs: tuple[Path, ...] = ()
    read_write_dirs: tuple[Path, ...] = ()
    allowed_ipc_sockets: tuple[Path, ...] = ()
    allow_network_egress: bool = False
    is_build_script: bool = False
    build_script_approved: bool = False
    runtime_read_paths: tuple[Path, ...] = ()
    extra_env: Mapping[str, str] | None = None
    timeout_s: float = 30.0

    def __post_init__(self):
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        object.__setattr__(self, "scoped_tmpdir", Path(self.scoped_tmpdir))
        object.__setattr__(self, "read_only_dirs", tuple(Path(p) for p in self.read_only_dirs))
        object.__setattr__(self, "read_write_dirs", tuple(Path(p) for p in self.read_write_dirs))
        object.__setattr__(self, "allowed_ipc_sockets", tuple(Path(p) for p in self.allowed_ipc_sockets))
        object.__setattr__(self, "runtime_read_paths", tuple(Path(p) for p in self.runtime_read_paths))
        if not isinstance(self.timeout_s, (int, float)) or self.timeout_s <= 0 or self.timeout_s > 600:
            raise PluginContractError("E_BAD_MANIFEST", "timeout_s must be in (0, 600]")


@dataclass(frozen=True)
class IsolatedRunResult:
    """Result of an OS-isolated subprocess run."""

    returncode: int
    stdout: str
    stderr: str
    profile_sha256: str
    sandbox_backend: str
    platform_key: str


def build_scrubbed_env(policy: IsolationPolicy, command: Sequence[str] | None = None) -> dict[str, str]:
    """Construct a strictly scrubbed child environment with ZERO host secrets/API keys."""
    real_tmp = _resolve_realpath(policy.scoped_tmpdir, label="scoped_tmpdir")
    _assert_path_not_broad_or_sensitive(real_tmp, label="scoped_tmpdir")

    path_parts = ["/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin"]
    if command:
        exe = str(command[0])
        if os.path.isabs(exe):
            exe_dir = os.path.dirname(exe)
            if exe_dir and exe_dir not in path_parts:
                path_parts.insert(0, exe_dir)

    env: dict[str, str] = {
        "PATH": ":".join(path_parts),
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "TMPDIR": real_tmp,
        "HOME": real_tmp,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    if policy.extra_env:
        for key, value in policy.extra_env.items():
            if not isinstance(key, str) or not _SAFE_ENV_KEY_RE.fullmatch(key):
                raise PluginContractError("E_BAD_MANIFEST", f"Invalid extra_env key {key!r}")
            if _FORBIDDEN_ENV_KEY_RE.search(key):
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Secret or host-privileged environment variable {key!r} is forbidden in isolated child",
                )
            if not isinstance(value, str) or "\x00" in value or contains_secret_literal(value):
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Secret literal or invalid value forbidden in extra_env[{key!r}]",
                )
            env[key] = value

    return env


def compile_seatbelt_profile(policy: IsolationPolicy, command: Sequence[str]) -> str:
    """Compile a deny-by-default macOS Seatbelt SBPL profile with realpath canonicalization."""
    real_tmp = _resolve_realpath(policy.scoped_tmpdir, label="scoped_tmpdir")
    _assert_path_not_broad_or_sensitive(real_tmp, label="scoped_tmpdir")

    ro_dirs: list[str] = []
    for idx, p in enumerate(policy.read_only_dirs):
        rp = _resolve_realpath(p, label=f"read_only_dirs[{idx}]")
        _assert_path_not_broad_or_sensitive(rp, label=f"read_only_dirs[{idx}]")
        ro_dirs.append(rp)

    rw_dirs: list[str] = [real_tmp]
    for idx, p in enumerate(policy.read_write_dirs):
        rp = _resolve_realpath(p, label=f"read_write_dirs[{idx}]")
        _assert_path_not_broad_or_sensitive(rp, label=f"read_write_dirs[{idx}]")
        if rp not in rw_dirs:
            rw_dirs.append(rp)

    ipc_sockets: list[str] = []
    for idx, p in enumerate(policy.allowed_ipc_sockets):
        rp = _resolve_realpath(p, label=f"allowed_ipc_sockets[{idx}]")
        _assert_path_not_broad_or_sensitive(rp, label=f"allowed_ipc_sockets[{idx}]")
        ipc_sockets.append(rp)

    runtime_literals, runtime_subpaths = _discover_runtime_read_entries(command)
    extra_runtime_subpaths: list[str] = list(runtime_subpaths)
    for idx, p in enumerate(policy.runtime_read_paths):
        rp = _resolve_realpath(p, label=f"runtime_read_paths[{idx}]")
        _assert_path_not_broad_or_sensitive(rp, label=f"runtime_read_paths[{idx}]")
        if rp not in extra_runtime_subpaths:
            extra_runtime_subpaths.append(rp)

    real_home = _real_host_home()
    sensitive_denies = [
        '(literal "/private/etc/hosts")',
        *(f"(subpath {_sbpl_quote(os.path.join(real_home, sub))})" for sub in _SENSITIVE_HOME_SUBDIRS),
    ]

    read_rules = [
        '(literal "/")',
        '(subpath "/System")',
        '(subpath "/usr/lib")',
        '(subpath "/usr/share")',
        '(subpath "/usr/local")',
        '(subpath "/opt/homebrew")',
        '(subpath "/Library/Frameworks")',
        '(subpath "/private/var/db/dyld")',
        '(subpath "/private/var/db/timezone")',
        '(literal "/dev/null")',
        '(literal "/dev/urandom")',
        '(literal "/dev/random")',
        '(literal "/dev/zero")',
    ]
    for lit in runtime_literals:
        read_rules.append(f"(literal {_sbpl_quote(lit)})")
    for sub in extra_runtime_subpaths:
        read_rules.append(f"(subpath {_sbpl_quote(sub)})")
    for sub in ro_dirs:
        read_rules.append(f"(subpath {_sbpl_quote(sub)})")
    for sub in rw_dirs:
        read_rules.append(f"(subpath {_sbpl_quote(sub)})")

    write_rules = ['(literal "/dev/null")']
    for sub in rw_dirs:
        write_rules.append(f"(subpath {_sbpl_quote(sub)})")

    lines = [
        "(version 1)",
        "(deny default)",
        "(allow process*)",
        "(allow sysctl-read)",
        "(allow mach-lookup)",
        "(allow file-read-metadata)",
        "(allow file-map-executable)",
        "(deny network*)",
        "(allow file-read*",
        *[f"  {r}" for r in read_rules],
        ")",
        "(allow file-write*",
        *[f"  {w}" for w in write_rules],
        ")",
    ]

    if ipc_sockets:
        for sock in ipc_sockets:
            lines.append(f"(allow network-outbound (remote unix-socket (path-literal {_sbpl_quote(sock)})))")
            lines.append(f"(allow file-read* file-write* (literal {_sbpl_quote(sock)}))")

    if policy.allow_network_egress:
        lines.append("(allow network-outbound (remote ip))")

    # Explicit final defense-in-depth deny for sensitive host files & credential stores
    lines.extend([
        "(deny file-read* file-write*",
        *[f"  {d}" for d in sensitive_denies],
        ")",
    ])

    return "\n".join(lines) + "\n"


def run_isolated(
    command: Sequence[str],
    policy: IsolationPolicy,
    *,
    cwd: str | Path | None = None,
    stdin_data: str | None = None,
    sandbox_exec_path: str = DEFAULT_SANDBOX_EXEC_PATH,
    platform_override: str | None = None,
    machine_override: str | None = None,
) -> IsolatedRunResult:
    """Execute `command` inside a genuine OS-level sandbox; fails closed if unavailable or unapproved."""
    if not isinstance(policy, IsolationPolicy):
        raise PluginContractError("E_BAD_MANIFEST", "policy must be an IsolationPolicy")
    if not command or not all(isinstance(arg, str) and arg for arg in command):
        raise PluginContractError("E_BAD_MANIFEST", "command must be a non-empty sequence of strings")

    # 1. Separate build-script approval gate strictly BEFORE spawn
    if policy.is_build_script and not policy.build_script_approved:
        raise PluginContractError(
            "E_GRANT_DENIED",
            f"Build script execution for plugin {policy.plugin_id!r} requires explicit build_script_approved=True",
        )

    # 2. Fail closed if verified OS-level isolation is unavailable on this platform
    status = platform_supported(
        sandbox_exec_path=sandbox_exec_path,
        platform_override=platform_override,
        machine_override=machine_override,
    )
    if not status.supported or not status.sandbox_exec_path:
        raise PluginContractError(
            "E_OS_ISOLATION_UNAVAILABLE",
            f"OS-level isolation is unavailable on {status.platform_key} ({status.status}); refusing unsandboxed execution",
            details=status.to_dict(),
        )

    # 3. Ensure scoped_tmpdir exists and resolve real cwd inside allowed directories
    policy.scoped_tmpdir.mkdir(parents=True, exist_ok=True)
    real_tmp = _resolve_realpath(policy.scoped_tmpdir, label="scoped_tmpdir")
    allowed_cwd_roots = [real_tmp] + [
        _resolve_realpath(p, label="read_write_dir") for p in policy.read_write_dirs
    ] + [
        _resolve_realpath(p, label="read_only_dir") for p in policy.read_only_dirs
    ]
    real_cwd = _resolve_realpath(cwd, label="cwd") if cwd is not None else real_tmp
    if not any(_is_same_or_child(real_cwd, root) for root in allowed_cwd_roots):
        raise PluginContractError(
            "E_GRANT_DENIED",
            "Isolated child cwd must be inside an explicitly allowed plugin directory",
        )

    # 4. Compile Seatbelt SBPL profile and build strictly scrubbed environment
    profile = compile_seatbelt_profile(policy, command)
    profile_sha = hashlib.sha256(profile.encode("utf-8")).hexdigest()
    scrubbed_env = build_scrubbed_env(policy, command)

    # 5. Execute child process under macOS kernel Seatbelt enforcement
    sandbox_cmd = [status.sandbox_exec_path, "-p", profile, *command]
    try:
        completed = subprocess.run(
            sandbox_cmd,
            input=stdin_data,
            cwd=real_cwd,
            env=scrubbed_env,
            capture_output=True,
            text=True,
            timeout=policy.timeout_s,
            close_fds=True,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PluginContractError(
            "E_DEADLINE",
            f"Isolated plugin execution exceeded timeout ({policy.timeout_s}s)",
            details={"plugin_id": policy.plugin_id, "timeout_s": policy.timeout_s},
        ) from exc
    except OSError as exc:
        raise PluginContractError(
            "E_OS_ISOLATION_UNAVAILABLE",
            f"Failed to launch OS-isolated child: {exc}",
        ) from exc

    return IsolatedRunResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        profile_sha256=profile_sha,
        sandbox_backend=status.backend,
        platform_key=status.platform_key,
    )


def audit_cross_profile_isolation(
    profile_a_paths: Sequence[str | Path],
    profile_b_paths: Sequence[str | Path],
) -> dict:
    """Verify two profile isolation scopes have completely disjoint directories."""
    resolved_a = [os.path.realpath(str(p)) for p in profile_a_paths]
    resolved_b = [os.path.realpath(str(p)) for p in profile_b_paths]
    overlaps: list[str] = []
    for pa in resolved_a:
        for pb in resolved_b:
            if _is_same_or_child(pa, pb) or _is_same_or_child(pb, pa):
                overlaps.append(f"{pa}<->{pb}")
    return {
        "isolated": len(overlaps) == 0,
        "overlaps": overlaps,
    }
