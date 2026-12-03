"""Real JSON-RPC 2.0 Stdio MCP Transport Adapter (V17P-W05).

Compatible with `deploy/mimi_cli/bound_mcp.py` invariants:
- Real subprocess JSON-RPC 2.0 over stdin/stdout (newline-delimited and LSP Content-Length framing)
- Protocol negotiation (`initialize` -> `notifications/initialized`)
- `tools/list`, `tools/call`, `resources/list`, `resources/read` (preserving `ui://` & `_meta`)
- Async dispatch of server notifications (`notifications/tools/list_changed`, etc.)
- Replies to server `ping` requests and rejects unadvertised client capabilities (`-32601`)
- Bounded deadline -> sends `notifications/cancelled` + raises `E_DEADLINE`
- Explicit cancellation -> sends `notifications/cancelled` + raises `E_CANCELLED`
- Scrubbed child environment (never leaks `ASSISTHUB_*`/`MIMI_*` unless explicitly configured)
- Process-group termination (`start_new_session=True` + `os.killpg`) + FD closure (zero orphans)
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json
import os
import queue
import selectors
import signal
import subprocess
import threading
import time
from typing import Any
import uuid

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.contracts.errors import sanitize_error_message

from .models import (
    CancelToken,
    MAX_MCP_FRAME_BYTES,
    MAX_MCP_INVENTORY_ITEMS,
    MAX_MCP_PAGES,
    McpCloseResult,
    McpServerConfig,
    SUPPORTED_MCP_PROTOCOL_VERSIONS,
    TransportCounters,
    TransportStats,
    build_scrubbed_env,
)


@dataclass
class _PendingRequest:
    request_id: str
    mutating: bool
    event: threading.Event = field(default_factory=threading.Event)
    response: dict[str, Any] | None = None
    error: Exception | None = None


def _encode_stdio_frame(message: Mapping[str, Any], framing: str) -> bytes:
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if framing == "content_length":
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        frame = header + body
    else:
        frame = body + b"\n"
    if len(frame) > MAX_MCP_FRAME_BYTES:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"Outgoing MCP stdio frame exceeds {MAX_MCP_FRAME_BYTES} byte limit",
        )
    return frame


def _map_rpc_error(err_obj: Mapping[str, Any], method: str) -> PluginContractError:
    rpc_code = err_obj.get("code")
    msg = sanitize_error_message(str(err_obj.get("message") or f"MCP RPC error in {method}"))
    data = err_obj.get("data") if isinstance(err_obj.get("data"), Mapping) else {}
    lower = msg.lower()
    if rpc_code == -32007 or "auth_required" in lower or "unauthorized" in lower:
        code = "E_AUTH_REQUIRED"
    elif rpc_code == -32008 or "auth_expired" in lower or "token expired" in lower:
        code = "E_AUTH_EXPIRED"
    elif rpc_code == -32005 or "denied" in lower or "forbidden" in lower:
        code = "E_GRANT_DENIED"
    elif rpc_code == -32006 or "revoked" in lower:
        code = "E_GRANT_REVOKED"
    elif rpc_code == -32011 or "timeout" in lower or "deadline" in lower:
        code = "E_DEADLINE"
    elif rpc_code == -32012 or "cancel" in lower:
        code = "E_CANCELLED"
    elif rpc_code == -32601 or "method not found" in lower:
        code = "E_UNSUPPORTED"
    elif rpc_code == -32602 or "invalid params" in lower:
        code = "E_BAD_MANIFEST"
    else:
        code = "E_TRANSPORT_FAILURE"
    return PluginContractError(
        code,
        msg,
        details={"method": method, "rpc_code": rpc_code, **({k: v for k, v in data.items()} if data else {})},
    )


class StdioMcpTransport:
    """Real JSON-RPC 2.0 subprocess transport for a single MCP server generation."""

    def __init__(
        self,
        config: McpServerConfig,
        *,
        counters: TransportCounters | None = None,
        on_notification: Callable[[str, dict[str, Any]], None] | None = None,
        on_disconnect: Callable[[str], None] | None = None,
        base_env: Mapping[str, str] | None = None,
    ) -> None:
        if config.transport != "stdio":
            raise PluginContractError("E_BAD_MANIFEST", "StdioMcpTransport requires transport='stdio'")
        self.config = config
        self.counters = counters or TransportCounters()
        self._on_notification = on_notification
        self._on_disconnect = on_disconnect
        self._base_env = base_env

        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._pgid: int | None = None
        self._pid: int | None = None
        self._pending: dict[str, _PendingRequest] = {}
        self._connected = False
        self._closed = False
        self._disconnect_notified = False
        self._negotiated_protocol_version: str | None = None
        self._server_capabilities: dict[str, Any] = {}
        self._server_info: dict[str, Any] = {}
        self._stderr_tail: deque[str] = deque(maxlen=64)

        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._notif_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue(maxsize=256)
        self._notif_thread: threading.Thread | None = None

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected and not self._closed and self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int | None:
        with self._lock:
            return self._pid

    @property
    def protocol_version(self) -> str | None:
        with self._lock:
            return self._negotiated_protocol_version

    @property
    def server_capabilities(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._server_capabilities)

    @property
    def server_info(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._server_info)

    @property
    def stderr_tail(self) -> list[str]:
        with self._lock:
            return list(self._stderr_tail)

    def stats(self) -> TransportStats:
        return self.counters.snapshot()

    def connect(self, *, timeout_s: float | None = None, cancel_token: CancelToken | None = None) -> dict[str, Any]:
        with self._lock:
            if self._connected and not self._closed and self._proc is not None and self._proc.poll() is None:
                return {
                    "protocolVersion": self._negotiated_protocol_version,
                    "capabilities": dict(self._server_capabilities),
                    "serverInfo": dict(self._server_info),
                }
            if self._closed:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Stdio MCP transport is already closed")

        startup_budget = float(timeout_s if timeout_s is not None else self.config.startup_timeout_s)
        if cancel_token is not None and cancel_token.is_cancelled:
            raise PluginContractError("E_CANCELLED", f"MCP stdio connect cancelled: {cancel_token.reason}")

        env = build_scrubbed_env(
            base_env=self._base_env,
            extra_env=self.config.env,
            explicit_allowlist=self.config.explicit_env_allowlist,
        )

        self.counters.record_connect()
        try:
            proc = subprocess.Popen(
                list(self.config.command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                cwd=self.config.cwd,
                start_new_session=True,
                bufsize=0,
            )
        except OSError as exc:
            self.counters.record_error()
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Failed to launch MCP stdio subprocess: {exc}",
            ) from exc

        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        try:
            os.set_blocking(proc.stdin.fileno(), False)
        except OSError:
            pass

        with self._lock:
            self._proc = proc
            self._pid = proc.pid
            try:
                self._pgid = os.getpgid(proc.pid)
            except OSError:
                self._pgid = proc.pid

            self._notif_thread = threading.Thread(
                target=self._notification_worker,
                name=f"mcp-stdio-notif-{self.config.raw_server_id}",
                daemon=True,
            )
            self._notif_thread.start()

            self._stderr_thread = threading.Thread(
                target=self._drain_stderr,
                args=(proc.stderr,),
                name=f"mcp-stdio-stderr-{self.config.raw_server_id}",
                daemon=True,
            )
            self._stderr_thread.start()

            self._reader_thread = threading.Thread(
                target=self._read_loop,
                args=(proc.stdout,),
                name=f"mcp-stdio-stdout-{self.config.raw_server_id}",
                daemon=True,
            )
            self._reader_thread.start()

        try:
            init_result = self.request(
                "initialize",
                {
                    "protocolVersion": self.config.protocol_version,
                    "capabilities": {},
                    "clientInfo": {
                        "name": self.config.client_name,
                        "version": self.config.client_version,
                    },
                },
                timeout_s=startup_budget,
                cancel_token=cancel_token,
                mutating=False,
                _allow_during_connect=True,
            )
            if not isinstance(init_result, Mapping):
                raise PluginContractError("E_BAD_MANIFEST", "MCP initialize response must be a JSON object")
            negotiated = init_result.get("protocolVersion") or self.config.protocol_version
            if not isinstance(negotiated, str) or negotiated not in SUPPORTED_MCP_PROTOCOL_VERSIONS:
                raise PluginContractError(
                    "E_UNSUPPORTED",
                    f"Server negotiated unsupported MCP protocolVersion {negotiated!r}",
                )
            with self._lock:
                self._negotiated_protocol_version = negotiated
                caps = init_result.get("capabilities")
                self._server_capabilities = dict(caps) if isinstance(caps, Mapping) else {}
                sinfo = init_result.get("serverInfo")
                self._server_info = dict(sinfo) if isinstance(sinfo, Mapping) else {}
                self._connected = True

            self.notify("notifications/initialized", {}, timeout_s=min(startup_budget, 2.0))
            return dict(init_result)
        except Exception:
            self.close()
            raise

    def _write_frame(self, message: Mapping[str, Any], *, deadline: float, is_notification: bool) -> int:
        framing = "content_length" if self.config.framing == "content_length" else "newline"
        frame = _encode_stdio_frame(message, framing)
        with self._write_lock:
            with self._lock:
                proc = self._proc
                closed = self._closed
            if closed or proc is None or proc.stdin is None or proc.stdin.closed:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Stdio MCP stdin is closed")
            fd = proc.stdin.fileno()
            view = memoryview(frame)
            with selectors.DefaultSelector() as selector:
                selector.register(fd, selectors.EVENT_WRITE)
                while view:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise PluginContractError("E_DEADLINE", "Timed out writing MCP stdio request")
                    ready = selector.select(min(remaining, 0.25))
                    if not ready:
                        if proc.poll() is not None:
                            raise PluginContractError("E_TRANSPORT_FAILURE", "MCP stdio child exited during write")
                        continue
                    try:
                        written = os.write(fd, view)
                    except BlockingIOError:
                        continue
                    except OSError as exc:
                        raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP stdio write failed: {exc}") from exc
                    if written == 0:
                        raise PluginContractError("E_TRANSPORT_FAILURE", "MCP stdio pipe closed during write")
                    view = view[written:]
            if is_notification:
                self.counters.record_notification_sent(len(frame))
            else:
                self.counters.record_request_sent(len(frame))
            return len(frame)

    def notify(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float = 2.0,
    ) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = dict(params)
        deadline = time.monotonic() + max(0.05, float(timeout_s))
        self._write_frame(payload, deadline=deadline, is_notification=True)

    def _send_cancelled_best_effort(self, request_id: str, reason: str) -> None:
        self.counters.record_cancel()
        try:
            self.notify(
                "notifications/cancelled",
                {"requestId": request_id, "reason": sanitize_error_message(reason, max_len=128)},
                timeout_s=0.5,
            )
        except Exception:
            pass

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        mutating: bool = False,
        _allow_during_connect: bool = False,
    ) -> Any:
        if cancel_token is not None and cancel_token.is_cancelled:
            raise PluginContractError("E_CANCELLED", f"MCP request {method!r} cancelled before send")

        with self._lock:
            if self._closed or self._proc is None:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Stdio MCP transport is not connected")
            if not _allow_during_connect and not self._connected:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Stdio MCP transport handshake not complete")

        req_timeout = float(timeout_s if timeout_s is not None else self.config.request_timeout_s)
        deadline = time.monotonic() + req_timeout
        request_id = uuid.uuid4().hex
        pending = _PendingRequest(request_id=request_id, mutating=mutating)

        with self._lock:
            self._pending[request_id] = pending

        unsub_cancel: Callable[[], None] | None = None
        if cancel_token is not None:
            unsub_cancel = cancel_token.on_cancel(lambda _reason: pending.event.set())

        try:
            message: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": dict(params) if params is not None else {},
            }
            self._write_frame(message, deadline=deadline, is_notification=False)
            request_written = True

            while True:
                if cancel_token is not None and cancel_token.is_cancelled:
                    self._send_cancelled_best_effort(request_id, cancel_token.reason)
                    if request_written and mutating:
                        self.counters.record_error()
                        raise PluginContractError(
                            "E_UNKNOWN_SIDE_EFFECT",
                            f"MCP stdio mutating request {method!r} cancelled after write ({cancel_token.reason}); outcome requires reconciliation",
                            details={"method": method, "request_id": request_id, "cause": "cancelled"},
                        )
                    raise PluginContractError(
                        "E_CANCELLED",
                        f"MCP stdio request {method!r} cancelled: {cancel_token.reason}",
                    )
                if pending.event.is_set():
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._send_cancelled_best_effort(request_id, "deadline_exceeded")
                    self.counters.record_error()
                    if request_written and mutating:
                        raise PluginContractError(
                            "E_UNKNOWN_SIDE_EFFECT",
                            f"MCP stdio mutating request {method!r} exceeded deadline ({req_timeout:.3f}s) after write; outcome requires reconciliation",
                            details={"method": method, "request_id": request_id, "cause": "deadline_exceeded"},
                        )
                    raise PluginContractError(
                        "E_DEADLINE",
                        f"MCP stdio request {method!r} exceeded deadline ({req_timeout:.3f}s)",
                    )
                pending.event.wait(timeout=min(remaining, 0.1))

            if pending.error is not None:
                self.counters.record_error()
                raise pending.error
            if pending.response is None:
                self.counters.record_error()
                code = "E_UNKNOWN_SIDE_EFFECT" if mutating else "E_TRANSPORT_FAILURE"
                raise PluginContractError(code, f"MCP stdio transport ended without response for {method!r}")
            if "error" in pending.response and pending.response["error"] is not None:
                self.counters.record_error()
                err = pending.response["error"]
                if isinstance(err, Mapping):
                    raise _map_rpc_error(err, method)
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP RPC error in {method!r}: {err}")
            if mutating and "result" not in pending.response:
                self.counters.record_error()
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"MCP stdio mutating response for {method!r} missing 'result' field; outcome requires reconciliation",
                    details={"method": method, "request_id": request_id, "cause": "missing_result"},
                )
            return pending.response.get("result")
        finally:
            if unsub_cancel is not None:
                unsub_cancel()
            with self._lock:
                self._pending.pop(request_id, None)

    def paginate(
        self,
        method: str,
        list_key: str,
        *,
        timeout_s: float | None = None,
        deadline_s: float | None = None,
        cancel_token: CancelToken | None = None,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        per_page_timeout = float(timeout_s if timeout_s is not None else self.config.request_timeout_s)
        total_budget = float(deadline_s if deadline_s is not None else per_page_timeout)
        total_deadline = time.monotonic() + total_budget
        for _ in range(MAX_MCP_PAGES):
            remaining = total_deadline - time.monotonic()
            if remaining <= 0:
                raise PluginContractError(
                    "E_DEADLINE",
                    f"MCP stdio pagination {method!r} exceeded shared deadline ({total_budget:.3f}s)",
                )
            params = {"cursor": cursor} if cursor is not None else {}
            page_budget = min(per_page_timeout, remaining)
            result = self.request(method, params, timeout_s=page_budget, cancel_token=cancel_token, mutating=False)
            if not isinstance(result, Mapping):
                raise PluginContractError("E_BAD_MANIFEST", f"Expected object from {method}")
            page_items = result.get(list_key, [])
            if not isinstance(page_items, list):
                raise PluginContractError("E_BAD_MANIFEST", f"Expected list for {method}.{list_key}")
            for item in page_items:
                if isinstance(item, Mapping):
                    rows.append(dict(item))
            if len(rows) > MAX_MCP_INVENTORY_ITEMS:
                raise PluginContractError("E_BAD_MANIFEST", f"MCP inventory exceeded {MAX_MCP_INVENTORY_ITEMS} items")
            next_cursor = result.get("nextCursor")
            if not next_cursor:
                return rows
            if not isinstance(next_cursor, str) or next_cursor in seen_cursors:
                raise PluginContractError("E_BAD_MANIFEST", f"Invalid or cyclic pagination cursor in {method}")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise PluginContractError("E_BAD_MANIFEST", f"Pagination exceeded {MAX_MCP_PAGES} pages in {method}")

    def _read_next_message(self, stream) -> tuple[dict[str, Any] | None, int]:
        framing = self.config.framing
        frame_limit = max(
            1024,
            min(16 * 1024 * 1024, int(getattr(self.config, "max_frame_bytes", MAX_MCP_FRAME_BYTES) or MAX_MCP_FRAME_BYTES)),
        )
        while True:
            raw_line = stream.readline(frame_limit + 1)
            if not raw_line:
                return (None, 0)
            if len(raw_line) > frame_limit:
                raise PluginContractError("E_BAD_MANIFEST", f"Incoming MCP stdio line exceeds {frame_limit} byte bound")
            stripped = raw_line.strip()
            if not stripped:
                continue

            lower = stripped.lower()
            if framing in ("content_length", "auto") and lower.startswith(b"content-length:"):
                total_bytes = len(raw_line)
                try:
                    content_length = int(stripped.split(b":", 1)[1].strip())
                except ValueError as exc:
                    raise PluginContractError("E_BAD_MANIFEST", "Malformed Content-Length header") from exc
                if content_length < 0 or content_length > frame_limit:
                    raise PluginContractError("E_BAD_MANIFEST", f"Content-Length exceeds {frame_limit} byte bound")
                while True:
                    hdr = stream.readline(8192)
                    if not hdr:
                        return (None, total_bytes)
                    total_bytes += len(hdr)
                    if hdr in (b"\r\n", b"\n"):
                        break
                body = bytearray()
                while len(body) < content_length:
                    chunk = stream.read(content_length - len(body))
                    if not chunk:
                        return (None, total_bytes + len(body))
                    body.extend(chunk)
                total_bytes += len(body)
                parsed = json.loads(bytes(body).decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise PluginContractError("E_BAD_MANIFEST", "MCP JSON-RPC payload must be an object")
                return (parsed, total_bytes)

            parsed = json.loads(stripped.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise PluginContractError("E_BAD_MANIFEST", "MCP JSON-RPC payload must be an object")
            return (parsed, len(raw_line))

    def _read_loop(self, stdout_stream) -> None:
        disconnect_reason = "stdio_eof"
        try:
            while True:
                msg, nbytes = self._read_next_message(stdout_stream)
                if msg is None:
                    break
                if "method" in msg:
                    self.counters.record_bytes_rx(nbytes)
                    if "id" in msg and msg["id"] is not None:
                        self._handle_server_request(msg)
                    else:
                        method = str(msg.get("method") or "")
                        params = msg.get("params")
                        payload = dict(params) if isinstance(params, Mapping) else {}
                        try:
                            self._notif_queue.put_nowait((method, payload))
                        except queue.Full:
                            pass
                    continue

                self.counters.record_response_received(nbytes)
                rid = msg.get("id")
                if rid is None:
                    continue
                with self._lock:
                    pending = self._pending.get(str(rid))
                if pending is not None:
                    pending.response = msg
                    pending.event.set()
        except Exception as exc:
            disconnect_reason = sanitize_error_message(f"stdio_read_error: {exc}")
        finally:
            self._handle_stream_closed(disconnect_reason)

    def _handle_server_request(self, msg: Mapping[str, Any]) -> None:
        rid = msg.get("id")
        method = msg.get("method")
        if method == "ping":
            resp: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "result": {}}
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": "unsupported_client_capability"},
            }
        try:
            self._write_frame(resp, deadline=time.monotonic() + 2.0, is_notification=True)
        except Exception:
            pass

    def _drain_stderr(self, stderr_stream) -> None:
        try:
            while True:
                line = stderr_stream.readline(4096)
                if not line:
                    break
                text = sanitize_error_message(line.decode("utf-8", errors="replace"), max_len=256)
                if text:
                    with self._lock:
                        self._stderr_tail.append(text)
        except Exception:
            pass

    def _notification_worker(self) -> None:
        while True:
            item = self._notif_queue.get()
            if item is None:
                return
            method, params = item
            if self._on_notification is not None:
                try:
                    self._on_notification(method, params)
                except Exception:
                    pass

    def _handle_stream_closed(self, reason: str) -> None:
        notify_cb: Callable[[str], None] | None = None
        with self._lock:
            was_connected = self._connected
            intentional = self._closed
            self._connected = False
            pending_list = list(self._pending.values())
            for pending in pending_list:
                if not pending.event.is_set():
                    code = "E_UNKNOWN_SIDE_EFFECT" if pending.mutating else "E_TRANSPORT_FAILURE"
                    pending.error = PluginContractError(
                        code,
                        f"MCP stdio connection closed while request was in flight ({reason})",
                    )
                    pending.event.set()
            if was_connected and not intentional and not self._disconnect_notified:
                self._disconnect_notified = True
                notify_cb = self._on_disconnect

        if notify_cb is not None:
            threading.Thread(
                target=notify_cb,
                args=(reason,),
                name=f"mcp-stdio-disconnect-{self.config.raw_server_id}",
                daemon=True,
            ).start()

    def close(self, *, timeout_s: float | None = None) -> McpCloseResult:
        budget = float(timeout_s if timeout_s is not None else self.config.close_timeout_s)
        with self._lock:
            self._closed = True
            self._connected = False
            proc = self._proc
            pgid = self._pgid
            pid = self._pid
            pending_list = list(self._pending.values())
            for pending in pending_list:
                if not pending.event.is_set():
                    pending.error = PluginContractError("E_TRANSPORT_FAILURE", "Stdio MCP transport closed")
                    pending.event.set()

        cleanup_errors: list[str] = []
        close_confirmed = True

        if proc is not None:
            # Close stdin first to request graceful exit
            if proc.stdin is not None and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass

            if proc.poll() is None:
                try:
                    proc.wait(timeout=min(0.15, budget * 0.25))
                except subprocess.TimeoutExpired:
                    pass

            # Always signal the entire dedicated process group (created via start_new_session=True)
            # even if the leader exited on stdin EOF, so no grandchild processes survive as orphans.
            if pgid is not None:
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except OSError:
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except OSError:
                            pass
            elif proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass

            if proc.poll() is None:
                try:
                    proc.wait(timeout=max(0.1, budget * 0.45))
                except subprocess.TimeoutExpired:
                    pass

            # Wait briefly for any remaining process group members to exit after SIGTERM
            if pgid is not None:
                pg_deadline = time.monotonic() + min(0.2, budget * 0.25)
                while time.monotonic() < pg_deadline:
                    try:
                        os.killpg(pgid, 0)
                    except ProcessLookupError:
                        break
                    except OSError:
                        break
                    time.sleep(0.01)

                try:
                    os.killpg(pgid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    pass

            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=max(0.2, budget * 0.3))
                except subprocess.TimeoutExpired as exc:
                    close_confirmed = False
                    cleanup_errors.append(f"process {pid} did not exit after SIGKILL: {exc}")

            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass

            if proc.poll() is None:
                close_confirmed = False
                cleanup_errors.append(f"process {pid} still alive after close")

        try:
            self._notif_queue.put_nowait(None)
        except queue.Full:
            pass

        for thr in (self._reader_thread, self._stderr_thread, self._notif_thread):
            if thr is not None and thr.is_alive() and thr is not threading.current_thread():
                thr.join(timeout=min(0.5, budget * 0.25))

        return McpCloseResult(
            close_confirmed=close_confirmed,
            cleanup_error="; ".join(cleanup_errors) if cleanup_errors else None,
            pid=pid,
        )
