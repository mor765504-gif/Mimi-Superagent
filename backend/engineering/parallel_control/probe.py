"""P0 host-bound capability inventory; no model calls or credential discovery."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
import uuid

UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ModelObservation:
    """Runner metadata supplied by the trusted host, never configuration labels."""

    model_id: str = field(repr=False)
    effort: str = field(repr=False)
    evidence_ref: str = field(repr=False)
    provider: str = field(default=UNKNOWN, repr=False)
    runner_kind: str = "native"


@dataclass(frozen=True)
class HostBindings:
    """Operator-selected paths and observations; do not put credentials here."""

    cli_path: Path | None = field(default=None, repr=False)
    launcher_path: Path | None = field(default=None, repr=False)
    runner_kind: str = "native"
    requested_model_id: str | None = field(default=None, repr=False)
    requested_effort: str | None = field(default=None, repr=False)
    model_support: bool | None = None
    model_observation: ModelObservation | None = field(default=None, repr=False)
    context_metric_source: str = UNKNOWN
    controller_exit_observed: bool | None = None
    same_uid: bool = True
    requested_enforcement_mode: str = "ADVISORY"

    def __post_init__(self):
        if self.runner_kind not in ("native", "cli", "legacy"):
            raise ValueError("invalid runner kind")
        if self.requested_enforcement_mode not in ("OBSERVE_ONLY", "ADVISORY", "ENFORCED"):
            raise ValueError("invalid enforcement mode")
        if type(self.same_uid) is not bool:
            raise ValueError("same_uid must be boolean")
        for value in (self.model_support, self.controller_exit_observed):
            if value is not None and type(value) is not bool:
                raise ValueError("host observation must be boolean or unknown")
        if self.model_observation is not None and not isinstance(self.model_observation, ModelObservation):
            raise ValueError("model observation must be typed host metadata")
        for path in (self.cli_path, self.launcher_path):
            if path is not None and not isinstance(path, Path):
                raise ValueError("host path must be a Path")


@dataclass(frozen=True)
class RuntimeCapabilities:
    # CONTRACTS v1 fields. Provenance below deliberately separates host claims.
    runner_version: str = UNKNOWN
    model_id: str = UNKNOWN
    effort: str = UNKNOWN
    context_metric_source: str = UNKNOWN
    survive_controller_exit: bool | None = None
    enforcement_mode: str = "ADVISORY"
    unavailable_reasons: tuple[str, ...] = ()
    runner_version_source: str = UNKNOWN
    model_source: str = UNKNOWN
    effort_source: str = UNKNOWN
    model_support: str = UNKNOWN
    model_support_source: str = UNKNOWN
    lifecycle_source: str = UNKNOWN
    runner_kind: str = "native"
    launcher_available: bool | None = None
    same_uid: bool = True
    succession_mode: str = "COLD"
    model_evidence_ref: str = UNKNOWN
    provider: str = UNKNOWN
    provider_source: str = UNKNOWN


@dataclass(frozen=True)
class LifecycleObservation:
    """Only the synthetic process is covered, not a model runner or sandbox."""

    survive_controller_exit: bool | None = None
    output_recovered: bool | None = None
    scope: str = "synthetic_detached_python"
    platform: str = UNKNOWN
    parent_pid: int | None = None
    child_pid: int | None = None
    token: str | None = None
    evidence_dir: Path | None = None
    unavailable_reasons: tuple[str, ...] = ()
    same_uid_can_write_private_state: bool | None = None


def _executable(path: Path | None) -> bool:
    return (path is not None and path.is_absolute() and path.is_file()
            and os.access(path, os.X_OK))


def _label(value: str) -> bool:
    return (isinstance(value, str) and value != UNKNOWN
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,79}", value) is not None
            and not value.lower().startswith(("sk-", "bearer", "token-")))


def _version(path: Path | None) -> str:
    if not _executable(path):
        return UNKNOWN
    # No inherited environment, auth/config reads, launcher execution or model call.
    # Only a bounded, recognized version line can escape this private capture.
    try:
        with tempfile.TemporaryDirectory(prefix="p0-version-") as root:
            with tempfile.TemporaryFile() as output:
                result = subprocess.run(
                    [str(path), "--version"], stdin=subprocess.DEVNULL, stdout=output,
                    stderr=subprocess.DEVNULL, cwd=root,
                    env={"PATH": os.defpath, "LC_ALL": "C"}, timeout=1.0, check=False)
                output.seek(0)
                raw = output.read(257)
                if result.returncode != 0 or len(raw) > 256:
                    return UNKNOWN
                line = raw.decode("ascii").strip()
                if re.fullmatch(r"codex-cli [0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?", line):
                    return line
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass
    return UNKNOWN


def probe_runtime(bindings: HostBindings) -> RuntimeCapabilities:
    """Inventory one bound surface. Host assertions remain labeled as such.

    P0 cannot certify ENFORCED or hot succession. In particular, supplying
    lifecycle evidence from a synthetic process does not certify a native runner.
    Only explicit ModelObservation metadata may populate observed model fields.
    """
    if not isinstance(bindings, HostBindings):
        raise TypeError("expected HostBindings")
    reasons = []
    version = _version(bindings.cli_path)
    if version == UNKNOWN:
        reasons.append("cli_version_unavailable")
    launcher = None if bindings.launcher_path is None else _executable(bindings.launcher_path)
    if launcher is False:
        reasons.append("launcher_unavailable")
    model = effort = source = evidence = provider = UNKNOWN
    observed = bindings.model_observation
    if bindings.model_support is False:
        reasons.append("requested_model_unsupported")
    elif observed is not None:
        if observed.runner_kind != bindings.runner_kind:
            reasons.append("model_observation_surface_mismatch")
        elif all(_label(value) for value in (observed.model_id, observed.effort, observed.evidence_ref)):
            model, effort, evidence = observed.model_id, observed.effort, observed.evidence_ref
            source = "host_runner_metadata"
            provider = observed.provider if _label(observed.provider) else UNKNOWN
            if ((bindings.requested_model_id is not None and bindings.requested_model_id != model)
                    or (bindings.requested_effort is not None and bindings.requested_effort != effort)):
                reasons.append("requested_model_mismatch")
        else:
            reasons.append("model_metadata_invalid")
    if source == UNKNOWN:
        reasons.append("model_not_observed")
    # A last-request token count and window capacity are not current occupancy.
    metric = bindings.context_metric_source
    if metric != "current_effective_context":
        metric = UNKNOWN
        reasons.append("effective_context_unknown")
    if bindings.controller_exit_observed is None:
        reasons.append("controller_exit_unverified")
    if bindings.same_uid:
        reasons.append("same_uid_bypass_possible")
    if bindings.requested_enforcement_mode == "ENFORCED":
        reasons.append("enforcement_not_verified")
    mode = "OBSERVE_ONLY" if bindings.requested_enforcement_mode == "OBSERVE_ONLY" else "ADVISORY"
    return RuntimeCapabilities(
        runner_version=version, model_id=model, effort=effort, context_metric_source=metric,
        survive_controller_exit=bindings.controller_exit_observed, enforcement_mode=mode,
        unavailable_reasons=tuple(reasons),
        runner_version_source="cli_version" if version != UNKNOWN else UNKNOWN,
        model_source=source, effort_source=source,
        model_support=UNKNOWN if bindings.model_support is None else (
            "SUPPORTED" if bindings.model_support else "UNSUPPORTED"),
        model_support_source=UNKNOWN if bindings.model_support is None else "host_binding",
        lifecycle_source=UNKNOWN if bindings.controller_exit_observed is None else "host_observation",
        runner_kind=bindings.runner_kind, launcher_available=launcher, same_uid=bindings.same_uid,
        model_evidence_ref=evidence, provider=provider,
        provider_source=source if provider != UNKNOWN else UNKNOWN)


# The child blocks until the observer has reaped the parent and released the gate.
# No model executable, host launcher or repository is used in this experiment.
_CHILD = r'''
import json, os, pathlib, sys, time
os.umask(0o077)
root, token, parent, timeout = pathlib.Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
record = {"pid": os.getpid(), "parent_pid": parent, "token": token, "uid": os.getuid()}
def receipt(name):
    temporary = root / (name + ".tmp")
    with temporary.open("x") as output:
        json.dump(record, output)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(root / name)
print(token + ":ready", flush=True)
receipt("ready.json")
deadline = time.monotonic() + timeout
while not (root / "release").exists():
    if time.monotonic() >= deadline:
        sys.exit(2)
    time.sleep(0.01)
(root / "private-state").write_text("modified:" + token)
print(token + ":recovered", flush=True)
print(token + ":stderr", file=sys.stderr, flush=True)
receipt("done.json")
'''

_PARENT = r'''
import os, pathlib, subprocess, sys
os.umask(0o077)
root = pathlib.Path(sys.argv[1])
with (root / "stdout.log").open("xb") as out, (root / "stderr.log").open("xb") as err:
    subprocess.Popen([sys.executable, "-I", "-c", sys.argv[4], str(root), sys.argv[2],
                      str(os.getpid()), sys.argv[3]], stdin=subprocess.DEVNULL,
                     stdout=out, stderr=err, start_new_session=True, cwd=root,
                     env={"PATH": os.defpath, "LC_ALL": "C"})
'''


def probe_parent_exit(private_root: Path, *, timeout: float = 5.0) -> LifecycleObservation:
    """Opt-in synthetic smoke; preserve private output under the bound /tmp root.

    The controlled child expires without a release gate. Success proves post-parent
    output recovery for detached Python on this host, not native CLI survival,
    supervisor restart recovery, exactly-once collection or target enforcement.
    """
    if (not isinstance(private_root, Path) or not private_root.is_absolute()
            or not private_root.is_dir()):
        raise ValueError("private root must be an existing absolute directory")
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0.1 <= timeout <= 30:
        raise ValueError("timeout must be between 0.1 and 30 seconds")
    root = Path(tempfile.mkdtemp(prefix="parent-exit-", dir=private_root))
    root.chmod(0o700)
    token = uuid.uuid4().hex
    descriptor = os.open(root / "private-state", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        output.write("synthetic-initial-state")
    parent = child_pid = None
    survived = None
    try:
        with (root / "parent.log").open("xb") as output:
            os.chmod(root / "parent.log", 0o600)
            parent = subprocess.Popen(
                [sys.executable, "-I", "-c", _PARENT, str(root), token, str(timeout), _CHILD],
                stdin=subprocess.DEVNULL, stdout=output, stderr=output, cwd=root,
                env={"PATH": os.defpath, "LC_ALL": "C"})
            parent.wait(timeout=timeout)
        if parent.returncode != 0:
            raise RuntimeError("synthetic parent failed")
        deadline = time.monotonic() + timeout
        while not (root / "ready.json").exists():
            if time.monotonic() >= deadline:
                raise TimeoutError
            time.sleep(0.01)
        ready = json.loads((root / "ready.json").read_text())
        child_pid = ready["pid"]
        if ready["token"] != token or ready["parent_pid"] != parent.pid:
            raise RuntimeError("synthetic identity mismatch")
        os.kill(child_pid, 0)
        survived = True
        if (root / "done.json").exists():
            raise RuntimeError("output preceded gate")
        descriptor = os.open(root / "release", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        while not (root / "done.json").exists():
            if time.monotonic() >= deadline:
                raise TimeoutError
            time.sleep(0.01)
        done = json.loads((root / "done.json").read_text())
        recovered = (ready == done and (root / "stdout.log").read_text().splitlines() ==
                     [token + ":ready", token + ":recovered"] and
                     (root / "stderr.log").read_text() == token + ":stderr\n")
        same_uid_write = (done["uid"] == os.getuid() and
                          (root / "private-state").read_text() == "modified:" + token)
        return LifecycleObservation(
            survived, recovered, platform=platform.system(), parent_pid=parent.pid,
            child_pid=child_pid, token=token, evidence_dir=root,
            unavailable_reasons=() if recovered else ("synthetic_output_mismatch",),
            same_uid_can_write_private_state=same_uid_write)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired, TimeoutError):
        if parent is not None and parent.poll() is None:
            parent.kill()
            parent.wait()
        return LifecycleObservation(
            survived, None, platform=platform.system(),
            parent_pid=None if parent is None else parent.pid, child_pid=child_pid,
            token=token, evidence_dir=root, unavailable_reasons=("synthetic_smoke_incomplete",))
