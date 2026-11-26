"""Truthful host CLI discovery for native coding agent harnesses (V17M-W03).

Inspects real executables on PATH and standard user/system bin directories,
reads non-network `--version` output with closed stdin, and classifies each
binary honestly.

Hard invariants:
- Never claims an absent CLI (e.g. missing `gemini` or `oar`) is installed.
- Strictly classifies `agy` as `inference_only` (NEVER a full coding agent
  harness), regardless of whether an `agy` binary exists on the host.
- Never executes network calls, login flows, or untrusted project scripts.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Mapping, Sequence

DISCOVERY_CONTRACT_VERSION = "v17m-agent-discovery/1"
DEFAULT_AGENT_TARGETS: tuple[str, ...] = ("codex", "claude", "dsh", "oar", "gemini", "agy")
MIN_OAR_NODE_MAJOR = 24

STANDARD_BIN_DIRS: tuple[str, ...] = (
    "~/.local/bin",
    "~/.bun/bin",
    "~/.cargo/bin",
    "~/.npm-global/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/usr/bin",
)

_VERSION_TOKEN_RE = re.compile(r"v?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)")
_NODE_MAJOR_RE = re.compile(r"^v?(\d+)(?:\.\d+\.\d+)?")


@dataclass(frozen=True)
class AgentCapabilityProfile:
    is_full_agent: bool
    live_input: bool
    resume: bool
    native_session_id: bool
    mcp_support: bool
    project_instructions_support: bool

    def to_dict(self) -> dict[str, bool]:
        return {
            "is_full_agent": bool(self.is_full_agent),
            "live_input": bool(self.live_input),
            "resume": bool(self.resume),
            "native_session_id": bool(self.native_session_id),
            "mcp_support": bool(self.mcp_support),
            "project_instructions_support": bool(self.project_instructions_support),
        }


_UNAVAILABLE_CAPS = AgentCapabilityProfile(
    is_full_agent=False,
    live_input=False,
    resume=False,
    native_session_id=False,
    mcp_support=False,
    project_instructions_support=False,
)

# Strictly enforced host policy: `agy` is inference_only, never a full coding agent harness.
_INFERENCE_ONLY_CAPS = AgentCapabilityProfile(
    is_full_agent=False,
    live_input=False,
    resume=False,
    native_session_id=False,
    mcp_support=False,
    project_instructions_support=False,
)

# Observed non-interactive harness specs when a real executable is installed.
_AGENT_SPECS: dict[str, dict[str, Any]] = {
    "codex": {
        "classification": "full_agent",
        "backend_kind": "process",
        "codec": "codex_jsonl",
        "resume_args": ("exec", "resume", "{session_id}"),
        "capabilities": AgentCapabilityProfile(
            is_full_agent=True,
            live_input=False,
            resume=True,
            native_session_id=True,
            mcp_support=True,
            project_instructions_support=True,
        ),
    },
    "claude": {
        "classification": "full_agent",
        "backend_kind": "process",
        "codec": "claude_json",
        "resume_args": ("--resume", "{session_id}"),
        "capabilities": AgentCapabilityProfile(
            is_full_agent=True,
            live_input=False,
            resume=True,
            native_session_id=True,
            mcp_support=True,
            project_instructions_support=True,
        ),
    },
    "dsh": {
        "classification": "full_agent",
        "backend_kind": "process",
        "codec": "json",
        "resume_args": (),
        "capabilities": AgentCapabilityProfile(
            is_full_agent=True,
            live_input=False,
            resume=False,
            native_session_id=False,
            mcp_support=True,
            project_instructions_support=True,
        ),
    },
    "oar": {
        "classification": "full_agent",
        "backend_kind": "oar",
        "codec": "json",
        "resume_args": ("--resume", "{session_id}"),
        "capabilities": AgentCapabilityProfile(
            is_full_agent=True,
            live_input=True,
            resume=True,
            native_session_id=True,
            mcp_support=False,
            project_instructions_support=True,
        ),
    },
    "gemini": {
        "classification": "full_agent",
        "backend_kind": "process",
        "codec": "gemini_json",
        "resume_args": (),
        "capabilities": AgentCapabilityProfile(
            is_full_agent=True,
            live_input=False,
            resume=False,
            native_session_id=False,
            mcp_support=True,
            project_instructions_support=True,
        ),
    },
    "agy": {
        "classification": "inference_only",
        "backend_kind": "inference",
        "codec": "json",
        "resume_args": (),
        "capabilities": _INFERENCE_ONLY_CAPS,
    },
}


@dataclass(frozen=True)
class DiscoveredAgent:
    name: str
    installed: bool
    available: bool
    classification: str
    backend_kind: str | None
    binary_path: str | None
    binary_sha256: str | None
    version: str | None
    raw_version: str | None
    capabilities: AgentCapabilityProfile
    codec: str | None = None
    resume_args: tuple[str, ...] = ()
    reason: str | None = None
    node_version: str | None = None
    observed_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        caps = self.capabilities.to_dict()
        return {
            "name": self.name,
            "installed": self.installed,
            "available": self.available,
            "classification": self.classification,
            "backend_kind": self.backend_kind,
            "binary_path": self.binary_path,
            "binary_sha256": self.binary_sha256,
            "version": self.version,
            "raw_version": self.raw_version,
            "capabilities": caps,
            "is_full_agent": caps["is_full_agent"],
            "live_input": caps["live_input"],
            "resume": caps["resume"],
            "native_session_id": caps["native_session_id"],
            "mcp_support": caps["mcp_support"],
            "project_instructions_support": caps["project_instructions_support"],
            "codec": self.codec,
            "resume_args": list(self.resume_args),
            "reason": self.reason,
            "node_version": self.node_version,
            "observed_at": self.observed_at,
        }


def _file_sha256(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        h = hashlib.sha256()
        with open(path, "rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def _default_runner(argv: Sequence[str], *, env: Mapping[str, str] | None = None, timeout: float = 5.0):
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=dict(env) if env is not None else None,
        timeout=timeout,
    )


def _run_probe(runner: Callable | None, argv: Sequence[str], *, env: Mapping[str, str], timeout: float) -> tuple[int, str, str]:
    fn = runner if callable(runner) else _default_runner
    res = fn(list(argv), env=env, timeout=timeout)
    if isinstance(res, dict):
        code = res.get("returncode", res.get("exit_code", 1))
        return int(code if code is not None else 1), str(res.get("stdout") or ""), str(res.get("stderr") or "")
    return (
        int(getattr(res, "returncode", 1)),
        str(getattr(res, "stdout", "") or ""),
        str(getattr(res, "stderr", "") or ""),
    )


def _parse_version_output(stdout: str, stderr: str) -> tuple[str | None, str | None]:
    text = (stdout or "").strip() or (stderr or "").strip()
    if not text:
        return None, None
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if not first_line:
        return None, None
    match = _VERSION_TOKEN_RE.search(first_line)
    version = match.group(1) if match else first_line
    return version, first_line


def _parse_node_major(stdout: str) -> tuple[str | None, int | None]:
    line = next((ln.strip() for ln in (stdout or "").splitlines() if ln.strip()), "")
    if not line:
        return None, None
    match = _NODE_MAJOR_RE.match(line)
    if not match:
        return line, None
    return line, int(match.group(1))


def _resolve_binary(
    name: str,
    *,
    env_map: Mapping[str, str],
    which_fn: Callable[[str], str | None] | None,
    standard_bins: Sequence[str] | None,
    include_standard_bins: bool,
) -> Path | None:
    if name == "oar":
        env_bin = env_map.get("MIMI_OAR_BIN")
        if isinstance(env_bin, str) and env_bin.strip():
            candidate = Path(env_bin.strip()).expanduser()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                try:
                    return candidate.resolve(strict=True)
                except OSError:
                    return None
            return None

    candidates: list[str] = [name]
    if name == "oar":
        candidates.append("oar-cli")

    if which_fn is not None:
        for cmd in candidates:
            found = which_fn(cmd)
            if found:
                candidate = Path(found)
                # When a custom which_fn is injected by unit tests, trust its path if it exists or is a test stub.
                try:
                    return candidate.resolve(strict=True)
                except OSError:
                    return candidate
        if standard_bins is None:
            return None
    else:
        path_val = env_map.get("PATH", "")
        for cmd in candidates:
            found = shutil.which(cmd, path=path_val)
            if found:
                candidate = Path(found)
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    try:
                        return candidate.resolve(strict=True)
                    except OSError:
                        return None

    if not include_standard_bins and standard_bins is None:
        return None

    dirs = STANDARD_BIN_DIRS if standard_bins is None else standard_bins
    for raw_dir in dirs:
        directory = Path(raw_dir).expanduser()
        for cmd in candidates:
            candidate = directory / cmd
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return candidate.resolve(strict=True)
            except OSError:
                continue
    return None


def _probe_oar_node(
    *,
    env_map: Mapping[str, str],
    which_fn: Callable[[str], str | None] | None,
    runner: Callable | None,
    standard_bins: Sequence[str] | None,
    include_standard_bins: bool,
    timeout: float,
) -> tuple[bool, str | None, str | None]:
    node_path = _resolve_binary(
        "node",
        env_map=env_map,
        which_fn=which_fn,
        standard_bins=standard_bins,
        include_standard_bins=include_standard_bins,
    )
    if node_path is None:
        return False, None, "node_missing"
    try:
        code, stdout, _ = _run_probe(runner, [str(node_path), "-v"], env=env_map, timeout=timeout)
    except (OSError, subprocess.SubprocessError, TimeoutError):
        return False, None, "node_probe_failed"
    if code != 0:
        return False, None, "node_probe_failed"
    node_ver, node_major = _parse_node_major(stdout)
    if node_major is None or node_major < MIN_OAR_NODE_MAJOR:
        return False, node_ver, "node_version_unsupported"
    return True, node_ver, None


def discover_agent(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
    runner: Callable | None = None,
    standard_bins: Sequence[str] | None = None,
    include_standard_bins: bool | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Inspect a single CLI binary truthfully and return its observed capability record."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("agent_name_required")
    key = name.strip().lower()
    env_map = dict(os.environ) if environ is None else dict(environ)
    if include_standard_bins is None:
        use_std_bins = (which is None and environ is None) or (standard_bins is not None)
    else:
        use_std_bins = bool(include_standard_bins)
    observed_at = time.time()

    spec = _AGENT_SPECS.get(key)
    binary = _resolve_binary(
        key,
        env_map=env_map,
        which_fn=which,
        standard_bins=standard_bins,
        include_standard_bins=use_std_bins,
    )

    if binary is None:
        classification = "inference_only" if key == "agy" else "unavailable"
        return DiscoveredAgent(
            name=key,
            installed=False,
            available=False,
            classification=classification,
            backend_kind=spec["backend_kind"] if spec else None,
            binary_path=None,
            binary_sha256=None,
            version=None,
            raw_version=None,
            capabilities=_UNAVAILABLE_CAPS,
            codec=None,
            resume_args=(),
            reason="binary_not_found",
            node_version=None,
            observed_at=observed_at,
        ).to_dict()

    version: str | None = None
    raw_version: str | None = None
    probe_error: str | None = None
    try:
        code, stdout, stderr = _run_probe(runner, [str(binary), "--version"], env=env_map, timeout=timeout)
        if code == 0:
            version, raw_version = _parse_version_output(stdout, stderr)
        else:
            probe_error = f"version_exit_{code}"
    except TimeoutError:
        probe_error = "version_timeout"
    except (OSError, subprocess.SubprocessError):
        probe_error = "version_probe_failed"

    digest = _file_sha256(binary)

    if key == "agy":
        # Hard policy: AGY is strictly inference_only, never a full coding agent harness.
        return DiscoveredAgent(
            name="agy",
            installed=True,
            available=probe_error is None,
            classification="inference_only",
            backend_kind="inference",
            binary_path=str(binary),
            binary_sha256=digest,
            version=version,
            raw_version=raw_version,
            capabilities=_INFERENCE_ONLY_CAPS,
            codec="json",
            resume_args=(),
            reason=probe_error or "strictly_inference_only_policy",
            node_version=None,
            observed_at=observed_at,
        ).to_dict()

    if spec is None:
        return DiscoveredAgent(
            name=key,
            installed=True,
            available=False,
            classification="unverified",
            backend_kind=None,
            binary_path=str(binary),
            binary_sha256=digest,
            version=version,
            raw_version=raw_version,
            capabilities=_UNAVAILABLE_CAPS,
            codec=None,
            resume_args=(),
            reason="unregistered_agent_cli",
            node_version=None,
            observed_at=observed_at,
        ).to_dict()

    available = probe_error is None
    reason = probe_error
    node_version: str | None = None
    caps: AgentCapabilityProfile = spec["capabilities"]

    if key == "oar":
        node_ok, node_version, node_reason = _probe_oar_node(
            env_map=env_map,
            which_fn=which,
            runner=runner,
            standard_bins=standard_bins,
            include_standard_bins=use_std_bins,
            timeout=timeout,
        )
        if not node_ok:
            available = False
            reason = node_reason or reason

    return DiscoveredAgent(
        name=key,
        installed=True,
        available=available,
        classification=spec["classification"],
        backend_kind=spec["backend_kind"],
        binary_path=str(binary),
        binary_sha256=digest,
        version=version,
        raw_version=raw_version,
        capabilities=caps if available else _UNAVAILABLE_CAPS,
        codec=spec["codec"],
        resume_args=tuple(spec["resume_args"]),
        reason=reason,
        node_version=node_version,
        observed_at=observed_at,
    ).to_dict()


def is_full_agent_harness(record: Mapping[str, Any] | None) -> bool:
    """Return True only when a discovered CLI is installed, available, and classified as a full agent."""
    if not isinstance(record, Mapping):
        return False
    return bool(
        record.get("installed") is True
        and record.get("available") is True
        and record.get("classification") == "full_agent"
        and record.get("is_full_agent") is True
    )


def discover_host_agents(
    targets: Sequence[str] = DEFAULT_AGENT_TARGETS,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
    runner: Callable | None = None,
    standard_bins: Sequence[str] | None = None,
    include_standard_bins: bool | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Discover all target CLIs on the host and summarize truthful availability."""
    agents: dict[str, dict[str, Any]] = {}
    installed_full_agents: list[str] = []
    inference_only: list[str] = []
    unavailable: list[str] = []

    for target in targets:
        rec = discover_agent(
            target,
            environ=environ,
            which=which,
            runner=runner,
            standard_bins=standard_bins,
            include_standard_bins=include_standard_bins,
            timeout=timeout,
        )
        name = rec["name"]
        agents[name] = rec
        if rec["classification"] == "inference_only":
            if rec["installed"]:
                inference_only.append(name)
            else:
                unavailable.append(name)
        elif is_full_agent_harness(rec):
            installed_full_agents.append(name)
        else:
            unavailable.append(name)

    return {
        "contract_version": DISCOVERY_CONTRACT_VERSION,
        "targets": list(agents.keys()),
        "agents": agents,
        "installed_full_agents": installed_full_agents,
        "inference_only": inference_only,
        "unavailable": unavailable,
    }
