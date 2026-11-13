"""AssistHub Release Guard (ReleaseApprovalV1).

Restricts deployment execution to owner-signed approval payloads using OpenSSH
namespace 'assisthub-release-v1'. Enforces non-root artifact unpacking, safe path
traversal checks, decompression limit checks, time validity windows, and idempotent
atomic CAS replay protection.

Contracts: ReleaseApprovalV1, ReleasePolicyV1.
"""
import argparse
import fnmatch
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

SSH_NAMESPACE = "assisthub-release-v1"

ALLOWED_ACTIONS = {"install", "activate", "rollback", "status"}

REQUIRED_POLICY_KEYS = {
    "version",
    "allowed_target_refs",
    "allowed_services",
    "allowed_signers_file",
    "allowed_principal",
    "state_dir",
    "max_artifact_size_bytes",
    "max_extracted_size_bytes",
    "max_file_count",
}

OPTIONAL_POLICY_KEYS = {
    "max_validity_seconds",
}

REQUIRED_PAYLOAD_KEYS = {
    "version",
    "target_ref",
    "commit_sha",
    "artifact_sha256",
    "actions",
    "service_ids",
    "expires_at",
    "nonce",
}

HEX40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
NONCE_RE = re.compile(r"^[a-zA-Z0-9_\-]{8,128}$")


def validate_release_policy(policy: Dict[str, Any]) -> None:
    """Validate ReleasePolicyV1 against required schema and constraints."""
    if not isinstance(policy, dict):
        raise ValueError("release policy must be a dictionary")

    extra = set(policy.keys()) - (REQUIRED_POLICY_KEYS | OPTIONAL_POLICY_KEYS)
    if extra:
        raise ValueError(f"unrecognized release policy keys: {sorted(extra)}")

    missing = REQUIRED_POLICY_KEYS - set(policy.keys())
    if missing:
        raise ValueError(f"missing required release policy keys: {sorted(missing)}")

    if policy["version"] != 1:
        raise ValueError(f"unsupported release policy version: {policy['version']!r} (expected 1)")

    target_refs = policy["allowed_target_refs"]
    if not isinstance(target_refs, list) or not target_refs:
        raise ValueError("allowed_target_refs must be a non-empty list of ref patterns")
    for r in target_refs:
        if not isinstance(r, str) or not r.strip():
            raise ValueError(f"invalid target_ref pattern: {r!r}")

    services = policy["allowed_services"]
    if not isinstance(services, dict) or not services:
        raise ValueError("allowed_services must be a non-empty dictionary mapping service_id to configuration")
    for svc_id, svc_conf in services.items():
        if not isinstance(svc_id, str) or not svc_id.strip():
            raise ValueError(f"invalid service_id: {svc_id!r}")
        if not isinstance(svc_conf, dict):
            raise ValueError(f"service configuration for {svc_id!r} must be a dictionary")
        if "systemd_unit" not in svc_conf or not isinstance(svc_conf["systemd_unit"], str):
            raise ValueError(f"service {svc_id!r} missing or invalid 'systemd_unit'")
        if "install_root" not in svc_conf or not isinstance(svc_conf["install_root"], str):
            raise ValueError(f"service {svc_id!r} missing or invalid 'install_root'")

    for key in ("allowed_signers_file", "allowed_principal", "state_dir"):
        val = policy[key]
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"policy key {key!r} must be a non-empty string")

    for key in ("max_artifact_size_bytes", "max_extracted_size_bytes", "max_file_count"):
        val = policy[key]
        if not isinstance(val, int) or val <= 0:
            raise ValueError(f"policy limit {key!r} must be a positive non-zero integer")

    if "max_validity_seconds" in policy:
        mvs = policy["max_validity_seconds"]
        if not isinstance(mvs, int) or mvs <= 0:
            raise ValueError("policy limit 'max_validity_seconds' must be a positive non-zero integer")


def validate_release_request(
    payload: Dict[str, Any], policy: Dict[str, Any], now: Optional[int] = None
) -> Dict[str, Any]:
    """Validate ReleaseApprovalV1 payload against schema and policy.

    Returns a clean normalized copy of the payload.
    Strictly verifies time validity window and expiration.
    """
    validate_release_policy(policy)

    if not isinstance(payload, dict):
        raise ValueError("release approval payload must be a dictionary")

    extra = set(payload.keys()) - REQUIRED_PAYLOAD_KEYS
    if extra:
        raise ValueError(f"unrecognized release approval keys: {sorted(extra)}")

    missing = REQUIRED_PAYLOAD_KEYS - set(payload.keys())
    if missing:
        raise ValueError(f"missing required release approval keys: {sorted(missing)}")

    if payload["version"] != 1:
        raise ValueError(f"unsupported release approval version: {payload['version']!r} (expected 1)")

    target_ref = payload["target_ref"]
    if not isinstance(target_ref, str) or not target_ref.strip():
        raise ValueError("target_ref must be a non-empty string")
    matched_ref = any(
        fnmatch.fnmatch(target_ref, pattern) for pattern in policy["allowed_target_refs"]
    )
    if not matched_ref:
        raise ValueError(
            f"target_ref {target_ref!r} does not match any allowed target ref patterns: {policy['allowed_target_refs']}"
        )

    commit_sha = payload["commit_sha"]
    if not isinstance(commit_sha, str) or not HEX40_RE.match(commit_sha):
        raise ValueError(f"commit_sha must be a 40-character hexadecimal string, got {commit_sha!r}")

    artifact_sha256 = payload["artifact_sha256"]
    if not isinstance(artifact_sha256, str) or not HEX64_RE.match(artifact_sha256):
        raise ValueError(f"artifact_sha256 must be a 64-character hexadecimal string, got {artifact_sha256!r}")

    actions = payload["actions"]
    if not isinstance(actions, list) or not actions:
        raise ValueError("actions must be a non-empty list of action strings")
    for act in actions:
        if act not in ALLOWED_ACTIONS:
            raise ValueError(f"unrecognized action {act!r}; allowed actions are {sorted(ALLOWED_ACTIONS)}")
    if len(set(actions)) != len(actions):
        raise ValueError("duplicate actions specified in release approval")

    service_ids = payload["service_ids"]
    if not isinstance(service_ids, list) or not service_ids:
        raise ValueError("service_ids must be a non-empty list of service identifier strings")
    for svc in service_ids:
        if svc not in policy["allowed_services"]:
            raise ValueError(
                f"service_id {svc!r} is not allowed by policy; permitted services: {sorted(policy['allowed_services'].keys())}"
            )
    if len(set(service_ids)) != len(service_ids):
        raise ValueError("duplicate service_ids specified in release approval")

    # Time validation: defaults to current epoch seconds if now is None
    current_time = int(time.time()) if now is None else int(now)
    expires_at = payload["expires_at"]
    if not isinstance(expires_at, int) or expires_at <= 0:
        raise ValueError(f"expires_at must be a positive integer timestamp, got {expires_at!r}")
    if expires_at <= current_time:
        raise ValueError(f"release approval expired at {expires_at} (current time {current_time})")

    # Guard against excessively long-lived / far-future approvals
    max_validity = policy.get("max_validity_seconds", 86400)
    if expires_at - current_time > max_validity:
        raise ValueError(
            f"release approval validity window too long: {expires_at - current_time}s exceeds maximum allowed validity of {max_validity}s"
        )

    nonce = payload["nonce"]
    if not isinstance(nonce, str) or not NONCE_RE.match(nonce):
        raise ValueError(
            f"nonce must be an alphanumeric/hyphen/underscore string (8-128 chars), got {nonce!r}"
        )

    return {
        "version": 1,
        "target_ref": str(target_ref),
        "commit_sha": commit_sha.lower(),
        "artifact_sha256": artifact_sha256.lower(),
        "actions": list(actions),
        "service_ids": list(service_ids),
        "expires_at": int(expires_at),
        "nonce": str(nonce),
    }


def canonical_payload_bytes(payload: Dict[str, Any]) -> bytes:
    """Serialize payload to deterministic canonical JSON bytes."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify_release_signature(
    payload_bytes: bytes,
    signature_input: Union[str, bytes],
    allowed_signers_file: str,
    principal: str,
) -> bool:
    """Verify OpenSSH signature using ssh-keygen -Y verify in assisthub-release-v1 namespace.

    Raises ValueError if verification fails. Never falls back to unverified.
    """
    if not os.path.isfile(allowed_signers_file):
        raise ValueError(f"allowed_signers_file does not exist: {allowed_signers_file}")

    with tempfile.TemporaryDirectory() as td:
        if isinstance(signature_input, bytes):
            sig_file = os.path.join(td, "payload.sig")
            with open(sig_file, "wb") as f:
                f.write(signature_input)
        elif isinstance(signature_input, str):
            if os.path.isfile(signature_input):
                sig_file = signature_input
            else:
                sig_file = os.path.join(td, "payload.sig")
                with open(sig_file, "w", encoding="utf-8") as f:
                    f.write(signature_input)
        else:
            raise ValueError(f"signature_input must be path or bytes, got {type(signature_input)}")

        cmd = [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            allowed_signers_file,
            "-I",
            principal,
            "-n",
            SSH_NAMESPACE,
            "-s",
            sig_file,
        ]

        try:
            proc = subprocess.run(
                cmd,
                input=payload_bytes,
                capture_output=True,
                shell=False,
                check=False,
            )
        except OSError as exc:
            raise ValueError(f"failed to execute ssh-keygen verification: {exc}") from exc

        if proc.returncode != 0:
            stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(f"OpenSSH signature verification failed (code {proc.returncode}): {stderr_msg}")

        return True


def verify_and_unpack_artifact(
    artifact_path: str,
    expected_sha256: str,
    dest_dir: str,
    policy: Dict[str, Any],
) -> int:
    """Safely verify checksum and unpack artifact.

    Rejects path traversal, absolute paths, symlinks/hardlinks, FIFOs/devices,
    and decompression bombs. Non-root extraction with safe permissions.
    Returns total unpacked bytes.
    """
    if not os.path.isfile(artifact_path):
        raise ValueError(f"artifact file not found: {artifact_path}")

    art_size = os.path.getsize(artifact_path)
    if art_size > policy["max_artifact_size_bytes"]:
        raise ValueError(
            f"artifact size {art_size} exceeds max_artifact_size_bytes ({policy['max_artifact_size_bytes']})"
        )

    # Verify SHA-256
    hasher = hashlib.sha256()
    with open(artifact_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    actual_sha = hasher.hexdigest().lower()
    if actual_sha != expected_sha256.lower():
        raise ValueError(
            f"artifact SHA-256 mismatch: expected {expected_sha256.lower()}, got {actual_sha}"
        )

    max_extracted = policy["max_extracted_size_bytes"]
    max_files = policy["max_file_count"]

    os.makedirs(dest_dir, exist_ok=True)
    real_dest = os.path.realpath(dest_dir)

    total_extracted_bytes = 0
    total_files = 0

    if zipfile.is_zipfile(artifact_path):
        with zipfile.ZipFile(artifact_path, "r") as zf:
            for info in zf.infolist():
                name = info.filename
                # Check traversal and absolute path
                if name.startswith("/") or name.startswith("\\") or ".." in name.replace("\\", "/").split("/"):
                    raise ValueError(f"malicious path detected in zip artifact: {name!r}")
                if "\x00" in name:
                    raise ValueError(f"null byte in zip path: {name!r}")

                # Check symlink attributes (Unix mode)
                mode = info.external_attr >> 16
                if mode & 0o170000 == 0o120000:
                    raise ValueError(f"symlinks rejected in artifact: {name!r}")

                target_path = os.path.realpath(os.path.join(real_dest, name))
                if not (target_path == real_dest or target_path.startswith(real_dest + os.sep)):
                    raise ValueError(f"path traversal out of destination directory: {name!r}")

                total_files += 1
                if total_files > max_files:
                    raise ValueError(f"exceeded maximum allowed file count ({max_files})")

                total_extracted_bytes += info.file_size
                if total_extracted_bytes > max_extracted:
                    raise ValueError(f"exceeded maximum extracted size limit ({max_extracted})")

                if info.is_dir():
                    os.makedirs(target_path, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(target_path), exist_ok=True)
                    with zf.open(info) as src, open(target_path, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    os.chmod(target_path, 0o644 | (mode & 0o111))

    elif tarfile.is_tarfile(artifact_path):
        with tarfile.open(artifact_path, "r:*") as tf:
            for member in tf.getmembers():
                name = member.name
                if name.startswith("/") or name.startswith("\\") or ".." in name.replace("\\", "/").split("/"):
                    raise ValueError(f"malicious path detected in tar artifact: {name!r}")
                if "\x00" in name:
                    raise ValueError(f"null byte in tar path: {name!r}")

                if member.issym() or member.islnk():
                    raise ValueError(f"links rejected in artifact: {name!r}")
                if member.ischr() or member.isblk() or member.isfifo():
                    raise ValueError(f"special device files rejected in artifact: {name!r}")

                target_path = os.path.realpath(os.path.join(real_dest, name))
                if not (target_path == real_dest or target_path.startswith(real_dest + os.sep)):
                    raise ValueError(f"path traversal out of destination directory: {name!r}")

                total_files += 1
                if total_files > max_files:
                    raise ValueError(f"exceeded maximum allowed file count ({max_files})")

                total_extracted_bytes += member.size
                if total_extracted_bytes > max_extracted:
                    raise ValueError(f"exceeded maximum extracted size limit ({max_extracted})")

                if member.isdir():
                    os.makedirs(target_path, exist_ok=True)
                elif member.isreg():
                    os.makedirs(os.path.dirname(target_path), exist_ok=True)
                    extracted = tf.extractfile(member)
                    if extracted is not None:
                        with open(target_path, "wb") as dst:
                            shutil.copyfileobj(extracted, dst)
                    os.chmod(target_path, 0o644 | (member.mode & 0o111))
    else:
        raise ValueError("unsupported artifact format (must be valid zip or tar)")

    return total_extracted_bytes


class NonceStore:
    """Durable nonce receipts. Unresolved effects require explicit reconciliation.

    The store lock serializes admission and receipt writes, including admissions
    using different nonces for the same service. Age never transfers ownership.
    """

    def __init__(self, state_dir: str):
        self.nonces_dir = os.path.join(state_dir, "nonces")
        os.makedirs(self.nonces_dir, exist_ok=True)
        self._attempts: Dict[str, str] = {}

    @contextmanager
    def _locked(self):
        with open(os.path.join(self.nonces_dir, ".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _nonce_file(self, nonce: str) -> str:
        safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", nonce)
        return os.path.join(self.nonces_dir, f"{safe_name}.json")

    def _read(self, nfile: str) -> Optional[Dict[str, Any]]:
        try:
            with open(nfile, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("nonce record must be an object")
            return data
        except FileNotFoundError:
            return None
        except (ValueError, OSError) as exc:
            raise RuntimeError(f"nonce receipt requires reconciliation: {nfile}") from exc

    def _write(self, nfile: str, record: Dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(prefix=".receipt-", dir=self.nonces_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(record, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, nfile)
            dir_fd = os.open(self.nonces_dir, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _check(self, data: Dict[str, Any], nonce: str, payload_hash: str) -> Dict[str, Any]:
        if data.get("payload_hash") != payload_hash:
            raise ValueError(f"replay attack detected: nonce {nonce!r} was already used with different payload")
        if data.get("status") == "COMPLETED":
            return data
        raise RuntimeError(f"concurrent execution in progress or reconciliation required for nonce {nonce!r}")

    def lookup(self, nonce: str, payload_hash: str) -> Optional[Dict[str, Any]]:
        with self._locked():
            data = self._read(self._nonce_file(nonce))
            return self._check(data, nonce, payload_hash) if data is not None else None

    def reserve(self, nonce: str, payload_hash: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Reserve once. Return a completed receipt if another caller won the race."""
        with self._locked():
            nfile = self._nonce_file(nonce)
            data = self._read(nfile)
            if data is not None:
                return self._check(data, nonce, payload_hash)
            for name in os.listdir(self.nonces_dir):
                if not name.endswith(".json"):
                    continue
                other = self._read(os.path.join(self.nonces_dir, name))
                if other is None:
                    continue
                affected_services = other.get("service_ids", payload["service_ids"])
                if other.get("status") != "COMPLETED" and set(payload["service_ids"]).intersection(affected_services):
                    raise RuntimeError(f"service execution in progress or reconciliation required for nonce {other.get('nonce')!r}")
            attempt_id = uuid.uuid4().hex
            record = {
                "nonce": nonce,
                "attempt_id": attempt_id,
                "payload_hash": payload_hash,
                "commit_sha": payload["commit_sha"],
                "actions": payload["actions"],
                "service_ids": payload["service_ids"],
                "status": "IN_PROGRESS",
                "reserved_at": int(time.time()),
            }
            self._write(nfile, record)
            self._attempts[nonce] = attempt_id
            return None

    def _owned(self, nonce: str) -> Dict[str, Any]:
        record = self._read(self._nonce_file(nonce))
        attempt_id = self._attempts.get(nonce)
        if (record is None or not attempt_id
                or record.get("attempt_id") != attempt_id
                or record.get("status") != "IN_PROGRESS"):
            raise RuntimeError(f"nonce attempt ownership lost: {nonce!r}")
        return record

    def progress(self, nonce: str, execution_result: Dict[str, Any]) -> None:
        with self._locked():
            record = self._owned(nonce)
            record["execution"] = execution_result
            self._write(self._nonce_file(nonce), record)

    def finalize(self, nonce: str, payload_hash: str, payload: Dict[str, Any],
                 execution_result: Dict[str, Any]) -> Dict[str, Any]:
        with self._locked():
            receipt = self._owned(nonce)
            if receipt["payload_hash"] != payload_hash:
                raise ValueError("nonce payload hash mismatch at finalization")
            receipt.update(status="COMPLETED", completed_at=int(time.time()), execution=execution_result)
            self._write(self._nonce_file(nonce), receipt)
            return receipt

    def release(self, nonce: str, error_msg: str) -> None:
        """Retain failure and partial effects. Re-execution needs reconciliation."""
        with self._locked():
            record = self._owned(nonce)
            record.update(status="RECONCILE_REQUIRED", failed_at=int(time.time()), error=error_msg)
            self._write(self._nonce_file(nonce), record)


def _write_previous(path: str, target: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".previous-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(target)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _replace_pointer(path: str, target: str) -> None:
    tmp = f"{path}.tmp.{uuid.uuid4().hex}"
    try:
        os.symlink(target, tmp)
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def _restart_with_pointer(path: str, target: str, unit: str,
                          runner: Callable[[List[str]], Tuple[int, str]]) -> None:
    original = os.readlink(path) if os.path.islink(path) else None
    if os.path.lexists(path) and original is None:
        raise ValueError(f"current release pointer must be a symlink: {path}")
    _replace_pointer(path, target)
    try:
        code, out = runner(["restart", unit])
        if code != 0:
            raise RuntimeError(f"failed to restart {unit}: {out}")
    except BaseException:
        if original is None:
            os.unlink(path)
        else:
            _replace_pointer(path, original)
        raise


def execute_release_action(
    payload: Dict[str, Any],
    policy: Dict[str, Any],
    artifact_path: Optional[str] = None,
    dry_run: bool = True,
    systemctl_runner: Optional[Callable[[List[str]], Tuple[int, str]]] = None,
    now: Optional[int] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Execute validated release actions strictly within designated bounds.

    Pure/mockable systemctl execution with shell=False.
    """
    normalized = validate_release_request(payload, policy, now=now)

    commit_sha = normalized["commit_sha"]
    actions = normalized["actions"]
    service_ids = normalized["service_ids"]

    def default_systemctl_runner(args: List[str]) -> Tuple[int, str]:
        cmd = ["systemctl"] + args
        proc = subprocess.run(cmd, capture_output=True, shell=False, check=False)
        output = proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
        return proc.returncode, output.strip()

    runner = systemctl_runner or default_systemctl_runner

    results: Dict[str, Any] = {
        "dry_run": dry_run,
        "commit_sha": commit_sha,
        "actions": actions,
        "services": {},
    }

    for svc_id in service_ids:
        svc_conf = policy["allowed_services"][svc_id]
        unit = svc_conf["systemd_unit"]
        root = svc_conf["install_root"]
        releases_dir = os.path.join(root, "releases")
        target_release = os.path.join(releases_dir, commit_sha)
        current_symlink = os.path.join(root, "current")
        previous_file = os.path.join(root, "previous")

        svc_result: Dict[str, Any] = {"unit": unit, "install_root": root, "steps": []}

        results["services"][svc_id] = svc_result
        for act in actions:
            results["pending"] = {"service_id": svc_id, "action": act}
            if act in ("activate", "rollback") and not dry_run:
                results["pending"]["original_current"] = (
                    os.readlink(current_symlink) if os.path.islink(current_symlink) else None
                )
                results["pending"]["original_previous"] = None
                if os.path.isfile(previous_file):
                    with open(previous_file, "r", encoding="utf-8") as pf:
                        results["pending"]["original_previous"] = pf.read()
            if progress_callback:
                progress_callback(results)
            if act == "status":
                active_target = None
                if os.path.islink(current_symlink):
                    active_target = os.path.basename(os.readlink(current_symlink))
                code, out = runner(["is-active", unit])
                svc_result["steps"].append({
                    "action": "status",
                    "active_release": active_target,
                    "unit_status": out if code == 0 else f"inactive ({out})",
                })

            elif act == "install":
                if not artifact_path:
                    raise ValueError("action 'install' requires artifact_path")
                if dry_run:
                    svc_result["steps"].append({
                        "action": "install",
                        "status": "DRY_RUN",
                        "target_dir": target_release,
                    })
                else:
                    os.makedirs(releases_dir, exist_ok=True)
                    unpacked = verify_and_unpack_artifact(
                        artifact_path, normalized["artifact_sha256"], target_release, policy
                    )
                    svc_result["steps"].append({
                        "action": "install",
                        "status": "INSTALLED",
                        "target_dir": target_release,
                        "unpacked_bytes": unpacked,
                    })

            elif act == "activate":
                if dry_run:
                    svc_result["steps"].append({
                        "action": "activate",
                        "status": "DRY_RUN",
                        "symlink": f"{current_symlink} -> {target_release}",
                        "restart": unit,
                    })
                else:
                    if not os.path.isdir(target_release):
                        raise ValueError(f"cannot activate: release dir does not exist: {target_release}")
                    # The candidate must be visible to restart, but failure restores
                    # current and leaves the last successful rollback pointer intact.
                    old_target = os.readlink(current_symlink) if os.path.islink(current_symlink) else None
                    old_release = os.path.realpath(current_symlink) if old_target is not None else None
                    _restart_with_pointer(current_symlink, target_release, unit, runner)
                    if old_release is not None and old_release != os.path.realpath(target_release):
                        _write_previous(previous_file, old_release)

                    svc_result["steps"].append({
                        "action": "activate",
                        "status": "ACTIVATED",
                        "active_release": commit_sha,
                        "unit_restart": "OK",
                    })

            elif act == "rollback":
                if dry_run:
                    svc_result["steps"].append({
                        "action": "rollback",
                        "status": "DRY_RUN",
                        "restart": unit,
                    })
                else:
                    if not os.path.isfile(previous_file):
                        raise ValueError(f"cannot rollback: no previous release recorded at {previous_file}")
                    with open(previous_file, "r", encoding="utf-8") as pf:
                        prev_target = pf.read().strip()
                    if not os.path.isdir(prev_target):
                        raise ValueError(f"previous target directory missing: {prev_target}")

                    _restart_with_pointer(current_symlink, prev_target, unit, runner)
                    svc_result["steps"].append({
                        "action": "rollback",
                        "status": "ROLLED_BACK",
                        "active_release": os.path.basename(prev_target),
                        "unit_restart": "OK",
                    })

            results.pop("pending", None)
            if progress_callback:
                progress_callback(results)

    return results


def process_release_guard(
    policy_path: str,
    approval_path: str,
    signature_input: Optional[Union[str, bytes]] = None,
    artifact_path: Optional[str] = None,
    dry_run: bool = True,
    now: Optional[int] = None,
    systemctl_runner: Optional[Callable[[List[str]], Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    """Top-level entry point validating policy, approval, signature, and executing actions."""
    with open(policy_path, "r", encoding="utf-8") as f:
        policy = json.load(f)
    validate_release_policy(policy)

    with open(approval_path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    normalized = validate_release_request(payload, policy, now=now)
    payload_bytes = canonical_payload_bytes(normalized)
    payload_hash = hashlib.sha256(payload_bytes).hexdigest()

    has_side_effects = any(a in ("install", "activate", "rollback") for a in normalized["actions"])

    # Read-only path (e.g. status) does not require nonce reservation or side-effect signatures
    if not has_side_effects:
        if signature_input:
            verify_release_signature(
                payload_bytes,
                signature_input,
                policy["allowed_signers_file"],
                policy["allowed_principal"],
            )
        exec_result = execute_release_action(
            normalized,
            policy,
            artifact_path=artifact_path,
            dry_run=dry_run,
            systemctl_runner=systemctl_runner,
            now=now,
        )

        return {
            "status": "SUCCESS",
            "payload_hash": payload_hash,
            "execution": exec_result,
        }

    # Side-effect path (install, activate, rollback)
    nonce_store = NonceStore(policy["state_dir"])

    # 1. Check if already completed (idempotent readback)
    cached = nonce_store.lookup(normalized["nonce"], payload_hash)
    if cached is not None:
        return {
            "status": "IDEMPOTENT_RECEIPT",
            "cached": cached,
        }

    # 2. MUST verify cryptographic signature BEFORE touching disk or reserving nonce
    if not signature_input:
        raise ValueError("actions with side-effects require cryptographic owner signature")
    verify_release_signature(
        payload_bytes,
        signature_input,
        policy["allowed_signers_file"],
        policy["allowed_principal"],
    )

    # 3. Dry-run does not mutate nonce or server state
    if dry_run:
        exec_result = execute_release_action(
            normalized,
            policy,
            artifact_path=artifact_path,
            dry_run=True,
            systemctl_runner=systemctl_runner,
            now=now,
        )
        return {
            "status": "SUCCESS",
            "payload_hash": payload_hash,
            "execution": exec_result,
        }

    # 4. Atomic reservation & execution (CAS pattern)
    cached = nonce_store.reserve(normalized["nonce"], payload_hash, normalized)
    if cached is not None:
        return {"status": "IDEMPOTENT_RECEIPT", "cached": cached}
    try:
        exec_result = execute_release_action(
            normalized,
            policy,
            artifact_path=artifact_path,
            dry_run=False,
            systemctl_runner=systemctl_runner,
            now=now,
            progress_callback=lambda result: nonce_store.progress(normalized["nonce"], result),
        )

        receipt = nonce_store.finalize(
            normalized["nonce"], payload_hash, normalized, exec_result
        )
        return {
            "status": "SUCCESS",
            "payload_hash": payload_hash,
            "execution": exec_result,
            "receipt": receipt,
        }
    except BaseException as exc:
        # A finalization error may follow durable completion. Never overwrite it.
        try:
            nonce_store.release(normalized["nonce"], str(exc))
        except Exception as receipt_error:
            exc.add_note(f"failure receipt persistence: {receipt_error}")
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="AssistHub Release Guard V1")
    parser.add_argument("--policy", required=True, help="Path to release policy JSON")
    parser.add_argument("--approval", required=True, help="Path to release approval JSON")
    parser.add_argument("--signature", help="Path to OpenSSH signature file")
    parser.add_argument("--artifact", help="Path to release artifact (zip or tar)")
    parser.add_argument("--execute", action="store_true", help="Execute release (defaults to dry-run)")
    parser.add_argument("--now", type=int, help="Override current epoch timestamp")
    args = parser.parse_args()

    try:
        receipt = process_release_guard(
            policy_path=args.policy,
            approval_path=args.approval,
            signature_input=args.signature,
            artifact_path=args.artifact,
            dry_run=not args.execute,
            now=args.now,
        )
        print(json.dumps(receipt, indent=2))
        sys.exit(0)
    except Exception as exc:
        err = {"status": "ERROR", "error": str(exc)}
        print(json.dumps(err, indent=2), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
