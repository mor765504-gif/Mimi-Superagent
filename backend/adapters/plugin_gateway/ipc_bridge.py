"""Python IPC & Installer Bridges (V17P-W06).

Bridges Python UnifiedPluginGateway to:
1. W03 `runtime/plugin-host/installer/cli.mjs` (`plan-install/update/remove`, `apply-plan`,
   `rollback`, `reconcile-cold-restart`), passing W07 `os_isolation` Seatbelt wrapper config
   whenever approved build scripts run (failing closed if OS isolation is unavailable).
2. W04 `runtime/plugin-host/cordis-host/worker.mjs` over authenticated 0600 UDS + NDJSON
   `v17p-ipc/1` launched STRICTLY through W07 `os_isolation` (`sandbox-exec` on macOS arm64;
   failing closed with `E_OS_ISOLATION_UNAVAILABLE` if unsupported unless a verified sandbox
   runner is explicitly injected).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
from typing import Any

from adapters.plugin_gateway.contracts import (
    ALLOWED_IPC_METHODS,
    IPC_PROTOCOL_VERSION,
    InstallPlan,
    MAX_DEADLINE_MS,
    MAX_PAYLOAD_BYTES,
    MIN_DEADLINE_MS,
    PluginContractError,
    PluginStoreLayout,
    compute_handshake_mac,
    decode_ipc_frame,
    encode_ipc_frame,
    make_error_envelope,
    sanitize_error_message,
    validate_ipc_method,
    validate_runtime_transition,
    verify_handshake_mac,
)
from adapters.plugin_gateway.security.os_isolation import (
    DEFAULT_SANDBOX_EXEC_PATH,
    IsolationPolicy,
    build_scrubbed_env,
    compile_seatbelt_profile,
    platform_supported,
)

_SAFE_INSTALLER_ENV_KEYS = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "SystemRoot",
)
_INLINE_ARGV_JSON_LIMIT = 32 * 1024


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_installer_cli_path() -> Path:
    return _repo_root() / "runtime" / "plugin-host" / "installer" / "cli.mjs"


def _default_cordis_worker_path() -> Path:
    return _repo_root() / "runtime" / "plugin-host" / "cordis-host" / "worker.mjs"


def _default_plugin_host_root() -> Path:
    return _repo_root() / "runtime" / "plugin-host"


def _scrubbed_installer_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in _SAFE_INSTALLER_ENV_KEYS if k in os.environ}
    env["NO_COLOR"] = "1"
    env["NODE_NO_WARNINGS"] = "1"
    return env


class IpcTransportCounters:
    """Thread-safe transport request/response/byte counters for Cordis IPC bridge."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests_sent = 0
        self._responses_received = 0
        self._bytes_tx = 0
        self._bytes_rx = 0
        self._cancel_count = 0
        self._error_count = 0

    def record_tx(self, nbytes: int) -> None:
        with self._lock:
            self._requests_sent += 1
            self._bytes_tx += max(0, int(nbytes))

    def record_rx(self, nbytes: int) -> None:
        with self._lock:
            self._responses_received += 1
            self._bytes_rx += max(0, int(nbytes))

    def record_cancel(self) -> None:
        with self._lock:
            self._cancel_count += 1

    def record_error(self) -> None:
        with self._lock:
            self._error_count += 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "requests_sent": self._requests_sent,
                "responses_received": self._responses_received,
                "bytes_tx": self._bytes_tx,
                "bytes_rx": self._bytes_rx,
                "cancel_count": self._cancel_count,
                "error_count": self._error_count,
            }


def _raise_installer_error(resp: Mapping[str, Any]) -> None:
    err = resp.get("error")
    if isinstance(err, Mapping) and isinstance(err.get("code"), str):
        raise PluginContractError(
            err["code"],
            str(err.get("message") or err["code"]),
            path=err.get("path"),
            details=err.get("details") if isinstance(err.get("details"), Mapping) else None,
        )
    raise PluginContractError(
        "E_DEP_BUILD_FAILED",
        sanitize_error_message(str(resp.get("message") or "Installer CLI operation failed")),
    )


class InstallerCliBridge:
    """Python subprocess bridge to W03 `runtime/plugin-host/installer/cli.mjs`."""

    def __init__(
        self,
        state_root: Path | str,
        *,
        node_bin: str | None = None,
        cli_path: Path | str | None = None,
        sandbox_exec_path: str = DEFAULT_SANDBOX_EXEC_PATH,
        platform_override: str | None = None,
        machine_override: str | None = None,
        sandbox_wrapper: Mapping[str, Any] | None = None,
        timeout_s: float = 60.0,
    ) -> None:
        resolved_node = node_bin or shutil.which("node")
        if not resolved_node:
            raise PluginContractError("E_UNSUPPORTED", "Node.js runtime binary not found on PATH")
        resolved_cli = Path(cli_path).resolve() if cli_path is not None else _default_installer_cli_path()
        if not resolved_cli.is_file():
            raise PluginContractError("E_UNSUPPORTED", f"Installer CLI entrypoint not found: {resolved_cli}")

        self.layout = PluginStoreLayout(Path(state_root).resolve())
        self.node_bin = resolved_node
        self.cli_path = resolved_cli
        self.sandbox_exec_path = sandbox_exec_path
        self.platform_override = platform_override
        self.machine_override = machine_override
        self.sandbox_wrapper = dict(sandbox_wrapper) if isinstance(sandbox_wrapper, Mapping) else None
        self.timeout_s = float(timeout_s)

    def _build_os_isolation_wrapper(
        self,
        *,
        plugin_id: str,
        build_script_approved: bool,
        extra_read_dirs: Sequence[Path] = (),
    ) -> dict[str, Any]:
        if not build_script_approved:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Build script execution for {plugin_id!r} requires separate build_script_approved=True",
            )
        if self.sandbox_wrapper is not None:
            return dict(self.sandbox_wrapper)

        status = platform_supported(
            sandbox_exec_path=self.sandbox_exec_path,
            platform_override=self.platform_override,
            machine_override=self.machine_override,
        )
        if not status.supported or not status.sandbox_exec_path:
            raise PluginContractError(
                "E_OS_ISOLATION_UNAVAILABLE",
                f"OS-level isolation is unavailable on {status.platform_key} ({status.status}); refusing unsandboxed build script execution",
                details=status.to_dict(),
            )

        self.layout.staging_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        scoped_tmp = self.layout.staging_entry(f"build-tmp-{secrets.token_hex(6)}")
        scoped_tmp.mkdir(parents=True, exist_ok=True, mode=0o700)

        runtime_reads: list[Path] = [Path("/bin"), Path("/usr/bin")]
        node_real = Path(os.path.realpath(self.node_bin))
        if node_real.parent.name == "bin":
            runtime_reads.append(node_real.parent.parent)
        else:
            runtime_reads.append(node_real.parent)

        policy = IsolationPolicy(
            plugin_id=plugin_id,
            scoped_tmpdir=scoped_tmp,
            read_only_dirs=tuple(extra_read_dirs),
            read_write_dirs=(self.layout.staging_dir,),
            allow_network_egress=False,
            is_build_script=True,
            build_script_approved=True,
            runtime_read_paths=tuple(runtime_reads),
        )
        profile = compile_seatbelt_profile(policy, ["/bin/sh"])
        return {
            "command": status.sandbox_exec_path,
            "args": ["-p", profile],
        }

    def _invoke(self, request_payload: Mapping[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]:
        req = dict(request_payload)
        req.setdefault("stateRoot", str(self.layout.state_root))
        serialized = json.dumps(req, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        proc_timeout = float(timeout_s if timeout_s is not None else self.timeout_s)

        tmp_req_path: str | None = None
        try:
            if len(serialized.encode("utf-8")) <= _INLINE_ARGV_JSON_LIMIT:
                cmd = [self.node_bin, str(self.cli_path), "--request-json", serialized]
            else:
                fd, tmp_req_path = tempfile.mkstemp(prefix="assisthub-inst-req-", suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    os.fchmod(handle.fileno(), 0o600)
                    handle.write(serialized)
                cmd = [self.node_bin, str(self.cli_path), "--request-file", tmp_req_path]

            completed = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=proc_timeout,
                env=_scrubbed_installer_env(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PluginContractError(
                "E_DEADLINE",
                f"Installer CLI timed out after {proc_timeout:.2f}s",
            ) from exc
        except OSError as exc:
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Failed to execute installer CLI: {exc}",
            ) from exc
        finally:
            if tmp_req_path is not None and os.path.exists(tmp_req_path):
                try:
                    os.unlink(tmp_req_path)
                except OSError:
                    pass

        stdout = (completed.stdout or "").strip()
        if not stdout:
            stderr = sanitize_error_message((completed.stderr or "").strip(), max_len=240)
            raise PluginContractError(
                "E_DEP_BUILD_FAILED",
                f"Installer CLI exited ({completed.returncode}) with empty stdout: {stderr}",
            )
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Installer CLI emitted invalid JSON: {exc}",
            ) from exc
        if not isinstance(parsed, dict):
            raise PluginContractError("E_BAD_MANIFEST", "Installer CLI response must be a JSON object")
        return parsed

    def host_info(self, *, host: Mapping[str, Any] | None = None) -> dict[str, Any]:
        resp = self._invoke({"action": "host-info", **({"host": dict(host)} if host else {})})
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return dict(resp["host"])

    def plan_install(self, request: Mapping[str, Any], *, options: Mapping[str, Any] | None = None) -> dict[str, Any]:
        resp = self._invoke({
            "action": "plan-install",
            "request": dict(request),
            "options": {"stateRoot": str(self.layout.state_root), **dict(options or {})},
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return resp

    def plan_update(self, request: Mapping[str, Any], *, options: Mapping[str, Any] | None = None) -> dict[str, Any]:
        resp = self._invoke({
            "action": "plan-update",
            "request": dict(request),
            "options": {"stateRoot": str(self.layout.state_root), **dict(options or {})},
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return resp

    def plan_remove(self, request: Mapping[str, Any], *, options: Mapping[str, Any] | None = None) -> dict[str, Any]:
        resp = self._invoke({
            "action": "plan-remove",
            "request": dict(request),
            "options": {"stateRoot": str(self.layout.state_root), **dict(options or {})},
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return resp

    def apply_plan(
        self,
        plan: InstallPlan | Mapping[str, Any],
        *,
        options: Mapping[str, Any] | None = None,
        require_os_isolation_for_build: bool = True,
    ) -> dict[str, Any]:
        plan_obj = plan if isinstance(plan, InstallPlan) else InstallPlan.from_dict(plan)
        opts: dict[str, Any] = {"stateRoot": str(self.layout.state_root), **dict(options or {})}

        if plan_obj.requires_build_script:
            if not plan_obj.build_script_approved:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Separate build_script_approved=True is required to run plugin build scripts",
                    path="$.build_script_approved",
                )
            if require_os_isolation_for_build and "sandboxWrapper" not in opts:
                opts["sandboxWrapper"] = self._build_os_isolation_wrapper(
                    plugin_id=plan_obj.plugin_id,
                    build_script_approved=plan_obj.build_script_approved,
                )
                opts["requireSandboxForBuildScripts"] = True

        resp = self._invoke({
            "action": "apply-plan",
            "plan": plan_obj.to_dict(),
            "options": opts,
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return dict(resp["result"])

    def rollback(
        self,
        plugin_id: str,
        *,
        expected_generation: int | None = None,
        target_version: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "action": "rollback",
            "plugin_id": plugin_id,
            "options": {"stateRoot": str(self.layout.state_root)},
        }
        if expected_generation is not None:
            payload["expected_generation"] = expected_generation
        if target_version is not None:
            payload["target_version"] = target_version
        if idempotency_key is not None:
            payload["idempotency_key"] = idempotency_key
        resp = self._invoke(payload)
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return dict(resp["result"])

    def reconcile_cold_restart(self) -> dict[str, Any]:
        resp = self._invoke({
            "action": "reconcile",
            "options": {"stateRoot": str(self.layout.state_root)},
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return dict(resp["report"])

    def inventory(self) -> dict[str, Any]:
        resp = self._invoke({
            "action": "inventory",
            "options": {"stateRoot": str(self.layout.state_root)},
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return dict(resp["state"])

    def status(self, plugin_id: str) -> dict[str, Any]:
        resp = self._invoke({
            "action": "status",
            "plugin_id": plugin_id,
            "options": {"stateRoot": str(self.layout.state_root)},
        })
        if not resp.get("ok"):
            _raise_installer_error(resp)
        return dict(resp["status"])


# ======================================================================
# Authenticated 0600 UDS / NDJSON v17p-ipc/1 Client & Server Helpers
# ======================================================================


class UnixSocketIpcClient:
    """Thread-safe NDJSON `v17p-ipc/1` client over a 0600 Unix domain socket."""

    def __init__(
        self,
        socket_path: Path | str,
        *,
        session_token: str,
        peer_id: str = "mimi-plugin-gateway",
        counters: IpcTransportCounters | None = None,
    ) -> None:
        self.socket_path = str(socket_path)
        self._session_token = session_token
        self._peer_id = peer_id
        self.counters = counters or IpcTransportCounters()
        self._sock: socket.socket | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[str, Future] = {}
        self._reader_thread: threading.Thread | None = None
        self._closed = False
        self._req_counter = 0

    @property
    def is_connected(self) -> bool:
        return self._sock is not None and not self._closed

    def connect(self, *, timeout_s: float = 5.0) -> dict[str, Any]:
        # Verify 0600 socket permissions before connecting
        st = os.stat(self.socket_path)
        if not stat.S_ISSOCK(st.st_mode):
            raise PluginContractError("E_TRANSPORT_FAILURE", "IPC endpoint is not a Unix domain socket")
        if (st.st_mode & 0o777) != 0o600:
            raise PluginContractError("E_GRANT_DENIED", "IPC Unix socket permissions must be strictly 0600")

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        try:
            sock.connect(self.socket_path)
        except OSError as exc:
            sock.close()
            raise PluginContractError("E_TRANSPORT_FAILURE", f"Failed to connect to IPC socket: {exc}") from exc
        sock.settimeout(None)
        self._sock = sock
        self._closed = False
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True, name="v17p-uds-client-reader")
        self._reader_thread.start()
        return self.handshake(deadline_ms=int(timeout_s * 1000))

    def _next_id(self, prefix: str = "ipc") -> str:
        with self._pending_lock:
            self._req_counter += 1
            return f"{prefix}-{self._req_counter}-{secrets.token_hex(4)}"

    def handshake(self, *, deadline_ms: int = 5000) -> dict[str, Any]:
        nonce = secrets.token_hex(16)
        ts_ms = int(time.time() * 1000)
        mac = compute_handshake_mac(
            self._session_token,
            protocol_version=IPC_PROTOCOL_VERSION,
            peer_id=self._peer_id,
            nonce=nonce,
            timestamp_ms=ts_ms,
        )
        return self.request(
            "ipc/handshake",
            {
                "peer_id": self._peer_id,
                "nonce": nonce,
                "timestamp_ms": ts_ms,
                "mac": mac,
            },
            deadline_ms=deadline_ms,
        )

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        deadline_ms: int = 15_000,
        request_id: str | None = None,
    ) -> Any:
        if self._closed or self._sock is None:
            raise PluginContractError("E_TRANSPORT_FAILURE", "IPC Unix socket client is not connected")
        validate_ipc_method(method, "$.method")
        clamped = max(MIN_DEADLINE_MS, min(int(deadline_ms), MAX_DEADLINE_MS))
        req_id = request_id or self._next_id()
        frame = encode_ipc_frame({
            "jsonrpc": "2.0",
            "protocol_version": IPC_PROTOCOL_VERSION,
            "id": req_id,
            "method": method,
            "deadline_ms": clamped,
            "params": dict(params or {}),
        })

        fut: Future = Future()
        with self._pending_lock:
            if self._closed:
                raise PluginContractError("E_TRANSPORT_FAILURE", "IPC Unix socket client is closed")
            self._pending[req_id] = fut

        try:
            with self._write_lock:
                self._sock.sendall(frame)
            if method != "ipc/handshake":
                self.counters.record_tx(len(frame))
        except OSError as exc:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            self.counters.record_error()
            raise PluginContractError("E_TRANSPORT_FAILURE", f"IPC socket write failed: {exc}") from exc

        try:
            return fut.result(timeout=(clamped / 1000.0) + 1.0)
        except TimeoutError as exc:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise PluginContractError("E_DEADLINE", f"IPC request {method} timed out after {clamped}ms") from exc

    def _read_loop(self) -> None:
        buf = bytearray()
        sock = self._sock
        while sock is not None and not self._closed:
            try:
                chunk = sock.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            while True:
                nl = buf.find(b"\n")
                if nl == -1:
                    if len(buf) > MAX_PAYLOAD_BYTES:
                        self._fail_all(PluginContractError("E_TRANSPORT_FAILURE", "Oversized IPC response frame"))
                        return
                    break
                line = bytes(buf[:nl])
                del buf[: nl + 1]
                if not line:
                    continue
                if len(line) + 1 > MAX_PAYLOAD_BYTES:
                    self._fail_all(PluginContractError("E_TRANSPORT_FAILURE", "Oversized IPC response frame"))
                    return
                self._dispatch_line(line)
        self._fail_all(PluginContractError("E_TRANSPORT_FAILURE", "IPC Unix socket disconnected"))

    def _dispatch_line(self, line: bytes) -> None:
        try:
            msg = decode_ipc_frame(line)
        except PluginContractError:
            return
        self.counters.record_rx(len(line) + 1)
        with self._pending_lock:
            fut = self._pending.pop(msg.id, None)
        if fut is None or fut.done():
            return
        if msg.error is not None:
            data = msg.error.get("data") or {}
            code = data.get("error_code", "E_TRANSPORT_FAILURE")
            fut.set_exception(
                PluginContractError(
                    code,
                    str(msg.error.get("message") or code),
                    path=data.get("path"),
                    details=data.get("details") if isinstance(data.get("details"), Mapping) else None,
                )
            )
        else:
            fut.set_result(msg.result)

    def _fail_all(self, err: Exception) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for fut in pending:
            if not fut.done():
                fut.set_exception(err)

    def close(self) -> None:
        self._closed = True
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self._fail_all(PluginContractError("E_CANCELLED", "IPC Unix socket client closed"))


class _UnixSocketIpcBridgeServer:
    """Authenticated 0600 UDS `v17p-ipc/1` proxy server forwarding to isolated Cordis worker."""

    def __init__(
        self,
        socket_path: Path,
        *,
        session_token: str,
        forward_fn: Callable[[str, Mapping[str, Any], int, str], Any],
    ) -> None:
        self.socket_path = Path(socket_path)
        self._session_token = session_token
        self._forward_fn = forward_fn
        self._server_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._client_socks: set[socket.socket] = set()
        self._lock = threading.Lock()
        self._closed = False

    def start(self) -> Path:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        srv.listen(8)
        self._server_sock = srv
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True, name="v17p-uds-server")
        self._accept_thread.start()
        return self.socket_path

    def _accept_loop(self) -> None:
        while not self._closed and self._server_sock is not None:
            try:
                conn, _ = self._server_sock.accept()
            except OSError:
                break
            with self._lock:
                self._client_socks.add(conn)
            t = threading.Thread(target=self._serve_conn, args=(conn,), daemon=True)
            t.start()

    def _send_frame(self, conn: socket.socket, write_lock: threading.Lock, payload: Mapping[str, Any]) -> None:
        frame = encode_ipc_frame(payload)
        with write_lock:
            conn.sendall(frame)

    def _send_error(self, conn: socket.socket, write_lock: threading.Lock, req_id: str, exc: Exception) -> None:
        err = exc if isinstance(exc, PluginContractError) else PluginContractError("E_TRANSPORT_FAILURE", str(exc))
        try:
            self._send_frame(
                conn,
                write_lock,
                {
                    "jsonrpc": "2.0",
                    "protocol_version": IPC_PROTOCOL_VERSION,
                    "id": req_id if req_id else "invalid-request",
                    "error": err.to_rpc_error(),
                },
            )
        except OSError:
            pass

    def _serve_conn(self, conn: socket.socket) -> None:
        write_lock = threading.Lock()
        authenticated = False
        seen_nonces: set[str] = set()
        buf = bytearray()
        try:
            while not self._closed:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    nl = buf.find(b"\n")
                    if nl == -1:
                        if len(buf) > MAX_PAYLOAD_BYTES:
                            self._send_error(
                                conn,
                                write_lock,
                                "oversized-frame",
                                PluginContractError("E_TRANSPORT_FAILURE", f"IPC frame exceeds {MAX_PAYLOAD_BYTES} bytes"),
                            )
                            return
                        break
                    line = bytes(buf[:nl])
                    del buf[: nl + 1]
                    if not line:
                        continue
                    try:
                        req = decode_ipc_frame(line)
                    except PluginContractError as exc:
                        self._send_error(conn, write_lock, "invalid-request", exc)
                        continue
                    if not hasattr(req, "method"):
                        self._send_error(
                            conn,
                            write_lock,
                            req.id,
                            PluginContractError("E_BAD_MANIFEST", "Server accepts only IPC requests"),
                        )
                        continue

                    if req.method == "ipc/handshake":
                        try:
                            verify_handshake_mac(
                                self._session_token,
                                req.params["mac"],
                                protocol_version=req.protocol_version,
                                peer_id=req.params["peer_id"],
                                nonce=req.params["nonce"],
                                timestamp_ms=req.params["timestamp_ms"],
                            )
                            if req.params["nonce"] in seen_nonces:
                                raise PluginContractError("E_AUTH_REQUIRED", "Handshake nonce replay rejected")
                            seen_nonces.add(req.params["nonce"])
                            authenticated = True
                            self._send_frame(
                                conn,
                                write_lock,
                                {
                                    "jsonrpc": "2.0",
                                    "protocol_version": IPC_PROTOCOL_VERSION,
                                    "id": req.id,
                                    "result": {
                                        "authenticated": True,
                                        "protocol_version": IPC_PROTOCOL_VERSION,
                                        "peer_id": req.params["peer_id"],
                                        "server_time_ms": int(time.time() * 1000),
                                    },
                                },
                            )
                        except Exception as exc:
                            self._send_error(conn, write_lock, req.id, exc)
                        continue

                    if not authenticated:
                        self._send_error(
                            conn,
                            write_lock,
                            req.id,
                            PluginContractError("E_AUTH_REQUIRED", "Authenticated ipc/handshake required"),
                        )
                        continue

                    if req.method not in ALLOWED_IPC_METHODS:
                        self._send_error(
                            conn,
                            write_lock,
                            req.id,
                            PluginContractError("E_UNSUPPORTED", f"Disallowed IPC method {req.method!r}"),
                        )
                        continue

                    def _run_request(r=req):
                        try:
                            res = self._forward_fn(r.method, dict(r.params), r.deadline_ms, r.id)
                            self._send_frame(
                                conn,
                                write_lock,
                                {
                                    "jsonrpc": "2.0",
                                    "protocol_version": IPC_PROTOCOL_VERSION,
                                    "id": r.id,
                                    "result": res if res is not None else {},
                                },
                            )
                        except Exception as exc:
                            self._send_error(conn, write_lock, r.id, exc)

                    threading.Thread(target=_run_request, daemon=True).start()
        except OSError:
            pass
        finally:
            with self._lock:
                self._client_socks.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        self._closed = True
        srv = self._server_sock
        self._server_sock = None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        with self._lock:
            socks = list(self._client_socks)
            self._client_socks.clear()
        for sock in socks:
            try:
                sock.close()
            except OSError:
                pass
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            pass


# ======================================================================
# W04 Isolated Cordis Worker Supervisor (strictly via W07 os_isolation)
# ======================================================================


class CordisWorkerBridge:
    """Python supervisor for W04 `runtime/plugin-host/cordis-host/worker.mjs`.

    - Launches `worker.mjs` STRICTLY under W07 `os_isolation` (`sandbox-exec` on macOS arm64;
      fails closed with `E_OS_ISOLATION_UNAVAILABLE` on unsupported hosts unless a verified
      `sandbox_runner` is injected).
    - Delivers bootstrap config + `session_token` strictly via fd 3 pipe (never env/argv).
    - Exposes an authenticated `0600` Unix Domain Socket (`v17p-ipc/1` NDJSON + HMAC-SHA256)
      and routes gateway requests through it.
    """

    def __init__(
        self,
        *,
        plugin_id: str = "cordis.host",
        plugin_roots: Sequence[Path | str] = (),
        allowed_read_paths: Sequence[Path | str] = (),
        allowed_write_paths: Sequence[Path | str] = (),
        grants: Mapping[str, Any] | None = None,
        node_bin: str | None = None,
        worker_path: Path | str | None = None,
        sandbox_exec_path: str = DEFAULT_SANDBOX_EXEC_PATH,
        platform_override: str | None = None,
        machine_override: str | None = None,
        sandbox_runner: Callable[..., subprocess.Popen] | None = None,
        scoped_tmpdir: Path | str | None = None,
        uds_socket_path: Path | str | None = None,
        use_uds: bool = True,
        on_crash: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._plugin_id = plugin_id
        self._node_bin = node_bin or shutil.which("node")
        self._worker_path = Path(worker_path).resolve() if worker_path is not None else _default_cordis_worker_path()
        self._plugin_host_root = _default_plugin_host_root()
        self._plugin_roots = [str(Path(p).resolve()) for p in plugin_roots]
        self._allowed_read_paths = [str(Path(p).resolve()) for p in allowed_read_paths]
        self._allowed_write_paths = [str(Path(p).resolve()) for p in allowed_write_paths]
        self._grants = {
            "subprocess": bool((grants or {}).get("subprocess", False)),
            "allowedCwds": [str(Path(p).resolve()) for p in ((grants or {}).get("allowedCwds") or ())],
            "network": bool((grants or {}).get("network", False)),
            "maxOutputBytes": int((grants or {}).get("maxOutputBytes", 512 * 1024)),
            "maxTimeoutMs": int((grants or {}).get("maxTimeoutMs", 300_000)),
        }
        self._sandbox_exec_path = sandbox_exec_path
        self._platform_override = platform_override
        self._machine_override = machine_override
        self._sandbox_runner = sandbox_runner
        self._use_uds = bool(use_uds)
        self._on_crash = on_crash

        self._owned_tmp_dir: Path | None = None
        if scoped_tmpdir is not None:
            self._scoped_tmpdir = Path(scoped_tmpdir).resolve()
        else:
            self._owned_tmp_dir = Path(tempfile.mkdtemp(prefix="v17p-crd-"))
            os.chmod(self._owned_tmp_dir, 0o700)
            self._scoped_tmpdir = self._owned_tmp_dir

        self._owned_uds_dir: Path | None = None
        if uds_socket_path is not None:
            self._uds_socket_path = Path(uds_socket_path)
        else:
            # Keep UDS path short (<= 104 bytes on macOS)
            self._owned_uds_dir = Path(tempfile.mkdtemp(prefix="v17p-uds-"))
            os.chmod(self._owned_uds_dir, 0o700)
            self._uds_socket_path = self._owned_uds_dir / "ipc.sock"

        self._session_token = secrets.token_hex(32)
        self._peer_id = "mimi-python-gateway"
        self.counters = IpcTransportCounters()

        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._stdio_write_lock = threading.Lock()
        self._stdio_pending_lock = threading.Lock()
        self._stdio_pending: dict[str, Future] = {}
        self._stdio_reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._stderr_tail: list[str] = []
        self._uds_server: _UnixSocketIpcBridgeServer | None = None
        self._uds_client: UnixSocketIpcClient | None = None
        self._runtime_state = "stopped"
        self._isolation_info: dict[str, Any] | None = None
        self._seatbelt_profile: str | None = None
        self._last_error: dict[str, Any] | None = None
        self._stopping = False
        self._req_counter = 0

    @property
    def runtime_state(self) -> str:
        return self._runtime_state

    @property
    def pid(self) -> int | None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc.pid
        return None

    @property
    def is_running(self) -> bool:
        return self.pid is not None and self._runtime_state not in ("stopped", "failed")

    @property
    def uds_socket_path(self) -> Path | None:
        return self._uds_socket_path if self._uds_server is not None else None

    @property
    def session_token(self) -> str:
        return self._session_token

    @property
    def isolation_info(self) -> dict[str, Any] | None:
        return dict(self._isolation_info) if self._isolation_info else None

    @property
    def last_error(self) -> dict[str, Any] | None:
        return dict(self._last_error) if self._last_error else None

    def _transition(self, target: str) -> None:
        if self._runtime_state == target:
            return
        try:
            validate_runtime_transition(self._runtime_state, target)
        except PluginContractError:
            self._runtime_state = target
            return
        self._runtime_state = target

    def start(self, *, handshake_timeout_s: float = 10.0) -> dict[str, Any]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return {
                    "pid": self._proc.pid,
                    "runtime_state": self._runtime_state,
                    "isolation": self._isolation_info,
                    "uds_socket_path": str(self._uds_socket_path) if self._uds_server else None,
                }

            if not self._node_bin:
                raise PluginContractError("E_UNSUPPORTED", "Node.js runtime binary not found on PATH")
            if not self._worker_path.is_file():
                raise PluginContractError("E_UNSUPPORTED", f"Cordis worker entrypoint not found: {self._worker_path}")

            # 1. Fail-closed W07 OS isolation check (never launch untrusted worker unisolated!)
            if self._sandbox_runner is not None:
                isolation_mode = "custom_runner"
                isolation_status = {
                    "supported": True,
                    "backend": "custom_runner",
                    "platform_key": self._platform_override or "custom",
                    "verified": True,
                }
                sandbox_exec = None
            else:
                status = platform_supported(
                    sandbox_exec_path=self._sandbox_exec_path,
                    platform_override=self._platform_override,
                    machine_override=self._machine_override,
                )
                if not status.supported or not status.sandbox_exec_path:
                    raise PluginContractError(
                        "E_OS_ISOLATION_UNAVAILABLE",
                        f"OS-level isolation is unavailable on {status.platform_key} ({status.status}); refusing unsandboxed Cordis worker launch",
                        details=status.to_dict(),
                    )
                isolation_mode = "macos_seatbelt"
                isolation_status = {**status.to_dict(), "verified": True}
                sandbox_exec = status.sandbox_exec_path

            self._isolation_info = isolation_status
            self._last_error = None
            self._stderr_tail.clear()
            self._stopping = False
            self._scoped_tmpdir.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._transition("starting")

            # Build W07 IsolationPolicy + compiled Seatbelt profile + strictly scrubbed env
            read_only_dirs: list[Path] = [self._plugin_host_root]
            for p in self._plugin_roots + self._allowed_read_paths + self._grants["allowedCwds"]:
                rp = Path(p)
                if rp.exists() and rp not in read_only_dirs:
                    read_only_dirs.append(rp)

            read_write_dirs: list[Path] = []
            for p in self._allowed_write_paths:
                rp = Path(p)
                rp.mkdir(parents=True, exist_ok=True)
                if rp not in read_write_dirs:
                    read_write_dirs.append(rp)

            runtime_reads: list[Path] = []
            if self._grants["subprocess"]:
                runtime_reads.extend([Path("/bin"), Path("/usr/bin")])

            worker_cmd = [self._node_bin, str(self._worker_path)]
            policy = IsolationPolicy(
                plugin_id=self._plugin_id,
                scoped_tmpdir=self._scoped_tmpdir,
                read_only_dirs=tuple(read_only_dirs),
                read_write_dirs=tuple(read_write_dirs),
                allow_network_egress=bool(self._grants["network"]),
                runtime_read_paths=tuple(runtime_reads),
            )
            scrubbed_env = build_scrubbed_env(policy, worker_cmd)
            scrubbed_env["NODE_NO_WARNINGS"] = "1"
            scrubbed_env["NO_COLOR"] = "1"
            # Add node binary dir to PATH so subprocesses (e.g. jest shims) find `node`
            node_real_dir = os.path.dirname(os.path.realpath(self._node_bin))
            if node_real_dir not in scrubbed_env["PATH"].split(":"):
                scrubbed_env["PATH"] = f"{node_real_dir}:{scrubbed_env['PATH']}"

            # Prepare fd 3 bootstrap pipe (never put sessionToken in env or argv!)
            bootstrap_payload = json.dumps({
                "sessionToken": self._session_token,
                "pluginRoots": self._plugin_roots,
                "grants": {
                    **self._grants,
                    "tmpDir": str(self._scoped_tmpdir),
                },
            }).encode("utf-8")
            r_fd, w_fd = os.pipe()
            try:
                os.write(w_fd, bootstrap_payload)
            finally:
                os.close(w_fd)

            def _bind_fd3() -> None:
                if r_fd != 3:
                    os.dup2(r_fd, 3)
                    os.set_inheritable(r_fd, False)
                os.set_inheritable(3, True)
                # Ensure all other fds >= 4 are closed on exec without disturbing Python's errpipe
                for fd in range(4, 256):
                    try:
                        os.set_inheritable(fd, False)
                    except OSError:
                        pass

            try:
                if isolation_mode == "macos_seatbelt":
                    self._seatbelt_profile = compile_seatbelt_profile(policy, worker_cmd)
                    spawn_cmd = [sandbox_exec, "-p", self._seatbelt_profile, *worker_cmd]
                    proc = subprocess.Popen(
                        spawn_cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env=scrubbed_env,
                        cwd=str(self._scoped_tmpdir),
                        preexec_fn=_bind_fd3,
                        close_fds=False,
                    )
                else:
                    proc = self._sandbox_runner(
                        command=worker_cmd,
                        policy=policy,
                        env=scrubbed_env,
                        cwd=str(self._scoped_tmpdir),
                        preexec_fn=_bind_fd3,
                        close_fds=False,
                    )
            except Exception as exc:
                self._transition("failed")
                raise PluginContractError(
                    "E_OS_ISOLATION_UNAVAILABLE",
                    f"Failed to launch OS-isolated Cordis worker: {exc}",
                ) from exc
            finally:
                try:
                    os.close(r_fd)
                except OSError:
                    pass

            self._proc = proc
            self._stdio_reader = threading.Thread(
                target=self._stdio_read_loop, args=(proc,), daemon=True, name="v17p-cordis-stdout"
            )
            self._stderr_reader = threading.Thread(
                target=self._stderr_read_loop, args=(proc,), daemon=True, name="v17p-cordis-stderr"
            )
            self._stdio_reader.start()
            self._stderr_reader.start()

            # Authenticate stdio v17p-ipc/1 channel with worker.mjs
            try:
                nonce = secrets.token_hex(16)
                ts_ms = int(time.time() * 1000)
                mac = compute_handshake_mac(
                    self._session_token,
                    protocol_version=IPC_PROTOCOL_VERSION,
                    peer_id=self._peer_id,
                    nonce=nonce,
                    timestamp_ms=ts_ms,
                )
                self._stdio_request(
                    "ipc/handshake",
                    {
                        "peer_id": self._peer_id,
                        "nonce": nonce,
                        "timestamp_ms": ts_ms,
                        "mac": mac,
                    },
                    deadline_ms=int(handshake_timeout_s * 1000),
                )
            except Exception:
                self.shutdown()
                raise

            # Start authenticated 0600 UDS server & client if enabled
            if self._use_uds:
                try:
                    self._uds_server = _UnixSocketIpcBridgeServer(
                        self._uds_socket_path,
                        session_token=self._session_token,
                        forward_fn=self._forward_uds_to_worker,
                    )
                    self._uds_server.start()
                    self._uds_client = UnixSocketIpcClient(
                        self._uds_socket_path,
                        session_token=self._session_token,
                        peer_id=self._peer_id,
                        counters=self.counters,
                    )
                    self._uds_client.connect(timeout_s=handshake_timeout_s)
                except Exception:
                    self.shutdown()
                    raise

            return {
                "pid": proc.pid,
                "runtime_state": self._runtime_state,
                "isolation": self._isolation_info,
                "uds_socket_path": str(self._uds_socket_path) if self._uds_server else None,
            }

    def _forward_uds_to_worker(self, method: str, params: Mapping[str, Any], deadline_ms: int, req_id: str) -> Any:
        return self._stdio_request(method, params, deadline_ms=deadline_ms, request_id=req_id)

    def _next_stdio_id(self) -> str:
        with self._stdio_pending_lock:
            self._req_counter += 1
            return f"w-{self._req_counter}-{secrets.token_hex(4)}"

    def _stdio_request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        deadline_ms: int = 15_000,
        request_id: str | None = None,
    ) -> Any:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise PluginContractError("E_TRANSPORT_FAILURE", "Isolated Cordis worker is not running")
        validate_ipc_method(method, "$.method")
        clamped = max(MIN_DEADLINE_MS, min(int(deadline_ms), MAX_DEADLINE_MS))
        req_id = request_id or self._next_stdio_id()
        frame = encode_ipc_frame({
            "jsonrpc": "2.0",
            "protocol_version": IPC_PROTOCOL_VERSION,
            "id": req_id,
            "method": method,
            "deadline_ms": clamped,
            "params": dict(params or {}),
        })

        fut: Future = Future()
        with self._stdio_pending_lock:
            self._stdio_pending[req_id] = fut

        try:
            with self._stdio_write_lock:
                proc.stdin.write(frame)
                proc.stdin.flush()
            if not self._use_uds and method != "ipc/handshake":
                self.counters.record_tx(len(frame))
        except OSError as exc:
            with self._stdio_pending_lock:
                self._stdio_pending.pop(req_id, None)
            self.counters.record_error()
            raise PluginContractError("E_TRANSPORT_FAILURE", f"Worker stdin write failed: {exc}") from exc

        try:
            return fut.result(timeout=(clamped / 1000.0) + 1.0)
        except TimeoutError as exc:
            with self._stdio_pending_lock:
                self._stdio_pending.pop(req_id, None)
            raise PluginContractError("E_DEADLINE", f"Worker request {method} timed out after {clamped}ms") from exc

    def _stdio_read_loop(self, proc: subprocess.Popen) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            while True:
                line = stdout.readline(MAX_PAYLOAD_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_PAYLOAD_BYTES:
                    self._fail_stdio_pending(
                        PluginContractError("E_TRANSPORT_FAILURE", "Worker emitted oversized IPC frame")
                    )
                    continue
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = decode_ipc_frame(stripped)
                except PluginContractError:
                    continue
                if not self._use_uds:
                    self.counters.record_rx(len(line))
                with self._stdio_pending_lock:
                    fut = self._stdio_pending.pop(msg.id, None)
                if fut is None or fut.done():
                    continue
                if msg.error is not None:
                    data = msg.error.get("data") or {}
                    code = data.get("error_code", "E_TRANSPORT_FAILURE")
                    fut.set_exception(
                        PluginContractError(
                            code,
                            str(msg.error.get("message") or code),
                            path=data.get("path"),
                            details=data.get("details") if isinstance(data.get("details"), Mapping) else None,
                        )
                    )
                else:
                    fut.set_result(msg.result)
        finally:
            exit_code = proc.poll()
            if not self._stopping:
                msg = f"Isolated Cordis worker exited unexpectedly (code={exit_code})"
                err = PluginContractError("E_TRANSPORT_FAILURE", msg, details={"exit_code": exit_code})
                self._last_error = err.to_dict()
                self._transition("failed")
                self._fail_stdio_pending(err)
                if self._on_crash is not None:
                    try:
                        self._on_crash({"pid": proc.pid, "exit_code": exit_code, "error": self._last_error})
                    except Exception:
                        pass
            else:
                self._fail_stdio_pending(PluginContractError("E_CANCELLED", "Cordis worker shutting down"))

    def _stderr_read_loop(self, proc: subprocess.Popen) -> None:
        stderr = proc.stderr
        if stderr is None:
            return
        try:
            for raw_line in stderr:
                text = sanitize_error_message(raw_line.decode("utf-8", errors="replace"), max_len=1024)
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 50:
                        self._stderr_tail.pop(0)
        except OSError:
            pass

    def _fail_stdio_pending(self, exc: Exception) -> None:
        with self._stdio_pending_lock:
            pending = list(self._stdio_pending.values())
            self._stdio_pending.clear()
        for fut in pending:
            if not fut.done():
                fut.set_exception(exc)

    def _request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        deadline_ms: int = 15_000,
        request_id: str | None = None,
    ) -> Any:
        if self._use_uds and self._uds_client is not None and self._uds_client.is_connected:
            return self._uds_client.request(method, params, deadline_ms=deadline_ms, request_id=request_id)
        return self._stdio_request(method, params, deadline_ms=deadline_ms, request_id=request_id)

    def ping(self, *, deadline_ms: int = 3000) -> dict[str, Any]:
        return self._request("ipc/ping", {"sent_at_ms": int(time.time() * 1000)}, deadline_ms=deadline_ms)

    def cancel(self, target_request_id: str, *, deadline_ms: int = 3000) -> dict[str, Any]:
        self.counters.record_cancel()
        return self._request("ipc/cancel", {"target_request_id": target_request_id}, deadline_ms=deadline_ms)

    def load_plugin(
        self,
        *,
        plugin_id: str,
        version: str,
        installation_id: str,
        generation: int,
        entry_path: str | Path,
        config: Mapping[str, Any] | None = None,
        reload: bool = False,
        deadline_ms: int = 15_000,
    ) -> dict[str, Any]:
        res = self._request(
            "plugin/load",
            {
                "plugin_id": plugin_id,
                "version": version,
                "installation_id": installation_id,
                "generation": generation,
                "entry_path": str(entry_path),
                "config": dict(config or {}),
                "reload": bool(reload),
            },
            deadline_ms=deadline_ms,
        )
        if self._runtime_state in ("starting", "degraded"):
            self._transition("ready")
        return res

    def unload_plugin(self, *, plugin_id: str, deadline_ms: int = 10_000) -> dict[str, Any]:
        return self._request("plugin/unload", {"plugin_id": plugin_id}, deadline_ms=deadline_ms)

    def probe_plugin(self, *, plugin_id: str | None = None, deadline_ms: int = 5000) -> dict[str, Any]:
        if not self.is_running:
            return {
                "healthy": False,
                "plugin_id": plugin_id,
                "runtime_state": self._runtime_state,
                "callable_capabilities": [],
                "error": self._last_error,
            }
        params = {"plugin_id": plugin_id} if plugin_id else {}
        return self._request("plugin/health", params, deadline_ms=deadline_ms)

    def list_capabilities(self, *, deadline_ms: int = 5000) -> dict[str, Any]:
        if not self.is_running:
            return {"capabilities": [], "mcp_servers": []}
        return self._request("capability/list", {}, deadline_ms=deadline_ms)

    def get_status(self, *, deadline_ms: int = 5000) -> dict[str, Any]:
        if not self.is_running:
            return {
                "runtime_state": self._runtime_state,
                "pid": None,
                "isolation": self._isolation_info,
                "plugins": [],
                "capabilities": [],
                "last_error": self._last_error,
                "stderr_tail": list(self._stderr_tail[-20:]),
            }
        try:
            st = self._request("plugin/status", {}, deadline_ms=deadline_ms)
            return {
                **st,
                "supervisor_state": self._runtime_state,
                "isolation": self._isolation_info,
                "uds_socket_path": str(self._uds_socket_path) if self._uds_server else None,
                "last_error": self._last_error,
            }
        except Exception as exc:
            return {
                "runtime_state": self._runtime_state,
                "pid": self.pid,
                "isolation": self._isolation_info,
                "plugins": [],
                "capabilities": [],
                "last_error": self._last_error or make_error_envelope("E_TRANSPORT_FAILURE", str(exc)),
                "stderr_tail": list(self._stderr_tail[-20:]),
            }

    def invoke_capability(
        self,
        *,
        installation_id: str,
        generation: int,
        raw_provider_id: str = "cordis-host",
        raw_server_id: str,
        raw_tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        deadline_ms: int = 30_000,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "capability/invoke",
            {
                "installation_id": installation_id,
                "generation": generation,
                "raw_provider_id": raw_provider_id,
                "raw_server_id": raw_server_id,
                "raw_tool_name": raw_tool_name,
                "arguments": dict(arguments or {}),
            },
            deadline_ms=deadline_ms,
            request_id=request_id,
        )

    def shutdown(self, *, grace_s: float = 2.0) -> None:
        with self._lock:
            self._stopping = True
            if self._runtime_state not in ("stopped", "stopping"):
                self._transition("stopping")

            client = self._uds_client
            self._uds_client = None
            server = self._uds_server
            self._uds_server = None
            proc = self._proc
            self._proc = None

        if client is not None:
            client.close()
        if server is not None:
            server.close()

        self._fail_stdio_pending(PluginContractError("E_CANCELLED", "Cordis worker bridge shut down"))

        if proc is not None:
            if proc.poll() is None:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                except OSError:
                    pass
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=grace_s)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

        for owned_dir in (self._owned_uds_dir, self._owned_tmp_dir):
            if owned_dir is not None and owned_dir.exists():
                shutil.rmtree(owned_dir, ignore_errors=True)

        with self._lock:
            self._transition("stopped")
