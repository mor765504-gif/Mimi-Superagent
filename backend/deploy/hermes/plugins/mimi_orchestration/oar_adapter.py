"""External expert agent adapter for OAR (`@botiverse/oar@0.130.1`, Node >= 24).

Implements the existing SEAM-02 `ExecutionPort` / `ExecutorRouter` backend
contract without creating a second scheduler DB, fabricating OAR binaries or
credentials, coercing missing/unreadable external quota to `0`, or performing
unauthorized external sends.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace
from typing import Any, Mapping
import uuid

from .contracts import (
    ContractError,
    canonical,
    sanitize_seat_id,
    validate_mcp_tool_scopes,
    validate_session_id,
)
from .execution_port import (
    OarProfile,
    ScopedMcpBridge,
    WorkdirLeaseRegistry,
    resolve_seat_workdir,
)

OAR_PACKAGE = "@botiverse/oar"
OAR_PINNED_VERSION = "0.130.1"
OAR_PINNED_COMMIT = "2b15859a13dcc50e8b66cbaee5a007832aa00e08"
MIN_NODE_MAJOR = 24

_PROHIBITED_BINDING_KEYS = frozenset({
    "argv",
    "command",
    "cwd",
    "env",
    "credential",
    "credentials",
    "api_key",
    "token",
    "cookie",
    "cookies",
    "seat_workdir",
    "workdir",
})
_SIDE_EFFECT_KINDS = frozenset({
    "external_send",
    "side_effect",
    "publish",
    "post",
    "email",
    "message_send",
    "payment",
    "transfer",
    "write_external",
})
_TERMINAL_STATUSES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_WAIT_USER_TOKENS = frozenset({"wait_user", "waiting_user", "user_input_required", "input_required"})
_WAIT_AUTH_TOKENS = frozenset({
    "wait_auth",
    "waiting_auth",
    "auth_required",
    "auth.required",
    "unauthenticated",
    "logged_out",
    "not_logged_in",
})
_CANCELLED_TOKENS = frozenset({"cancelled", "canceled", "stopped"})
_FAILED_TOKENS = frozenset({"failed", "error", "errored"})
_COMPLETED_TOKENS = frozenset({"completed", "complete", "done", "succeeded", "success"})
_RUNNING_TOKENS = frozenset({"running", "bound", "started", "in_progress", "pending", "active"})


def _command_result(raw: Any) -> SimpleNamespace:
    if isinstance(raw, dict):
        code = raw.get("returncode", raw.get("exit_code", 0))
        return SimpleNamespace(
            returncode=int(code) if code is not None else 1,
            stdout=str(raw.get("stdout") or ""),
            stderr=str(raw.get("stderr") or ""),
        )
    return SimpleNamespace(
        returncode=int(getattr(raw, "returncode", 0)),
        stdout=str(getattr(raw, "stdout", "") or ""),
        stderr=str(getattr(raw, "stderr", "") or ""),
    )


def _default_sync_runner(argv, *, cwd=None, env=None, timeout=10.0, input=None):
    proc = subprocess.run(
        list(argv),
        cwd=str(cwd) if cwd else None,
        env=env,
        input=input,
        stdin=subprocess.DEVNULL if input is None else None,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc


async def _default_async_runner(argv, *, cwd=None, env=None, timeout=120.0, input=None):
    proc = await asyncio.create_subprocess_exec(
        *list(argv),
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdin_bytes = input.encode("utf-8") if isinstance(input, str) else input
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(stdin_bytes), timeout=timeout)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    return SimpleNamespace(
        returncode=proc.returncode,
        stdout=stdout_b.decode("utf-8", "replace"),
        stderr=stderr_b.decode("utf-8", "replace"),
    )


def _run_sync(runner, argv, *, cwd=None, env=None, timeout=10.0, input=None):
    fn = runner if callable(runner) else _default_sync_runner
    res = fn(list(argv), cwd=cwd, env=env, timeout=timeout, input=input)
    if inspect.isawaitable(res):
        raise TypeError("preflight_oar requires a synchronous runner")
    return _command_result(res)


async def _run_async(runner, argv, *, cwd=None, env=None, timeout=120.0, input=None):
    if runner is None:
        return _command_result(await _default_async_runner(argv, cwd=cwd, env=env, timeout=timeout, input=input))
    if inspect.iscoroutinefunction(runner):
        res = await asyncio.wait_for(
            runner(list(argv), cwd=cwd, env=env, timeout=timeout, input=input),
            timeout=timeout,
        )
        return _command_result(res)
    res = await asyncio.wait_for(
        asyncio.to_thread(runner, list(argv), cwd=cwd, env=env, timeout=timeout, input=input),
        timeout=timeout,
    )
    if inspect.isawaitable(res):
        res = await asyncio.wait_for(res, timeout=timeout)
    return _command_result(res)


def _parse_node_major(version_text: str) -> tuple[str | None, int | None]:
    raw = (version_text or "").strip().splitlines()[0].strip() if version_text else ""
    match = re.match(r"^v?(\d+)(?:\.\d+\.\d+)?", raw)
    if not match:
        return (raw or None), None
    return raw, int(match.group(1))


def _parse_oar_version(version_text: str) -> str | None:
    text = (version_text or "").strip()
    if not text:
        return None
    match = re.search(r"(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)", text)
    return match.group(1) if match else None


def _parse_json_payload(stdout: str, stderr: str = "") -> dict[str, Any]:
    """Parse JSON or JSONL command output into a dict without inventing fields."""
    text = (stdout or "").strip()
    if text:
        try:
            loaded = json.loads(text)
            if isinstance(loaded, dict):
                return loaded
        except ValueError:
            pass
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        events: list[dict[str, Any]] = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                events.append(item)
        if events:
            merged: dict[str, Any] = {}
            for item in events:
                merged.update(item)
            merged["_events"] = events
            return merged
    combined = "\n".join(part for part in (stdout, stderr) if part).strip()
    return {"_raw": combined} if combined else {}


def _normalize_quota(payload: Any) -> Any:
    """Return verified upstream quota or 'UNKNOWN'; never coerce missing/unreadable to 0."""
    if payload is None or isinstance(payload, bool):
        return "UNKNOWN"
    if isinstance(payload, str):
        cleaned = payload.strip()
        if not cleaned or cleaned.upper() == "UNKNOWN":
            return "UNKNOWN"
        return "UNKNOWN"
    if not isinstance(payload, dict):
        return "UNKNOWN"
    candidate = payload.get("quota") if "quota" in payload else payload.get("account", {}).get("quota") if isinstance(payload.get("account"), dict) else None
    if candidate is None and "balance" in payload:
        candidate = payload.get("balance")
    if candidate is None and "usage" in payload and isinstance(payload.get("usage"), dict):
        candidate = payload["usage"]
    if candidate is None:
        return "UNKNOWN"
    if isinstance(candidate, str):
        cleaned = candidate.strip()
        if not cleaned or cleaned.upper() == "UNKNOWN":
            return "UNKNOWN"
        return "UNKNOWN"
    if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
        # A bare scalar without verified flag/structure is ambiguous; require explicit verified object.
        if payload.get("quota_verified") is True:
            return candidate
        return "UNKNOWN"
    if isinstance(candidate, dict):
        status = str(candidate.get("status", "")).strip().upper()
        if status == "UNKNOWN" or candidate.get("verified") is False:
            return "UNKNOWN"
        numeric_keys = ("remaining", "limit", "used", "balance", "remaining_percent")
        has_numeric = any(
            isinstance(candidate.get(k), (int, float)) and not isinstance(candidate.get(k), bool)
            for k in numeric_keys
        )
        if not has_numeric:
            return "UNKNOWN"
        if candidate.get("verified") is True or payload.get("quota_verified") is True:
            return copy.deepcopy(candidate)
        # Accept explicit upstream remaining/limit only when not unverified/placeholder zero.
        if candidate.get("source") and any(
            isinstance(candidate.get(k), (int, float)) and not isinstance(candidate.get(k), bool)
            for k in numeric_keys
        ):
            return copy.deepcopy(candidate)
    return "UNKNOWN"


def _looks_like_auth_required(payload: dict[str, Any], returncode: int) -> bool:
    status = str(payload.get("status") or payload.get("auth_state") or payload.get("error") or "").strip().lower()
    if status in _WAIT_AUTH_TOKENS:
        return True
    if payload.get("auth_required") is True:
        return True
    if payload.get("authenticated") is False or payload.get("logged_in") is False:
        return True
    auth_obj = payload.get("auth")
    if isinstance(auth_obj, dict):
        if auth_obj.get("required") is True or auth_obj.get("authenticated") is False or auth_obj.get("logged_in") is False:
            return True
    raw = str(payload.get("_raw") or payload.get("message") or payload.get("error") or "").lower()
    if any(marker in raw for marker in ("auth.required", "auth_required", "not logged in", "login required", "authentication required", "oar login")):
        return True
    return False


def _looks_authenticated(payload: dict[str, Any], returncode: int) -> bool:
    if _looks_like_auth_required(payload, returncode):
        return False
    if payload.get("authenticated") is True or payload.get("logged_in") is True:
        return True
    auth_obj = payload.get("auth")
    if isinstance(auth_obj, dict) and (auth_obj.get("authenticated") is True or auth_obj.get("logged_in") is True):
        return True
    status = str(payload.get("status") or payload.get("auth_state") or "").strip().lower()
    return returncode == 0 and status in ("authenticated", "logged_in", "ready", "ok")


def _discover_oar_command(
    *,
    environ: dict[str, str],
    which_fn,
    runner,
    cwd: str | Path | None,
    check_npx: bool,
    timeout: float,
) -> tuple[list[str] | None, str | None, str | None]:
    """Discover OAR CLI without installing unverified globals or forging binaries."""
    env_bin = environ.get("MIMI_OAR_BIN")
    if env_bin is not None and env_bin.strip():
        candidate = Path(env_bin.strip())
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)], str(candidate), None
        return None, None, "oar_binary_missing"
    on_path = which_fn("oar") or which_fn("oar-cli")
    if on_path:
        return [on_path], on_path, None
    if cwd is not None:
        local_bin = Path(cwd) / "node_modules" / ".bin" / "oar"
        if local_bin.is_file() and os.access(local_bin, os.X_OK):
            return [str(local_bin)], str(local_bin), None
    if check_npx:
        npx_bin = which_fn("npx")
        if npx_bin:
            try:
                probe = _run_sync(
                    runner,
                    [npx_bin, "--no-install", OAR_PACKAGE, "--version"],
                    cwd=cwd,
                    env=dict(environ, npm_config_loglevel="silent"),
                    timeout=timeout,
                )
            except (OSError, subprocess.SubprocessError, TimeoutError):
                probe = None
            if probe is not None and probe.returncode == 0:
                prefix = [npx_bin, "--no-install", OAR_PACKAGE]
                return prefix, " ".join(prefix), None
    return None, None, "oar_binary_missing"


def preflight_oar(
    *,
    runtime: str = "claude",
    runner=None,
    environ=None,
    which=None,
    cwd: str | Path | None = None,
    check_auth: bool = True,
    check_npx: bool = True,
    enforce_pin: bool = True,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Verify Node >= 24, OAR binary discovery, pinned version, and native official login."""
    env_map = dict(os.environ) if environ is None else dict(environ)
    which_fn = shutil.which if which is None else which
    deadline = time.monotonic() + max(0.05, float(timeout))

    def _remaining() -> float:
        return deadline - time.monotonic()

    base: dict[str, Any] = {
        "ok": False,
        "status": "WAIT_CAPABILITY",
        "waiting_reason": "WAIT_CAPABILITY",
        "error": None,
        "package": OAR_PACKAGE,
        "pinned_version": OAR_PINNED_VERSION,
        "pinned_commit": OAR_PINNED_COMMIT,
        "min_node_major": MIN_NODE_MAJOR,
        "node_version": None,
        "node_major": None,
        "oar_bin": None,
        "oar_argv": None,
        "oar_version": None,
        "runtime": runtime,
        "auth_state": "UNKNOWN",
        "auth_required": False,
        "login_prompt": None,
        "quota": "UNKNOWN",
    }

    node_bin = which_fn("node")
    if not node_bin:
        base["error"] = "node_missing"
        return base
    rem = _remaining()
    if rem <= 0:
        base["error"] = "oar_preflight_timeout"
        base["phase"] = "init_probe_timeout"
        return base
    try:
        node_res = _run_sync(runner, [node_bin, "-v"], cwd=cwd, env=env_map, timeout=rem)
    except (subprocess.TimeoutExpired, TimeoutError):
        base["error"] = "node_missing"
        base["phase"] = "init_probe_timeout"
        return base
    except (OSError, subprocess.SubprocessError):
        base["error"] = "node_missing"
        return base
    if node_res.returncode != 0:
        base["error"] = "node_missing"
        return base
    node_ver, node_major = _parse_node_major(node_res.stdout)
    base["node_version"] = node_ver
    base["node_major"] = node_major
    if node_major is None or node_major < MIN_NODE_MAJOR:
        base["error"] = "node_version_unsupported"
        return base

    rem = _remaining()
    if rem <= 0:
        base["error"] = "oar_preflight_timeout"
        base["phase"] = "init_probe_timeout"
        return base
    prefix, display_bin, disc_err = _discover_oar_command(
        environ=env_map,
        which_fn=which_fn,
        runner=runner,
        cwd=cwd,
        check_npx=check_npx,
        timeout=rem,
    )
    if prefix is None:
        base["error"] = disc_err or "oar_binary_missing"
        return base
    base["oar_bin"] = display_bin
    base["oar_argv"] = list(prefix)

    oar_version = None
    rem = _remaining()
    if rem <= 0:
        base["error"] = "oar_preflight_timeout"
        base["phase"] = "init_probe_timeout"
        return base
    try:
        ver_res = _run_sync(runner, [*prefix, "--version"], cwd=cwd, env=env_map, timeout=rem)
        if ver_res.returncode == 0:
            oar_version = _parse_oar_version(ver_res.stdout)
    except (OSError, subprocess.SubprocessError, TimeoutError):
        oar_version = None
    base["oar_version"] = oar_version
    if enforce_pin and oar_version is not None and oar_version != OAR_PINNED_VERSION:
        base["error"] = "oar_version_mismatch"
        return base

    if not check_auth:
        base.update(ok=True, status="READY", waiting_reason=None, auth_state="UNCHECKED")
        return base

    rem = _remaining()
    if rem <= 0:
        base["error"] = "oar_preflight_timeout"
        base["phase"] = "init_probe_timeout"
        return base
    try:
        auth_res = _run_sync(
            runner,
            [*prefix, "orient", runtime, "--depth", "account", "--json"],
            cwd=cwd,
            env=env_map,
            timeout=rem,
        )
    except (subprocess.TimeoutExpired, TimeoutError):
        base["error"] = "oar_auth_status_unverified"
        base["phase"] = "init_probe_timeout"
        return base
    except (OSError, subprocess.SubprocessError):
        base["error"] = "oar_auth_status_unverified"
        return base

    payload = _parse_json_payload(auth_res.stdout, auth_res.stderr)
    quota = _normalize_quota(payload)
    base["quota"] = quota
    if _looks_like_auth_required(payload, auth_res.returncode):
        base.update(
            ok=False,
            status="WAIT_AUTH",
            waiting_reason="WAIT_AUTH",
            error="auth_required",
            auth_state="auth.required",
            auth_required=True,
            login_prompt=f"Run `{display_bin} login {runtime}` or sign in via the official {runtime} client, then retry.",
        )
        return base
    if _looks_authenticated(payload, auth_res.returncode):
        base.update(
            ok=True,
            status="READY",
            waiting_reason=None,
            error=None,
            auth_state="authenticated",
            auth_required=False,
            login_prompt=None,
        )
        return base

    base["error"] = "oar_auth_status_unverified"
    return base


class OarExecutorAdapter:
    """SEAM-02 ExecutionPort implementation wrapping @botiverse/oar@0.130.1."""

    def __init__(
        self,
        *,
        connection=None,
        store=None,
        lock=None,
        runner=None,
        authorize=None,
        record_native_event=None,
        environ=None,
        which=None,
        cwd: str | Path | None = None,
        state_dir: str | Path | None = None,
        default_runtime: str = "claude",
        timeout: float = 120.0,
        check_npx: bool = True,
        enforce_pin: bool = True,
        profiles: Mapping[str, OarProfile] | None = None,
        seat_workdir_root: str | Path | None = None,
        workdir_leases: WorkdirLeaseRegistry | None = None,
        mcp_bridge=None,
        live_input: bool = True,
    ):
        self.store = store
        self.connection = connection if connection is not None else getattr(store, "connection", None)
        if lock is not None:
            self.lock = lock
        elif store is not None and getattr(store, "lock", None) is not None:
            self.lock = store.lock
        else:
            self.lock = threading.RLock()
        self.runner = runner
        self.authorize = authorize
        self.record_native_event = record_native_event
        self.environ = dict(os.environ) if environ is None else dict(environ)
        self.which = shutil.which if which is None else which
        self.cwd = str(Path(cwd).resolve()) if cwd is not None else None
        self.state_dir = Path(state_dir).resolve() if state_dir is not None else None
        self.default_runtime = default_runtime
        self.timeout = float(timeout)
        self.check_npx = bool(check_npx)
        self.enforce_pin = bool(enforce_pin)
        self.profiles: dict[str, OarProfile] = dict(profiles or {})
        self.seat_workdir_root = str(Path(seat_workdir_root).resolve()) if seat_workdir_root is not None else None
        self.workdir_leases = workdir_leases if workdir_leases is not None else WorkdirLeaseRegistry()
        self.mcp_bridge = mcp_bridge
        self.live_input = bool(live_input)
        self._sessions: dict[str, dict[str, Any]] = {}
        self._pending_outputs: dict[str, dict[str, Any]] = {}
        self._hydrate_active_leases()

    def _resolve_profile(self, binding: Mapping[str, Any] | None) -> OarProfile | None:
        if not self.profiles or not isinstance(binding, Mapping):
            return None
        ref = binding.get("executor_ref")
        return self.profiles.get(ref) if isinstance(ref, str) else None

    def capabilities(self, execution_binding: Mapping[str, Any] | None = None) -> dict[str, Any]:
        profile = self._resolve_profile(execution_binding)
        if profile is not None:
            return profile.capabilities()
        live_flag = self.live_input
        if isinstance(execution_binding, Mapping) and execution_binding.get("live_input") is False:
            live_flag = False
        return {
            "kind": "agent_task",
            "backend_kind": "oar",
            "structured_output": True,
            "live_input": bool(live_flag),
            "resume": True,
            "native_session_id": True,
            "cancel_receipt": True,
            "mcp_support": bool(self.mcp_bridge is not None),
            "isolated_seat_workdir": bool(self.seat_workdir_root),
            "boundary": "host-configured-oar",
            "sandbox_verified": False,
        }

    def _live_input_enabled(self, session: Mapping[str, Any]) -> bool:
        binding = session.get("execution_binding") if isinstance(session, Mapping) else None
        if isinstance(binding, Mapping) and binding.get("live_input") is False:
            return False
        profile = self._resolve_profile(binding)
        if profile is not None:
            return bool(profile.live_input)
        return bool(self.live_input)

    def scoped_mcp_bridge(self, binding: Mapping[str, Any], identity) -> ScopedMcpBridge:
        profile = self._resolve_profile(binding)
        allowed = profile.mcp_tool_scopes if profile is not None else ()
        requested = binding.get("mcp_tool_scopes") if isinstance(binding, Mapping) else None
        scopes = validate_mcp_tool_scopes(requested) if requested is not None else allowed
        if profile is not None and not set(scopes) <= set(profile.mcp_tool_scopes):
            raise PermissionError("mcp_scope_escalation_denied")
        pinned_gens: dict[str, int] = {}
        pinned_grants: dict[str, str] = {}
        raw_tools = binding.get("mcp_tools") if isinstance(binding, Mapping) else None
        if isinstance(raw_tools, (list, tuple)):
            for item in raw_tools:
                if isinstance(item, Mapping) and isinstance(item.get("tool_key"), str):
                    if item.get("generation") is not None:
                        pinned_gens[item["tool_key"]] = item["generation"]
                    if item.get("grant_id") is not None:
                        pinned_grants[item["tool_key"]] = item["grant_id"]
        return ScopedMcpBridge(
            self.mcp_bridge,
            identity,
            scopes,
            session_id=binding.get("native_session_key") if isinstance(binding, Mapping) else None,
            run_id=binding.get("task_id") if isinstance(binding, Mapping) else None,
            pinned_generations=pinned_gens or None,
            pinned_grant_ids=pinned_grants or None,
        )

    def _resolve_run_cwd(
        self,
        attempt_id: str,
        binding: Mapping[str, Any],
        profile: OarProfile | None,
        *,
        create: bool = True,
    ) -> tuple[str | None, bool]:
        if profile is not None:
            return profile.resolve_cwd(attempt_id, binding, create=create), bool(profile.seat_workdir_root)
        if self.seat_workdir_root is not None:
            raw_seat = binding.get("seat_id") or binding.get("task_id") or attempt_id
            return resolve_seat_workdir(self.seat_workdir_root, str(raw_seat), create=create), True
        return self.cwd, False

    def preflight(
        self,
        execution_binding: dict[str, Any] | None = None,
        *,
        check_auth: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        binding = execution_binding or {}
        profile = self._resolve_profile(binding)
        env_map = dict(self.environ)
        if profile is not None and profile.oar_bin:
            env_map["MIMI_OAR_BIN"] = profile.oar_bin
        runtime = str(
            (profile.runtime if profile is not None else None)
            or binding.get("oar_runtime")
            or binding.get("runtime")
            or self.default_runtime
        )
        check_npx = profile.check_npx if profile is not None else self.check_npx
        enforce_pin = profile.enforce_pin if profile is not None else self.enforce_pin
        pf_cwd = profile.cwd if profile is not None else self.cwd
        budget = min(self.timeout, 15.0) if timeout is None else max(0.05, float(timeout))
        return preflight_oar(
            runtime=runtime,
            runner=self.runner,
            environ=env_map,
            which=self.which,
            cwd=pf_cwd,
            check_auth=check_auth,
            check_npx=check_npx,
            enforce_pin=enforce_pin,
            timeout=budget,
        )

    async def preflight_async(
        self,
        execution_binding: dict[str, Any] | None = None,
        *,
        check_auth: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Run OAR preflight off the shared event loop under a finite deadline."""
        budget = min(self.timeout, 15.0) if timeout is None else max(0.05, float(timeout))
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.preflight, execution_binding, check_auth=check_auth, timeout=budget),
                timeout=budget,
            )
        except asyncio.TimeoutError:
            return {
                "ok": False,
                "status": "WAIT_CAPABILITY",
                "waiting_reason": "WAIT_CAPABILITY",
                "error": "oar_preflight_timeout",
                "phase": "init_probe_timeout",
                "quota": "UNKNOWN",
            }

    def _ensure_pending_table(self) -> bool:
        if self.connection is None:
            return False
        with self.lock:
            if self.connection.in_transaction:
                raise RuntimeError("PERSISTENCE_FAILED: oar pending table inside caller transaction")
            with self.connection:
                self.connection.execute(
                    "CREATE TABLE IF NOT EXISTS mimi_oar_pending_outputs "
                    "(attempt_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
                )
        return True

    def _save_pending_output(self, session: dict[str, Any], payload: dict[str, Any]) -> None:
        attempt_id = session["attempt_id"]
        cloned = copy.deepcopy(payload)
        session["pending_output"] = cloned
        if self._ensure_pending_table():
            with self.lock:
                if self.connection.in_transaction:
                    raise RuntimeError("PERSISTENCE_FAILED: oar operation inside caller transaction")
                with self.connection:
                    self.connection.execute(
                        "INSERT INTO mimi_oar_pending_outputs(attempt_id, payload) VALUES(?, ?) "
                        "ON CONFLICT(attempt_id) DO UPDATE SET payload=excluded.payload",
                        (attempt_id, canonical(cloned)),
                    )
            self._pending_outputs.pop(attempt_id, None)
        elif self.state_dir is not None:
            self._save_state_file(session)
            self._pending_outputs.pop(attempt_id, None)
        else:
            self._pending_outputs[attempt_id] = cloned

    def _load_pending_output(self, attempt_id: str, session: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if attempt_id in self._pending_outputs:
            return copy.deepcopy(self._pending_outputs[attempt_id])
        if isinstance(session, dict) and isinstance(session.get("pending_output"), dict):
            return copy.deepcopy(session["pending_output"])
        if self.connection is not None:
            with self.lock:
                exists = self.connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_oar_pending_outputs'"
                ).fetchone()
                if exists is not None:
                    row = self.connection.execute(
                        "SELECT payload FROM mimi_oar_pending_outputs WHERE attempt_id=?",
                        (attempt_id,),
                    ).fetchone()
                    if row is not None:
                        return json.loads(row[0])
        return None

    def _clear_pending_output(self, attempt_id: str, session: dict[str, Any] | None = None) -> None:
        self._pending_outputs.pop(attempt_id, None)
        if isinstance(session, dict):
            session.pop("pending_output", None)
        if self.connection is not None:
            with self.lock:
                exists = self.connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_oar_pending_outputs'"
                ).fetchone()
                if exists is not None:
                    if self.connection.in_transaction:
                        raise RuntimeError("PERSISTENCE_FAILED: oar operation inside caller transaction")
                    with self.connection:
                        self.connection.execute(
                            "DELETE FROM mimi_oar_pending_outputs WHERE attempt_id=?",
                            (attempt_id,),
                        )

    @staticmethod
    def _is_quiet_confirmed(session: dict[str, Any], payload: dict[str, Any]) -> bool:
        if not isinstance(payload, dict):
            return False
        if payload.get("quiet") is False or payload.get("process_quiet") is False:
            return False
        if payload.get("background_active") is True:
            return False
        for key in ("active_processes", "active_subtasks", "running_children", "pending_background"):
            val = payload.get(key)
            if isinstance(val, (list, tuple, set, dict)) and len(val) > 0:
                return False
            if isinstance(val, int) and val > 0:
                return False
        explicit_quiet = (
            payload.get("quiet") is True
            or payload.get("process_quiet") is True
            or payload.get("background_tools") == "ended"
            or payload.get("subwork") == "ended"
        )
        if not explicit_quiet:
            return False
        binding = session.get("execution_binding") if isinstance(session.get("execution_binding"), dict) else {}
        expected_artifacts = binding.get("expected_artifacts") or payload.get("expected_artifacts")
        if isinstance(expected_artifacts, (list, tuple)) and expected_artifacts:
            run_cwd = session.get("run_cwd")
            base = Path(run_cwd).resolve() if isinstance(run_cwd, str) and run_cwd.strip() else None
            for art in expected_artifacts:
                if not isinstance(art, str) or not art.strip():
                    return False
                p = Path(art.strip())
                if not p.is_absolute():
                    if base is None:
                        return False
                    p = (base / p).resolve()
                if not p.is_file():
                    return False
        return True

    def _has_native_tables(self) -> bool:
        if self.connection is None:
            return False
        with self.lock:
            row = self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_native_bindings'"
            ).fetchone()
            return row is not None

    def _db_write(self, sql: str, args: tuple[Any, ...]) -> None:
        if not self._has_native_tables():
            return
        with self.lock:
            if self.connection.in_transaction:
                raise RuntimeError("PERSISTENCE_FAILED: oar operation inside caller transaction")
            with self.connection:
                self.connection.execute(sql, args)

    def _state_file(self, attempt_id: str) -> Path | None:
        if self.state_dir is None:
            return None
        return self.state_dir / f"{attempt_id}.json"

    def _save_state_file(self, session: dict[str, Any]) -> None:
        path = self._state_file(session["attempt_id"])
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(canonical(session), encoding="utf-8")
        tmp.replace(path)

    def _ensure_deliveries_table(self) -> bool:
        if self.connection is None:
            return False
        with self.lock:
            if self.connection.in_transaction:
                raise RuntimeError("PERSISTENCE_FAILED: oar deliveries table inside caller transaction")
            with self.connection:
                self.connection.execute(
                    "CREATE TABLE IF NOT EXISTS mimi_oar_deliveries "
                    "(delivery_id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, "
                    "canonical TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL)"
                )
        return True

    def _save_delivery_record(self, session: dict[str, Any], delivery_id: str, record: dict[str, Any]) -> None:
        if self._ensure_deliveries_table():
            with self.lock:
                if self.connection.in_transaction:
                    raise RuntimeError("PERSISTENCE_FAILED: oar delivery write inside caller transaction")
                with self.connection:
                    self.connection.execute(
                        "INSERT INTO mimi_oar_deliveries(delivery_id, attempt_id, canonical, status, payload) "
                        "VALUES(?, ?, ?, ?, ?) "
                        "ON CONFLICT(delivery_id) DO UPDATE SET "
                        "canonical=excluded.canonical, status=excluded.status, payload=excluded.payload",
                        (
                            delivery_id,
                            session["attempt_id"],
                            record["canonical"],
                            record.get("status", "INFLIGHT"),
                            canonical({"input": record.get("input"), "basis": record.get("basis")}),
                        ),
                    )
        self._save_state_file(session)

    def _delete_delivery_record(self, session: dict[str, Any], delivery_id: str) -> None:
        session.get("deliveries", {}).pop(delivery_id, None)
        if self.connection is not None:
            with self.lock:
                exists = self.connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_oar_deliveries'"
                ).fetchone()
                if exists is not None and not self.connection.in_transaction:
                    with self.connection:
                        self.connection.execute(
                            "DELETE FROM mimi_oar_deliveries WHERE delivery_id=?",
                            (delivery_id,),
                        )
        self._save_state_file(session)

    def _load_delivery_records(self, attempt_id: str) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        if self.connection is None:
            return out
        with self.lock:
            exists = self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_oar_deliveries'"
            ).fetchone()
            if exists is None:
                return out
            rows = self.connection.execute(
                "SELECT delivery_id, canonical, status, payload FROM mimi_oar_deliveries WHERE attempt_id=?",
                (attempt_id,),
            ).fetchall()
        for did, canon, st, raw_payload in rows:
            try:
                parsed = json.loads(raw_payload) if raw_payload else {}
            except ValueError:
                parsed = {}
            out[did] = {
                "status": st or "UNKNOWN",
                "canonical": canon,
                "input": parsed.get("input"),
                "basis": parsed.get("basis"),
            }
        return out

    def _ensure_session_meta_table(self) -> bool:
        if self.connection is None:
            return False
        with self.lock:
            if self.connection.in_transaction:
                return False
            with self.connection:
                self.connection.execute(
                    "CREATE TABLE IF NOT EXISTS mimi_oar_session_meta "
                    "(attempt_id TEXT PRIMARY KEY, run_cwd TEXT)"
                )
        return True

    def _save_session_meta(self, attempt_id: str, run_cwd: str | None) -> None:
        if run_cwd is None or not self._ensure_session_meta_table():
            return
        with self.lock:
            if self.connection.in_transaction:
                return
            with self.connection:
                self.connection.execute(
                    "INSERT INTO mimi_oar_session_meta(attempt_id, run_cwd) VALUES(?, ?) "
                    "ON CONFLICT(attempt_id) DO UPDATE SET run_cwd=excluded.run_cwd",
                    (attempt_id, str(run_cwd)),
                )

    def _load_session_meta(self, attempt_id: str) -> str | None:
        if self.connection is None:
            return None
        with self.lock:
            exists = self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_oar_session_meta'"
            ).fetchone()
            if exists is None:
                return None
            row = self.connection.execute(
                "SELECT run_cwd FROM mimi_oar_session_meta WHERE attempt_id=?",
                (attempt_id,),
            ).fetchone()
            return row[0] if row and isinstance(row[0], str) and row[0] else None

    def _hydrate_active_leases(self) -> None:
        """Restore workdir_leases for active non-terminal OAR sessions after cold restart."""
        if self.connection is not None and self._has_native_tables():
            with self.lock:
                rows = self.connection.execute(
                    "SELECT attempt_id, native_ref, phase FROM mimi_native_bindings WHERE phase != 'TERMINAL'"
                ).fetchall()
            for attempt_id, ref_json, _phase in rows:
                try:
                    ref = json.loads(ref_json) if ref_json else {}
                except ValueError:
                    continue
                if isinstance(ref, dict) and ref.get("backend_kind") == "oar":
                    self._load_session(attempt_id)
        if self.state_dir is not None and self.state_dir.is_dir():
            for path in sorted(self.state_dir.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                if isinstance(data, dict) and isinstance(data.get("attempt_id"), str):
                    if data.get("status") not in _TERMINAL_STATUSES and data.get("run_cwd"):
                        self.workdir_leases.acquire(data["attempt_id"], data["run_cwd"])

    def _sync_db_binding(self, session: dict[str, Any]) -> None:
        if not self._has_native_tables():
            self._save_state_file(session)
            return
        attempt_id = session["attempt_id"]
        content_json = canonical({"basis": session["basis"], "execution_binding": session["execution_binding"]})
        ref_json = canonical(session["native_ref"])
        phase = self._phase_for_status(session["status"])
        with self.lock:
            if self.connection.in_transaction:
                raise RuntimeError("PERSISTENCE_FAILED: oar operation inside caller transaction")
            existing = self.connection.execute(
                "SELECT attempt_id FROM mimi_native_bindings WHERE attempt_id=?",
                (attempt_id,),
            ).fetchone()
            with self.connection:
                if existing is None:
                    self.connection.execute(
                        "INSERT INTO mimi_native_bindings(attempt_id,content,native_ref,phase,stop_id,result_ref,session_id) VALUES(?,?,?,?,?,?,?)",
                        (
                            attempt_id,
                            content_json,
                            ref_json,
                            phase,
                            session.get("stop_id"),
                            session.get("result_ref"),
                            session.get("external_session_id"),
                        ),
                    )
                else:
                    self.connection.execute(
                        "UPDATE mimi_native_bindings SET phase=?, stop_id=?, result_ref=?, session_id=? WHERE attempt_id=?",
                        (
                            phase,
                            session.get("stop_id"),
                            session.get("result_ref"),
                            session.get("external_session_id"),
                            attempt_id,
                        ),
                    )
        if session.get("run_cwd"):
            self._save_session_meta(attempt_id, session["run_cwd"])
        self._save_state_file(session)

    @staticmethod
    def _phase_for_status(status: str) -> str:
        if status in _TERMINAL_STATUSES:
            return "TERMINAL"
        if status in ("WAIT_USER", "WAIT_AUTH", "WAIT_CAPABILITY", "WAIT_RESOURCE", "BOUND", "RUNNING", "UNKNOWN"):
            return status
        return "UNKNOWN"

    def _emit_event(self, session: dict[str, Any], kind: str, evidence: dict[str, Any], *, fact_id: str | None = None) -> dict[str, Any]:
        attempt_id = session["attempt_id"]
        native_ref = session["native_ref"]
        event_id = f"{native_ref['execution_id']}:{fact_id or kind}"
        for existing in session["events"]:
            if existing["event_id"] == event_id:
                return existing
        seq = len(session["events"]) + 1
        if self._has_native_tables():
            with self.lock:
                row = self.connection.execute(
                    "SELECT payload FROM mimi_native_events WHERE event_id=?",
                    (event_id,),
                ).fetchone()
                if row is not None:
                    event = json.loads(row[0])
                    session["events"].append(event)
                    return event
                seq = self.connection.execute(
                    "SELECT COALESCE(MAX(native_seq),0)+1 FROM mimi_native_events WHERE attempt_id=?",
                    (attempt_id,),
                ).fetchone()[0]
        event = {
            "event_id": event_id,
            "attempt_id": attempt_id,
            "native_ref": copy.deepcopy(native_ref),
            "native_seq": seq,
            "kind": kind,
            "evidence_ref": event_id,
            **copy.deepcopy(evidence),
        }
        if self._has_native_tables():
            if self.connection.in_transaction:
                raise RuntimeError("PERSISTENCE_FAILED: nested oar event transaction")
            with self.lock:
                with self.connection:
                    self.connection.execute(
                        "INSERT INTO mimi_native_events(event_id,attempt_id,native_seq,payload,applied) VALUES(?,?,?,?,0)",
                        (event_id, attempt_id, seq, canonical(event)),
                    )
        session["events"].append(event)
        self._save_state_file(session)
        if callable(self.record_native_event):
            try:
                self.record_native_event(copy.deepcopy(event))
                if self._has_native_tables():
                    self._db_write("UPDATE mimi_native_events SET applied=1 WHERE event_id=?", (event_id,))
            except Exception:
                pass
        return event

    def _load_session(self, attempt_id: str) -> dict[str, Any] | None:
        if attempt_id in self._sessions:
            return self._sessions[attempt_id]
        path = self._state_file(attempt_id)
        if path is not None and path.is_file():
            session = json.loads(path.read_text(encoding="utf-8"))
            for did, drec in (session.get("deliveries") or {}).items():
                if isinstance(drec, dict) and "canonical" not in drec:
                    drec["canonical"] = canonical({"input": drec.get("input"), "basis": drec.get("basis")})
            if session.get("status") not in _TERMINAL_STATUSES and session.get("run_cwd"):
                self.workdir_leases.acquire(attempt_id, session["run_cwd"])
            self._sessions[attempt_id] = session
            return session
        if not self._has_native_tables():
            return None
        with self.lock:
            row = self.connection.execute(
                "SELECT content,native_ref,phase,stop_id,result_ref,session_id FROM mimi_native_bindings WHERE attempt_id=?",
                (attempt_id,),
            ).fetchone()
            if row is None:
                return None
            ev_rows = self.connection.execute(
                "SELECT payload FROM mimi_native_events WHERE attempt_id=? ORDER BY native_seq",
                (attempt_id,),
            ).fetchall()
        content = json.loads(row[0])
        native_ref = json.loads(row[1])
        phase = row[2]
        stop_id = row[3]
        result_ref = row[4]
        ext_sid = row[5]
        events = [json.loads(r[0]) for r in ev_rows]
        status = phase
        result_capsule = None
        quota: Any = "UNKNOWN"
        error = None
        prompt = None
        deliveries: dict[str, Any] = self._load_delivery_records(attempt_id)
        for ev in events:
            kind = ev.get("kind")
            if ev.get("external_session_id") and not ext_sid:
                ext_sid = ev["external_session_id"]
            if kind == "input_queued" and ev.get("delivery_id"):
                d_input = ev.get("input")
                d_basis = ev.get("basis")
                deliveries[ev["delivery_id"]] = {
                    "status": "QUEUED",
                    "canonical": canonical({"input": d_input, "basis": d_basis}),
                    "input": d_input,
                    "basis": d_basis,
                }
            elif kind == "waiting_user":
                status = "WAIT_USER"
                prompt = ev.get("prompt") or ev.get("reason")
            elif kind == "waiting_auth":
                status = "WAIT_AUTH"
            elif kind == "execution_error":
                if ev.get("stop_gate") == "cancelled" or stop_id:
                    status = "CANCELLED"
                elif phase == "TERMINAL":
                    status = "FAILED"
                else:
                    status = "UNKNOWN"
                error = ev.get("error")
            elif kind == "execution_finished":
                status = "COMPLETED"
                result_ref = ev.get("result_ref") or result_ref
                result_capsule = ev.get("result_capsule")
                receipt = ev.get("receipt") if isinstance(ev.get("receipt"), dict) else {}
                rows = receipt.get("results") if isinstance(receipt.get("results"), list) else []
                if rows and isinstance(rows[0], dict) and "quota" in rows[0]:
                    quota = _normalize_quota({"quota": rows[0]["quota"], "quota_verified": True})
                    if rows[0]["quota"] == "UNKNOWN":
                        quota = "UNKNOWN"
            elif kind == "execution_quiet" and stop_id and status != "COMPLETED":
                status = "CANCELLED"
        if phase == "TERMINAL" and status not in _TERMINAL_STATUSES:
            status = "CANCELLED" if stop_id else "FAILED"
        exec_binding = content.get("execution_binding") or {}
        run_cwd = self._load_session_meta(attempt_id)
        if run_cwd is None and isinstance(exec_binding, dict):
            try:
                run_cwd, _ = self._resolve_run_cwd(
                    attempt_id, exec_binding, self._resolve_profile(exec_binding), create=False
                )
            except (ValueError, ContractError, OSError):
                run_cwd = self.cwd
        if status not in _TERMINAL_STATUSES and run_cwd:
            self.workdir_leases.acquire(attempt_id, run_cwd)
        session = {
            "attempt_id": attempt_id,
            "basis": content.get("basis"),
            "execution_binding": exec_binding,
            "content_canonical": canonical(content),
            "native_ref": native_ref,
            "runtime": native_ref.get("runtime", self.default_runtime),
            "external_session_id": ext_sid,
            "run_cwd": run_cwd,
            "status": status,
            "stop_id": stop_id,
            "result_ref": result_ref,
            "result_capsule": result_capsule,
            "quota": quota,
            "error": error,
            "prompt": prompt,
            "deliveries": deliveries,
            "events": events,
        }
        self._sessions[attempt_id] = session
        return session

    def _find_by_native_ref(self, native_ref: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(native_ref, dict):
            return None
        target = canonical(native_ref)
        for session in self._sessions.values():
            if canonical(session["native_ref"]) == target:
                return session
        if self._has_native_tables():
            with self.lock:
                row = self.connection.execute(
                    "SELECT attempt_id FROM mimi_native_bindings WHERE native_ref=?",
                    (target,),
                ).fetchone()
            if row is not None:
                return self._load_session(row[0])
        if self.state_dir is not None and self.state_dir.is_dir():
            for path in sorted(self.state_dir.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                if isinstance(data, dict) and canonical(data.get("native_ref")) == target:
                    self._sessions[data["attempt_id"]] = data
                    return data
        return None

    def _authorized(self, binding: dict[str, Any], action: str, details: dict[str, Any]) -> bool:
        if self.authorize is None:
            return True
        try:
            return self.authorize(copy.deepcopy(binding), action, copy.deepcopy(details)) is True
        except Exception:
            return False

    @staticmethod
    def _is_external_side_effect(input_data: Any) -> str | None:
        if not isinstance(input_data, dict):
            return None
        kind = str(input_data.get("kind") or "").strip().lower()
        action_type = str(input_data.get("action_type") or input_data.get("effect_type") or "").strip().lower()
        if kind in _SIDE_EFFECT_KINDS:
            return kind
        if action_type in _SIDE_EFFECT_KINDS or action_type in ("send", "mutate_external"):
            return action_type
        if input_data.get("external_send") is True:
            return "external_send"
        side_effect = input_data.get("side_effect")
        if side_effect:
            return str(side_effect)
        return None

    @staticmethod
    def _has_explicit_send_authority(effect_name: str, input_data: dict[str, Any], basis: dict[str, Any] | None, binding: dict[str, Any]) -> bool:
        if isinstance(input_data, dict) and input_data.get("user_authorized") is False:
            return False
        if isinstance(basis, dict):
            if basis.get("authorized_external_send") is True or basis.get("user_authorized") is True:
                return True
            allowed = basis.get("authorized_effects") or basis.get("authorized_actions") or ()
            if isinstance(allowed, (list, tuple, set)) and (effect_name in allowed or "*" in allowed):
                return True
        allowed_binding = binding.get("authorized_effects") or ()
        if isinstance(allowed_binding, (list, tuple, set)) and effect_name in allowed_binding:
            return bool(isinstance(basis, dict) and basis.get("user_permission_ref"))
        return False

    @staticmethod
    def _extract_input_text(input_data: Any) -> str:
        if isinstance(input_data, str):
            return input_data
        if not isinstance(input_data, dict):
            return canonical(input_data)
        for key in ("text", "prompt", "message", "body", "content", "summary"):
            val = input_data.get(key)
            if isinstance(val, str) and val.strip():
                return val
        for nested_key in ("content_ref", "amendment"):
            nested = input_data.get(nested_key)
            if isinstance(nested, dict):
                for key in ("text", "goal", "body", "content", "summary", "reason"):
                    val = nested.get(key)
                    if isinstance(val, str) and val.strip():
                        return val
        return canonical(input_data)

    @staticmethod
    def _extract_result_body(payload: dict[str, Any]) -> str | None:
        if isinstance(payload.get("result_capsule"), dict):
            cap = payload["result_capsule"]
            for key in ("body", "content", "text"):
                val = cap.get(key)
                if isinstance(val, str) and val:
                    return val
        for key in ("body", "output", "result", "summary", "text", "response"):
            val = payload.get(key)
            if isinstance(val, str) and val:
                return val
            if isinstance(val, dict):
                for sub in ("body", "text", "summary", "content"):
                    sval = val.get(sub)
                    if isinstance(sval, str) and sval:
                        return sval
        return None

    @staticmethod
    def _classify_payload_status(payload: dict[str, Any], returncode: int) -> str:
        if _looks_like_auth_required(payload, returncode):
            return "WAIT_AUTH"
        raw_status = str(payload.get("status") or payload.get("state") or "").strip().lower()
        if raw_status in _WAIT_USER_TOKENS or payload.get("user_input_required") is True:
            return "WAIT_USER"
        if raw_status in _CANCELLED_TOKENS:
            return "CANCELLED"
        if raw_status in _FAILED_TOKENS:
            return "FAILED"
        if raw_status in _COMPLETED_TOKENS:
            return "COMPLETED"
        if raw_status in _RUNNING_TOKENS:
            return "RUNNING"
        if returncode != 0:
            return "FAILED"
        if OarExecutorAdapter._extract_result_body(payload) is not None:
            return "COMPLETED"
        return "UNKNOWN"

    def _build_capsule(self, runtime: str, session_id: str | None, attempt_id: str, body: str, upstream_ref: str | None = None) -> tuple[str, dict[str, Any]]:
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if isinstance(upstream_ref, str) and upstream_ref.strip():
            result_ref = upstream_ref.strip()
            if "@sha256:" in result_ref:
                _, ref_digest = result_ref.rsplit("@sha256:", 1)
                if ref_digest.lower() != digest:
                    raise ValueError("RESULT_CAPSULE_SHA256_MISMATCH")
        else:
            result_ref = f"oar://{runtime}/{session_id or attempt_id}@sha256:{digest}"
        capsule = {
            "result_ref": result_ref,
            "body": body,
            "sha256": digest,
            "byte_length": len(body.encode("utf-8")),
        }
        return result_ref, capsule

    def _finalize_completed(self, session: dict[str, Any], payload: dict[str, Any], quota: Any) -> dict[str, Any]:
        attempt_id = session["attempt_id"]
        runtime = session["runtime"]
        ext_sid = session.get("external_session_id")
        body = self._extract_result_body(payload)
        if not isinstance(body, str) or body == "":
            session["status"] = "FAILED"
            session["error"] = "RESULT_CAPSULE_MISSING_BODY"
            session["quota"] = quota
            self._emit_event(
                session,
                "execution_error",
                {"basis": session["basis"], "error": "RESULT_CAPSULE_MISSING_BODY", "external_session_id": ext_sid},
                fact_id="error:missing_body",
            )
            self._emit_event(session, "execution_quiet", {"reason": "oar_result_capsule_missing_body"})
            self.workdir_leases.release(attempt_id)
            self._sync_db_binding(session)
            return {
                "status": "FAILED",
                "error": "RESULT_CAPSULE_MISSING_BODY",
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": ext_sid,
                "quota": quota,
                "evidence_ref": f"oar:failed:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }

        upstream_ref = payload.get("result_ref")
        if isinstance(payload.get("result_capsule"), dict):
            upstream_ref = payload["result_capsule"].get("result_ref") or upstream_ref
        try:
            result_ref, capsule = self._build_capsule(runtime, ext_sid, attempt_id, body, upstream_ref=upstream_ref)
        except ValueError as exc:
            session["status"] = "FAILED"
            session["error"] = str(exc)
            session["quota"] = quota
            self._emit_event(
                session,
                "execution_error",
                {"basis": session["basis"], "error": str(exc), "external_session_id": ext_sid},
                fact_id="error:capsule_mismatch",
            )
            self._emit_event(session, "execution_quiet", {"reason": "oar_result_capsule_mismatch"})
            self.workdir_leases.release(attempt_id)
            self._sync_db_binding(session)
            return {
                "status": "FAILED",
                "error": str(exc),
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": ext_sid,
                "quota": quota,
                "evidence_ref": f"oar:failed:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }

        self._emit_event(
            session,
            "execution_started",
            {"basis": session["basis"], "external_session_id": ext_sid},
        )
        delivery_ids = sorted(session.get("deliveries", {}).keys())
        final_basis = session.get("latest_basis") or session["basis"]
        if delivery_ids:
            trace_id = f"{session['native_ref']['execution_id']}:trace:final"
            self._emit_event(
                session,
                "request_included",
                {"request_trace_id": trace_id, "delivery_ids": delivery_ids, "basis": final_basis},
                fact_id="request_included:final",
            )
            self._emit_event(
                session,
                "step_observed",
                {"request_trace_id": trace_id},
                fact_id="step_observed:final",
            )

        receipt_id = f"{session['native_ref']['execution_id']}:receipt"
        receipt = {
            "results": [
                {
                    "status": "completed",
                    "summary": body,
                    "external_session_id": ext_sid,
                    "quota": quota,
                }
            ],
            "result_capsule": capsule,
            "executor": {
                "backend_kind": "oar",
                "package": OAR_PACKAGE,
                "version": OAR_PINNED_VERSION,
                "commit": OAR_PINNED_COMMIT,
                "runtime": runtime,
            },
        }
        quiet_confirmed = self._is_quiet_confirmed(session, payload)
        self._emit_event(
            session,
            "execution_finished",
            {
                "receipt_id": receipt_id,
                "result_ref": result_ref,
                "basis": final_basis,
                "result_capsule": capsule,
                "receipt": receipt,
                "external_session_id": ext_sid,
            },
        )
        if quiet_confirmed:
            self._emit_event(session, "execution_quiet", {"reason": "oar_session_completed"})
            self.workdir_leases.release(attempt_id)
        session["status"] = "COMPLETED"
        session["quiet"] = bool(quiet_confirmed)
        session["result_ref"] = result_ref
        session["result_capsule"] = capsule
        session["quota"] = quota
        self._clear_pending_output(attempt_id, session)
        self._sync_db_binding(session)
        return {
            "status": "COMPLETED",
            "quiet": bool(quiet_confirmed),
            "native_ref": copy.deepcopy(session["native_ref"]),
            "external_session_id": ext_sid,
            "result_ref": result_ref,
            "result_capsule": copy.deepcopy(capsule),
            "quota": copy.deepcopy(quota),
            "evidence_ref": f"oar:completed:{attempt_id}",
            "events": copy.deepcopy(session["events"]),
        }

    async def ensure_started(self, attempt_id: str, basis: dict[str, Any], execution_binding: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(attempt_id, str) or not attempt_id:
            return {"status": "WAIT_CAPABILITY", "error": "attempt_id_required", "quota": "UNKNOWN"}
        if not isinstance(execution_binding, dict):
            return {"status": "WAIT_CAPABILITY", "error": "execution_binding_required", "quota": "UNKNOWN"}
        if _PROHIBITED_BINDING_KEYS.intersection(execution_binding):
            return {"status": "WAIT_CAPABILITY", "error": "prohibited_binding_field", "quota": "UNKNOWN"}
        content_canonical = canonical({"basis": basis, "execution_binding": execution_binding})

        existing = self._load_session(attempt_id)
        if existing is not None:
            if existing["content_canonical"] != content_canonical:
                return {"status": "CONFLICT", "error": "IDEMPOTENCY_CONFLICT"}
            if existing["status"] not in ("WAIT_CAPABILITY", "WAIT_RESOURCE", "NOT_STARTED") or existing.get("stop_id"):
                return {
                    "status": "TERMINAL" if existing["status"] in _TERMINAL_STATUSES else existing["status"],
                    "native_ref": copy.deepcopy(existing["native_ref"]),
                    "external_session_id": existing.get("external_session_id"),
                    "result_ref": existing.get("result_ref"),
                    "quota": copy.deepcopy(existing.get("quota", "UNKNOWN")),
                }

        profile = self._resolve_profile(execution_binding)
        if self.profiles:
            if profile is None or not all(execution_binding.get(k) == v for k, v in profile.descriptor().items()):
                return {"status": "WAIT_CAPABILITY", "error": "executor_not_authorized", "quota": "UNKNOWN"}
            if "mcp_tool_scopes" in execution_binding and execution_binding["mcp_tool_scopes"] is not None:
                try:
                    req_scopes = validate_mcp_tool_scopes(execution_binding["mcp_tool_scopes"])
                except ContractError:
                    return {"status": "WAIT_CAPABILITY", "error": "mcp_scope_invalid", "quota": "UNKNOWN"}
                if not set(req_scopes) <= set(profile.mcp_tool_scopes):
                    return {"status": "WAIT_CAPABILITY", "error": "mcp_scope_escalation_denied", "quota": "UNKNOWN"}
        elif "mcp_tool_scopes" in execution_binding and execution_binding["mcp_tool_scopes"] is not None:
            try:
                validate_mcp_tool_scopes(execution_binding["mcp_tool_scopes"])
            except ContractError:
                return {"status": "WAIT_CAPABILITY", "error": "mcp_scope_invalid", "quota": "UNKNOWN"}

        if execution_binding.get("require_mcp_bridge") is True and self.mcp_bridge is None:
            return {"status": "WAIT_CAPABILITY", "error": "mcp_bridge_unavailable", "quota": "UNKNOWN"}

        if execution_binding.get("seat_id") is not None:
            try:
                sanitize_seat_id(execution_binding["seat_id"])
            except ContractError:
                return {"status": "WAIT_CAPABILITY", "error": "seat_id_invalid", "quota": "UNKNOWN"}

        raw_ext_sid = (
            execution_binding.get("resume_session_id")
            if execution_binding.get("resume_session_id") is not None
            else execution_binding.get("external_session_id")
            if execution_binding.get("external_session_id") is not None
            else (execution_binding.get("recovery_context") or {}).get("external_session_id")
        )
        initial_ext_sid: str | None = None
        if raw_ext_sid is not None:
            try:
                initial_ext_sid = validate_session_id(raw_ext_sid)
            except ContractError:
                return {"status": "WAIT_CAPABILITY", "error": "resume_session_id_invalid", "quota": "UNKNOWN"}
        elif execution_binding.get("resume_required") is True:
            return {"status": "WAIT_CAPABILITY", "error": "resume_session_id_missing", "quota": "UNKNOWN"}

        if not self._authorized(execution_binding, "start", {"attempt_id": attempt_id, "basis": basis}):
            return {"status": "WAIT_CAPABILITY", "error": "executor_not_authorized", "quota": "UNKNOWN"}

        pf = await self.preflight_async(execution_binding, check_auth=True)
        if not pf["ok"]:
            reply = {
                "status": pf["status"],
                "waiting_reason": pf["waiting_reason"],
                "error": pf["error"],
                "quota": pf.get("quota", "UNKNOWN"),
            }
            if pf.get("phase"):
                reply["phase"] = pf["phase"]
            if pf.get("auth_required"):
                reply["auth_required"] = True
                reply["auth_state"] = pf.get("auth_state", "auth.required")
                reply["login_prompt"] = pf.get("login_prompt")
            return reply

        runtime = str(
            (profile.runtime if profile is not None else None)
            or execution_binding.get("oar_runtime")
            or execution_binding.get("runtime")
            or self.default_runtime
        )
        goal = execution_binding.get("goal")
        if not isinstance(goal, str) or not goal.strip():
            return {"status": "WAIT_CAPABILITY", "error": "bounded_goal_required", "quota": "UNKNOWN"}

        try:
            run_cwd, seat_isolated = self._resolve_run_cwd(attempt_id, execution_binding, profile, create=True)
        except (ValueError, ContractError, OSError):
            return {"status": "WAIT_ENVIRONMENT", "error": "seat_workdir_invalid", "quota": "UNKNOWN"}

        if run_cwd is not None and not self.workdir_leases.acquire(attempt_id, run_cwd):
            return {
                "status": "WAIT_RESOURCE",
                "waiting_reason": "WAIT_RESOURCE",
                "error": "shared_cwd_conflict",
                "quota": pf.get("quota", "UNKNOWN"),
            }

        if existing is not None:
            session = existing
            session["status"] = "BOUND"
            session["run_cwd"] = run_cwd
            session["seat_workdir_isolated"] = seat_isolated
        else:
            native_ref = {
                "version": 1,
                "backend_kind": "oar",
                "execution_id": "oar-" + uuid.uuid4().hex,
                "runtime": runtime,
            }
            session = {
                "attempt_id": attempt_id,
                "basis": copy.deepcopy(basis),
                "execution_binding": copy.deepcopy(execution_binding),
                "content_canonical": content_canonical,
                "native_ref": native_ref,
                "runtime": runtime,
                "external_session_id": initial_ext_sid,
                "run_cwd": run_cwd,
                "seat_workdir_isolated": seat_isolated,
                "status": "BOUND",
                "stop_id": None,
                "result_ref": None,
                "result_capsule": None,
                "quota": pf.get("quota", "UNKNOWN"),
                "error": None,
                "prompt": None,
                "deliveries": {},
                "events": [],
            }
            self._sessions[attempt_id] = session
        self._sync_db_binding(session)

        cmd = [*pf["oar_argv"], "run", runtime, goal, "--json"]
        if session.get("external_session_id"):
            cmd.extend(["--resume", str(session["external_session_id"])])
        if run_cwd:
            cmd.extend(["--cwd", run_cwd])

        run_env = dict(self.environ)
        if profile is not None and profile.oar_bin:
            run_env["MIMI_OAR_BIN"] = profile.oar_bin
        run_timeout = profile.timeout if profile is not None else self.timeout

        try:
            res = await _run_async(self.runner, cmd, cwd=run_cwd, env=run_env, timeout=run_timeout)
        except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
            session["status"] = "UNKNOWN"
            session["error"] = type(exc).__name__
            self._sync_db_binding(session)
            return {
                "status": "UNKNOWN",
                "error": type(exc).__name__,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": "UNKNOWN",
            }

        payload = _parse_json_payload(res.stdout, res.stderr)
        quota = _normalize_quota(payload)
        if quota == "UNKNOWN":
            quota = pf.get("quota", "UNKNOWN")
        session["quota"] = quota
        ext_sid = payload.get("session_id") or payload.get("external_session_id") or payload.get("thread_id")
        if isinstance(ext_sid, str) and ext_sid.strip():
            session["external_session_id"] = ext_sid.strip()

        classified = self._classify_payload_status(payload, res.returncode)
        if classified == "WAIT_AUTH":
            session["status"] = "WAIT_AUTH"
            login_prompt = f"Run `{pf['oar_bin']} login {runtime}` or sign in via the official {runtime} client, then retry."
            self._emit_event(
                session,
                "waiting_auth",
                {"reason": "auth.required", "login_prompt": login_prompt, "external_session_id": session.get("external_session_id")},
            )
            self._sync_db_binding(session)
            return {
                "status": "WAIT_AUTH",
                "waiting_reason": "WAIT_AUTH",
                "error": "auth_required",
                "auth_required": True,
                "auth_state": "auth.required",
                "login_prompt": login_prompt,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": quota,
                "events": copy.deepcopy(session["events"]),
            }
        if classified == "WAIT_USER":
            session["status"] = "WAIT_USER"
            prompt = payload.get("prompt") or payload.get("question") or payload.get("reason") or "User input required"
            session["prompt"] = prompt
            self._emit_event(
                session,
                "waiting_user",
                {"prompt": prompt, "external_session_id": session.get("external_session_id")},
            )
            self._sync_db_binding(session)
            return {
                "status": "WAIT_USER",
                "waiting_reason": "WAIT_USER",
                "prompt": prompt,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": quota,
                "events": copy.deepcopy(session["events"]),
            }
        if classified == "FAILED":
            session["status"] = "FAILED"
            err = str(payload.get("error") or f"oar_exit_{res.returncode}")
            session["error"] = err
            self._emit_event(
                session,
                "execution_error",
                {"basis": session["basis"], "error": err, "external_session_id": session.get("external_session_id")},
            )
            self._emit_event(session, "execution_quiet", {"reason": "oar_start_failed"})
            self.workdir_leases.release(attempt_id)
            self._sync_db_binding(session)
            return {
                "status": "FAILED",
                "error": err,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": quota,
                "events": copy.deepcopy(session["events"]),
            }

        self._emit_event(
            session,
            "execution_started",
            {
                "basis": session["basis"],
                "external_session_id": session.get("external_session_id"),
                "seat_workdir_isolated": seat_isolated,
            },
        )
        if classified == "COMPLETED":
            self._save_pending_output(session, payload)
            session["status"] = "RUNNING"
        else:
            session["status"] = "RUNNING"
        self._sync_db_binding(session)
        return {
            "status": "BOUND",
            "native_ref": copy.deepcopy(session["native_ref"]),
            "external_session_id": session.get("external_session_id"),
            "seat_workdir_isolated": seat_isolated,
            "result_ref": None,
            "quota": copy.deepcopy(quota),
            "events": copy.deepcopy(session["events"]),
        }

    async def observe(self, attempt_id: str) -> dict[str, Any]:
        session = self._load_session(attempt_id)
        if session is None:
            return {
                "status": "NOT_STARTED",
                "evidence_ref": f"oar:no-binding:{attempt_id}",
                "quota": "UNKNOWN",
                "events": [],
            }

        status = session["status"]
        if status in _TERMINAL_STATUSES:
            has_quiet = any(e.get("kind") == "execution_quiet" for e in session.get("events", []))
            if status == "COMPLETED" and not has_quiet and session.get("external_session_id"):
                pf = await self.preflight_async(session["execution_binding"], check_auth=False)
                if pf.get("ok"):
                    cmd = [*pf["oar_argv"], "orient", session["runtime"], "--json", "--session", str(session["external_session_id"])]
                    run_cwd = session.get("run_cwd") or self.cwd
                    try:
                        res = await _run_async(self.runner, cmd, cwd=run_cwd, env=self.environ, timeout=self.timeout)
                        q_payload = _parse_json_payload(res.stdout, res.stderr)
                        if self._is_quiet_confirmed(session, q_payload):
                            self._emit_event(session, "execution_quiet", {"reason": "oar_session_completed"})
                            self.workdir_leases.release(attempt_id)
                            session["quiet"] = True
                            has_quiet = True
                            self._sync_db_binding(session)
                    except (OSError, subprocess.SubprocessError, TimeoutError):
                        pass
            return {
                "status": status,
                "quiet": bool(has_quiet),
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "result_ref": session.get("result_ref"),
                "result_capsule": copy.deepcopy(session.get("result_capsule")),
                "quota": copy.deepcopy(session.get("quota", "UNKNOWN")),
                "error": session.get("error"),
                "evidence_ref": f"oar:{status.lower()}:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }

        pending_payload = self._load_pending_output(attempt_id, session)
        if status == "WAIT_USER" and pending_payload is None:
            return {
                "status": "WAIT_USER",
                "waiting_reason": "WAIT_USER",
                "prompt": session.get("prompt"),
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(session.get("quota", "UNKNOWN")),
                "evidence_ref": f"oar:wait_user:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }

        if status == "WAIT_AUTH" and pending_payload is None:
            return {
                "status": "WAIT_AUTH",
                "waiting_reason": "WAIT_AUTH",
                "error": "auth_required",
                "auth_required": True,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(session.get("quota", "UNKNOWN")),
                "evidence_ref": f"oar:wait_auth:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }

        if pending_payload is not None:
            payload = pending_payload
            returncode = 0
        else:
            if not session.get("external_session_id"):
                session["status"] = "UNKNOWN"
                self._sync_db_binding(session)
                return {
                    "status": "UNKNOWN",
                    "error": "external_session_id_unknown",
                    "native_ref": copy.deepcopy(session["native_ref"]),
                    "external_session_id": None,
                    "quota": copy.deepcopy(session.get("quota", "UNKNOWN")),
                    "evidence_ref": f"oar:unknown:{attempt_id}",
                    "events": copy.deepcopy(session["events"]),
                }
            pf = await self.preflight_async(session["execution_binding"], check_auth=False)
            if not pf["ok"]:
                return {
                    "status": "UNKNOWN",
                    "error": pf["error"],
                    "native_ref": copy.deepcopy(session["native_ref"]),
                    "external_session_id": session.get("external_session_id"),
                    "quota": "UNKNOWN",
                    "evidence_ref": f"oar:preflight:{attempt_id}",
                    "events": copy.deepcopy(session["events"]),
                }
            runtime = session["runtime"]
            cmd = [*pf["oar_argv"], "orient", runtime, "--json", "--session", str(session["external_session_id"])]
            run_cwd = session.get("run_cwd") or self.cwd
            try:
                res = await _run_async(self.runner, cmd, cwd=run_cwd, env=self.environ, timeout=self.timeout)
            except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
                session["status"] = "UNKNOWN"
                self._sync_db_binding(session)
                return {
                    "status": "UNKNOWN",
                    "error": type(exc).__name__,
                    "native_ref": copy.deepcopy(session["native_ref"]),
                    "external_session_id": session.get("external_session_id"),
                    "quota": "UNKNOWN",
                    "evidence_ref": f"oar:unknown:{attempt_id}",
                    "events": copy.deepcopy(session["events"]),
                }
            payload = _parse_json_payload(res.stdout, res.stderr)
            returncode = res.returncode

        quota = _normalize_quota(payload)
        if quota == "UNKNOWN" and session.get("quota") not in (None, "UNKNOWN"):
            quota = session["quota"]
        session["quota"] = quota
        ext_sid = payload.get("session_id") or payload.get("external_session_id") or payload.get("thread_id")
        if isinstance(ext_sid, str) and ext_sid.strip():
            session["external_session_id"] = ext_sid.strip()

        classified = self._classify_payload_status(payload, returncode)
        if classified == "COMPLETED":
            return self._finalize_completed(session, payload, quota)
        if pending_payload is not None:
            self._clear_pending_output(attempt_id, session)
        if classified == "WAIT_USER":
            session["status"] = "WAIT_USER"
            prompt = payload.get("prompt") or payload.get("question") or payload.get("reason") or "User input required"
            session["prompt"] = prompt
            self._emit_event(
                session,
                "waiting_user",
                {"prompt": prompt, "external_session_id": session.get("external_session_id")},
                fact_id=f"waiting_user:{len(session['events']) + 1}",
            )
            self._sync_db_binding(session)
            return {
                "status": "WAIT_USER",
                "waiting_reason": "WAIT_USER",
                "prompt": prompt,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(quota),
                "evidence_ref": f"oar:wait_user:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }
        if classified == "WAIT_AUTH":
            session["status"] = "WAIT_AUTH"
            self._emit_event(
                session,
                "waiting_auth",
                {"reason": "auth.required", "external_session_id": session.get("external_session_id")},
                fact_id=f"waiting_auth:{len(session['events']) + 1}",
            )
            self._sync_db_binding(session)
            return {
                "status": "WAIT_AUTH",
                "waiting_reason": "WAIT_AUTH",
                "error": "auth_required",
                "auth_required": True,
                "auth_state": "auth.required",
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(quota),
                "evidence_ref": f"oar:wait_auth:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }
        if classified == "CANCELLED":
            session["status"] = "CANCELLED"
            self._emit_event(
                session,
                "execution_error",
                {"stop_gate": "cancelled", "external_session_id": session.get("external_session_id")},
                fact_id="cancelled",
            )
            self._emit_event(session, "execution_quiet", {"reason": "oar_session_cancelled"})
            self.workdir_leases.release(attempt_id)
            self._sync_db_binding(session)
            return {
                "status": "CANCELLED",
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(quota),
                "evidence_ref": f"oar:cancelled:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }
        if classified == "FAILED":
            session["status"] = "FAILED"
            err = str(payload.get("error") or f"oar_exit_{returncode}")
            session["error"] = err
            self._emit_event(
                session,
                "execution_error",
                {"basis": session["basis"], "error": err, "external_session_id": session.get("external_session_id")},
                fact_id="failed",
            )
            self._emit_event(session, "execution_quiet", {"reason": "oar_session_failed"})
            self.workdir_leases.release(attempt_id)
            self._sync_db_binding(session)
            return {
                "status": "FAILED",
                "error": err,
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(quota),
                "evidence_ref": f"oar:failed:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }
        if classified == "RUNNING":
            session["status"] = "RUNNING"
            self._sync_db_binding(session)
            return {
                "status": "RUNNING",
                "native_ref": copy.deepcopy(session["native_ref"]),
                "external_session_id": session.get("external_session_id"),
                "quota": copy.deepcopy(quota),
                "evidence_ref": f"oar:running:{attempt_id}",
                "events": copy.deepcopy(session["events"]),
            }

        session["status"] = "UNKNOWN"
        self._sync_db_binding(session)
        return {
            "status": "UNKNOWN",
            "native_ref": copy.deepcopy(session["native_ref"]),
            "external_session_id": session.get("external_session_id"),
            "quota": copy.deepcopy(quota),
            "evidence_ref": f"oar:unknown:{attempt_id}",
            "events": copy.deepcopy(session["events"]),
        }

    async def deliver(self, delivery_id: str, native_ref: dict[str, Any], input: Any, basis: dict[str, Any]) -> dict[str, Any]:
        session = self._find_by_native_ref(native_ref)
        if session is None or session["native_ref"] != native_ref:
            return {"status": "CONFLICT", "error": "NATIVE_BINDING_MISMATCH"}

        deliveries = session.setdefault("deliveries", {})
        payload_canon = canonical({"input": input, "basis": basis})
        if delivery_id in deliveries:
            existing_d = deliveries[delivery_id]
            existing_canon = existing_d.get("canonical")
            if existing_canon is None:
                existing_canon = canonical({"input": existing_d.get("input"), "basis": existing_d.get("basis")})
                existing_d["canonical"] = existing_canon
            if existing_canon != payload_canon:
                return {"status": "CONFLICT", "error": "IDEMPOTENCY_CONFLICT"}
            if existing_d.get("status") in ("INFLIGHT", "UNKNOWN"):
                return {
                    "status": "UNKNOWN",
                    "error": "DELIVERY_REQUIRES_READBACK",
                    "reconciling": True,
                    "delivery_id": delivery_id,
                    "native_ref": copy.deepcopy(native_ref),
                    "external_session_id": session.get("external_session_id"),
                }
            return {
                "status": "ALREADY_PRESENT",
                "delivery_id": delivery_id,
                "native_ref": copy.deepcopy(native_ref),
                "external_session_id": session.get("external_session_id"),
            }

        if session["status"] in _TERMINAL_STATUSES or session.get("stop_id"):
            return {"status": "TARGET_ENDED", "native_ref": copy.deepcopy(native_ref)}

        if not self._live_input_enabled(session):
            return {
                "status": "CONFLICT",
                "error": "CAPABILITY_UNAVAILABLE:live_input",
                "live_input": False,
                "native_ref": copy.deepcopy(native_ref),
            }

        if not session.get("external_session_id"):
            return {
                "status": "CONFLICT",
                "error": "resume_session_id_missing",
                "native_ref": copy.deepcopy(native_ref),
            }

        effect_name = self._is_external_side_effect(input)
        if effect_name is not None:
            if not self._has_explicit_send_authority(effect_name, input, basis, session["execution_binding"]):
                return {
                    "status": "WAIT_AUTH",
                    "waiting_reason": "WAIT_AUTH",
                    "error": "unauthorized_external_send",
                    "blocked": True,
                    "effect": effect_name,
                    "delivery_id": delivery_id,
                    "native_ref": copy.deepcopy(native_ref),
                }

        if not self._authorized(
            session["execution_binding"],
            "deliver",
            {"delivery_id": delivery_id, "input": input, "basis": basis},
        ):
            return {
                "status": "WAIT_AUTH",
                "waiting_reason": "WAIT_AUTH",
                "error": "unauthorized_external_send",
                "blocked": True,
                "delivery_id": delivery_id,
                "native_ref": copy.deepcopy(native_ref),
            }

        pf = await self.preflight_async(session["execution_binding"], check_auth=True)
        if not pf["ok"]:
            return {
                "status": pf["status"],
                "waiting_reason": pf["waiting_reason"],
                "error": pf["error"],
                "auth_required": bool(pf.get("auth_required")),
                "login_prompt": pf.get("login_prompt"),
                "quota": pf.get("quota", "UNKNOWN"),
            }

        prompt_text = self._extract_input_text(input)
        cmd = [*pf["oar_argv"], "run", session["runtime"], prompt_text, "--json", "--resume", str(session["external_session_id"])]
        run_cwd = session.get("run_cwd") or self.cwd
        if run_cwd:
            cmd.extend(["--cwd", run_cwd])

        # Durably persist INFLIGHT delivery BEFORE invoking external runner so timeout/crash
        # cannot blindly execute a 2nd side effect without readback reconciliation.
        inflight_rec = {
            "status": "INFLIGHT",
            "canonical": payload_canon,
            "input": copy.deepcopy(input),
            "basis": copy.deepcopy(basis),
        }
        deliveries[delivery_id] = inflight_rec
        self._save_delivery_record(session, delivery_id, inflight_rec)

        try:
            res = await _run_async(self.runner, cmd, cwd=run_cwd, env=self.environ, timeout=self.timeout)
        except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
            inflight_rec["status"] = "UNKNOWN"
            self._save_delivery_record(session, delivery_id, inflight_rec)
            return {
                "status": "UNKNOWN",
                "error": type(exc).__name__,
                "reconciling": True,
                "delivery_id": delivery_id,
                "native_ref": copy.deepcopy(native_ref),
                "external_session_id": session.get("external_session_id"),
            }

        payload = _parse_json_payload(res.stdout, res.stderr)
        quota = _normalize_quota(payload)
        if quota != "UNKNOWN":
            session["quota"] = quota
        ext_sid = payload.get("session_id") or payload.get("external_session_id") or payload.get("thread_id")
        if isinstance(ext_sid, str) and ext_sid.strip():
            session["external_session_id"] = ext_sid.strip()

        classified = self._classify_payload_status(payload, res.returncode)
        if classified == "WAIT_AUTH":
            self._delete_delivery_record(session, delivery_id)
            session["status"] = "WAIT_AUTH"
            self._sync_db_binding(session)
            return {
                "status": "WAIT_AUTH",
                "waiting_reason": "WAIT_AUTH",
                "error": "auth_required",
                "auth_required": True,
                "native_ref": copy.deepcopy(native_ref),
                "external_session_id": session.get("external_session_id"),
            }

        inflight_rec["status"] = "QUEUED"
        deliveries[delivery_id] = inflight_rec
        self._save_delivery_record(session, delivery_id, inflight_rec)
        session["latest_basis"] = copy.deepcopy(basis)
        message_id = input.get("message_id") if isinstance(input, dict) else delivery_id
        self._emit_event(
            session,
            "input_queued",
            {"delivery_id": delivery_id, "message_id": message_id, "input": input, "basis": basis},
            fact_id=f"input_queued:{delivery_id}",
        )
        self._emit_event(
            session,
            "input_history_stored",
            {"delivery_id": delivery_id, "message_id": message_id},
            fact_id=f"input_history:{delivery_id}",
        )
        trace_id = f"{session['native_ref']['execution_id']}:trace:{delivery_id}"
        self._emit_event(
            session,
            "request_included",
            {"request_trace_id": trace_id, "delivery_ids": [delivery_id], "basis": basis},
            fact_id=f"request_included:{delivery_id}",
        )
        self._emit_event(
            session,
            "step_observed",
            {"request_trace_id": trace_id},
            fact_id=f"step_observed:{delivery_id}",
        )

        if classified in ("COMPLETED", "WAIT_USER", "FAILED", "CANCELLED"):
            self._save_pending_output(session, payload)
        session["status"] = "RUNNING"
        session["prompt"] = None
        self._sync_db_binding(session)
        return {
            "status": "QUEUED",
            "delivery_id": delivery_id,
            "native_ref": copy.deepcopy(native_ref),
            "external_session_id": session.get("external_session_id"),
            "events": copy.deepcopy(session["events"][-4:]),
        }

    async def steer(self, attempt_id: str, native_ref: dict[str, Any] | None = None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        session = self._load_session(attempt_id)
        if session is None or (native_ref is not None and session["native_ref"] != native_ref):
            return {"status": "UNKNOWN", "error": "NATIVE_BINDING_MISMATCH"}
        if not self._live_input_enabled(session):
            return {
                "status": "CAPABILITY_UNAVAILABLE",
                "error": "CAPABILITY_UNAVAILABLE:live_input",
                "live_input": False,
                "native_ref": copy.deepcopy(session["native_ref"]),
            }
        data = dict(payload or {})
        if data.get("delivery_id") and "input" in data and "basis" in data:
            return await self.deliver(data["delivery_id"], session["native_ref"], data["input"], data["basis"])
        return await self.nudge(attempt_id, session["native_ref"], data)

    async def nudge(self, attempt_id: str, native_ref: dict[str, Any] | None = None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        session = self._load_session(attempt_id)
        if session is None or (native_ref is not None and session["native_ref"] != native_ref):
            return {"status": "UNKNOWN", "error": "NATIVE_BINDING_MISMATCH"}
        if session["status"] in _TERMINAL_STATUSES or session.get("stop_id"):
            return {"status": "TARGET_ENDED", "native_ref": copy.deepcopy(session["native_ref"])}
        if not self._live_input_enabled(session):
            return {
                "status": "CAPABILITY_UNAVAILABLE",
                "error": "CAPABILITY_UNAVAILABLE:live_input",
                "live_input": False,
                "native_ref": copy.deepcopy(session["native_ref"]),
            }
        if not session.get("external_session_id"):
            return {
                "status": "WAIT_CAPABILITY",
                "error": "resume_session_id_missing",
                "native_ref": copy.deepcopy(session["native_ref"]),
            }
        if session["status"] in ("WAIT_USER", "WAIT_AUTH"):
            return {
                "status": session["status"],
                "waiting_reason": session["status"],
                "native_ref": copy.deepcopy(session["native_ref"]),
            }
        nudge_payload = dict(payload or {})
        if not self._authorized(session["execution_binding"], "nudge", {"attempt_id": attempt_id, "payload": nudge_payload}):
            return {"status": "WAIT_AUTH", "waiting_reason": "WAIT_AUTH", "error": "unauthorized_nudge", "blocked": True}

        pf = await self.preflight_async(session["execution_binding"], check_auth=True)
        if not pf["ok"]:
            return {
                "status": pf["status"],
                "waiting_reason": pf["waiting_reason"],
                "error": pf["error"],
                "auth_required": bool(pf.get("auth_required")),
                "login_prompt": pf.get("login_prompt"),
                "quota": pf.get("quota", "UNKNOWN"),
            }

        nudge_text = str(nudge_payload.get("prompt") or nudge_payload.get("reason") or "Continue and complete the assigned task.")
        cmd = [*pf["oar_argv"], "run", session["runtime"], nudge_text, "--json", "--resume", str(session["external_session_id"])]
        run_cwd = session.get("run_cwd") or self.cwd
        if run_cwd:
            cmd.extend(["--cwd", run_cwd])
        try:
            res = await _run_async(self.runner, cmd, cwd=run_cwd, env=self.environ, timeout=self.timeout)
        except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
            return {"status": "UNKNOWN", "error": type(exc).__name__, "native_ref": copy.deepcopy(session["native_ref"])}

        out = _parse_json_payload(res.stdout, res.stderr)
        classified = self._classify_payload_status(out, res.returncode)
        if classified == "WAIT_AUTH":
            session["status"] = "WAIT_AUTH"
            self._sync_db_binding(session)
            return {"status": "WAIT_AUTH", "waiting_reason": "WAIT_AUTH", "auth_required": True, "native_ref": copy.deepcopy(session["native_ref"])}
        if classified in ("COMPLETED", "WAIT_USER", "FAILED", "CANCELLED"):
            self._save_pending_output(session, out)
        session["status"] = "RUNNING"
        self._sync_db_binding(session)
        return {
            "status": "NUDGED",
            "attempt_id": attempt_id,
            "native_ref": copy.deepcopy(session["native_ref"]),
            "external_session_id": session.get("external_session_id"),
        }

    async def request_stop(self, attempt_id: str, native_ref: dict[str, Any], stop_id: str) -> dict[str, Any]:
        session = self._load_session(attempt_id)
        if session is None or session["native_ref"] != native_ref:
            return {"status": "UNKNOWN", "error": "NATIVE_BINDING_MISMATCH"}
        if session["status"] in _TERMINAL_STATUSES:
            self.workdir_leases.release(attempt_id)
            return {
                "status": "ALREADY_TERMINAL",
                "native_ref": copy.deepcopy(native_ref),
                "external_session_id": session.get("external_session_id"),
            }
        session["stop_id"] = session.get("stop_id") or stop_id
        self._clear_pending_output(attempt_id, session)

        stop_confirmed = False
        stop_error = None
        if session.get("external_session_id"):
            pf = await self.preflight_async(session["execution_binding"], check_auth=False)
            if not pf["ok"]:
                stop_confirmed = False
                stop_error = pf.get("error") or "oar_stop_unavailable"
            else:
                cmd = [*pf["oar_argv"], "stop", session["runtime"], "--session", str(session["external_session_id"]), "--json"]
                run_cwd = session.get("run_cwd") or self.cwd
                try:
                    stop_res = await _run_async(self.runner, cmd, cwd=run_cwd, env=self.environ, timeout=min(self.timeout, 15.0))
                    stop_payload = _parse_json_payload(stop_res.stdout, stop_res.stderr)
                    classified = self._classify_payload_status(stop_payload, stop_res.returncode)
                    raw_status = str(stop_payload.get("status") or stop_payload.get("state") or "").strip().lower()
                    non_terminal_raw = raw_status in (
                        "stopping", "cancelling", "canceling", "running", "pending",
                        "active", "in_progress", "bound", "started", "unknown",
                    )
                    not_quiet = (
                        stop_payload.get("quiet") is False
                        or stop_payload.get("process_quiet") is False
                        or stop_payload.get("background_active") is True
                    )
                    if classified in ("CANCELLED", "COMPLETED") and not non_terminal_raw and not not_quiet:
                        stop_confirmed = True
                    else:
                        stop_confirmed = False
                        stop_error = str(
                            stop_payload.get("error")
                            or (f"oar_stop_non_terminal:{raw_status}" if raw_status else f"oar_stop_exit_{stop_res.returncode}")
                        )
                except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
                    stop_confirmed = False
                    stop_error = type(exc).__name__
        else:
            # Fail closed: without an external_session_id we cannot verify remote process termination.
            stop_confirmed = False
            stop_error = "external_session_id_missing"

        if not stop_confirmed:
            # Never claim CANCELLED or emit execution_quiet without stop confirmation.
            session["status"] = "UNKNOWN"
            session["error"] = stop_error or "stop_unconfirmed"
            self._sync_db_binding(session)
            return {
                "status": "UNKNOWN",
                "stop_requested": True,
                "stop_confirmed": False,
                "error": session["error"],
                "stop_id": session["stop_id"],
                "native_ref": copy.deepcopy(native_ref),
                "external_session_id": session.get("external_session_id"),
                "events": copy.deepcopy(session["events"]),
            }

        session["status"] = "CANCELLED"
        self._emit_event(
            session,
            "execution_error",
            {"stop_gate": "cancelled", "stop_id": session["stop_id"], "external_session_id": session.get("external_session_id")},
            fact_id="cancelled",
        )
        self._emit_event(session, "execution_quiet", {"reason": "oar_stop_requested", "stop_id": session["stop_id"]})
        self.workdir_leases.release(attempt_id)
        self._sync_db_binding(session)
        return {
            "status": "CANCELLED",
            "stop_requested": True,
            "stop_confirmed": True,
            "stop_id": session["stop_id"],
            "native_ref": copy.deepcopy(native_ref),
            "external_session_id": session.get("external_session_id"),
            "events": copy.deepcopy(session["events"]),
        }

    async def recovery_snapshot(self, attempt_id: str) -> dict[str, Any]:
        session = self._load_session(attempt_id)
        if session is None:
            return {
                "status": "NOT_STARTED",
                "native_ref": None,
                "external_session_id": None,
                "events": [],
                "quota": "UNKNOWN",
                "unknown": [],
            }
        return {
            "status": session["status"],
            "native_ref": copy.deepcopy(session["native_ref"]),
            "external_session_id": session.get("external_session_id"),
            "runtime": session.get("runtime"),
            "basis": copy.deepcopy(session.get("basis")),
            "result_ref": session.get("result_ref"),
            "result_capsule": copy.deepcopy(session.get("result_capsule")),
            "quota": copy.deepcopy(session.get("quota", "UNKNOWN")),
            "stop_id": session.get("stop_id"),
            "deliveries": sorted(session.get("deliveries", {}).keys()),
            "capabilities": self.capabilities(session.get("execution_binding")),
            "events": copy.deepcopy(session["events"]),
            "unknown": [] if session["status"] in _TERMINAL_STATUSES else ["external_effects"],
        }


OarAdapter = OarExecutorAdapter
