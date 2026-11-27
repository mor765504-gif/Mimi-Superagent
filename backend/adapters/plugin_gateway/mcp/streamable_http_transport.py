"""Real MCP Streamable HTTP (`2025-03-26` / `2025-06-18`) Transport Adapter (V17P-W05).

Stdlib-only (`http.client`, `urllib.parse`, `ssl`, `socket`) so it works everywhere:
- HTTP `POST` JSON-RPC with `Accept: application/json, text/event-stream`
- Captures and echoes `Mcp-Session-Id` & `MCP-Protocol-Version`
- Handles both immediate `application/json` responses AND `text/event-stream` (SSE `data:` framing)
  including server notifications streamed alongside responses
- Supports `DELETE` session termination on close/dispose
- Invokes per-call/connect scoped credential resolver ONLY at transport boundary (never logs/stores raw tokens)
- Maps HTTP 401/403 -> `E_AUTH_EXPIRED` / `E_AUTH_REQUIRED`, supports bounded auth refresh + single retry
- Supports explicit cancellation (`notifications/cancelled` + socket abort -> `E_CANCELLED`) and deadlines (`E_DEADLINE`)
- Marks in-flight mid-request disconnects on mutating calls as `E_UNKNOWN_SIDE_EFFECT`
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import http.client
import json
import socket
import ssl
import threading
import time
from typing import Any
from urllib.parse import urlsplit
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
)


def _map_http_rpc_error(err_obj: Mapping[str, Any], method: str) -> PluginContractError:
    rpc_code = err_obj.get("code")
    msg = sanitize_error_message(str(err_obj.get("message") or f"MCP HTTP RPC error in {method}"))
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


class StreamableHttpMcpTransport:
    """Genuine MCP Streamable HTTP client using Python stdlib `http.client`."""

    def __init__(
        self,
        config: McpServerConfig,
        *,
        counters: TransportCounters | None = None,
        on_notification: Callable[[str, dict[str, Any]], None] | None = None,
        on_disconnect: Callable[[str], None] | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        if config.transport != "streamable_http" or not config.url:
            raise PluginContractError("E_BAD_MANIFEST", "StreamableHttpMcpTransport requires transport='streamable_http' and url")
        self.config = config
        self.counters = counters or TransportCounters()
        self._on_notification = on_notification
        self._on_disconnect = on_disconnect
        self._ssl_context = ssl_context

        parsed = urlsplit(config.url)
        self._scheme = parsed.scheme.lower()
        self._host = parsed.hostname or ""
        self._port = parsed.port or (443 if self._scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        self._path = path

        self._lock = threading.RLock()
        self._connected = False
        self._closed = False
        self._session_id: str | None = None
        self._negotiated_protocol_version: str | None = None
        self._server_capabilities: dict[str, Any] = {}
        self._server_info: dict[str, Any] = {}
        self._active_connections: set[http.client.HTTPConnection] = set()

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected and not self._closed

    @property
    def session_id(self) -> str | None:
        with self._lock:
            return self._session_id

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

    def stats(self) -> TransportStats:
        return self.counters.snapshot()

    def _open_connection(self, timeout_s: float) -> http.client.HTTPConnection:
        if self._scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                self._host,
                self._port,
                timeout=max(0.05, float(timeout_s)),
                context=self._ssl_context,
            )
        else:
            conn = http.client.HTTPConnection(
                self._host,
                self._port,
                timeout=max(0.05, float(timeout_s)),
            )
        return conn

    def _build_headers(
        self,
        *,
        method: str,
        include_accept: bool = True,
        include_content_type: bool = True,
        invocation_context: Any = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[dict[str, str], bool]:
        headers: dict[str, str] = {}
        if include_accept:
            headers["Accept"] = "application/json, text/event-stream"
        if include_content_type:
            headers["Content-Type"] = "application/json"

        with self._lock:
            sid = self._session_id
            proto = self._negotiated_protocol_version

        if sid:
            headers["Mcp-Session-Id"] = sid
        if proto:
            headers["MCP-Protocol-Version"] = proto

        if self.config.headers:
            for k, v in self.config.headers.items():
                if isinstance(k, str) and isinstance(v, str):
                    headers[k] = v

        # Scoped credential/header injection strictly at transport boundary
        if self.config.credential_resolver is not None:
            resolved = self.config.credential_resolver(
                {
                    "owner_key": self.config.owner_key.as_tuple(),
                    "raw_provider_id": self.config.raw_provider_id,
                    "raw_server_id": self.config.raw_server_id,
                    "url": self.config.url,
                    "method": method,
                    "invocation_context": invocation_context,
                }
            )
            if resolved:
                for k, v in resolved.items():
                    if isinstance(k, str) and isinstance(v, str):
                        headers[k] = v

        if extra_headers:
            for k, v in extra_headers.items():
                if isinstance(k, str) and isinstance(v, str):
                    headers[k] = v

        has_auth = any(k.lower() == "authorization" and v.strip() for k, v in headers.items())
        return (headers, has_auth)

    def _dispatch_notification(self, method: str, params: dict[str, Any]) -> None:
        if self._on_notification is not None:
            threading.Thread(
                target=self._safe_notify_cb,
                args=(method, params),
                name=f"mcp-http-notif-{self.config.raw_server_id}",
                daemon=True,
            ).start()

    def _safe_notify_cb(self, method: str, params: dict[str, Any]) -> None:
        if self._on_notification is not None:
            try:
                self._on_notification(method, params)
            except Exception:
                pass

    def _dispatch_disconnect(self, reason: str) -> None:
        if self._on_disconnect is not None:
            threading.Thread(
                target=self._on_disconnect,
                args=(reason,),
                name=f"mcp-http-disconnect-{self.config.raw_server_id}",
                daemon=True,
            ).start()

    def connect(
        self,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._connected and not self._closed:
                return {
                    "protocolVersion": self._negotiated_protocol_version,
                    "capabilities": dict(self._server_capabilities),
                    "serverInfo": dict(self._server_info),
                    "sessionId": self._session_id,
                }
            if self._closed:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Streamable HTTP MCP transport is already closed")

        if cancel_token is not None and cancel_token.is_cancelled:
            raise PluginContractError("E_CANCELLED", f"MCP HTTP connect cancelled: {cancel_token.reason}")

        startup_budget = float(timeout_s if timeout_s is not None else self.config.startup_timeout_s)
        self.counters.record_connect()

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
            invocation_context=invocation_context,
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

        self.notify(
            "notifications/initialized",
            {},
            timeout_s=min(startup_budget, 2.0),
            invocation_context=invocation_context,
        )
        out = dict(init_result)
        if self._session_id:
            out["sessionId"] = self._session_id
        return out

    def notify(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_s: float = 2.0,
        invocation_context: Any = None,
    ) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = dict(params)
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_MCP_FRAME_BYTES:
            raise PluginContractError("E_BAD_MANIFEST", "Outgoing MCP HTTP notification exceeds 4 MiB bound")
        headers, _ = self._build_headers(method=method, invocation_context=invocation_context)
        conn = self._open_connection(timeout_s)
        with self._lock:
            self._active_connections.add(conn)
        try:
            conn.request("POST", self._path, body=body, headers=headers)
            self.counters.record_notification_sent(len(body))
            resp = conn.getresponse()
            raw = resp.read(MAX_MCP_FRAME_BYTES + 1)
            self.counters.record_bytes_rx(len(raw))
            sid = resp.getheader("Mcp-Session-Id")
            if sid:
                with self._lock:
                    self._session_id = sid
            if resp.status == 401:
                raise PluginContractError("E_AUTH_EXPIRED", "HTTP 401 on MCP notification")
            if resp.status == 403:
                raise PluginContractError("E_AUTH_REQUIRED", "HTTP 403 on MCP notification")
            if resp.status not in (200, 202, 204):
                raise PluginContractError(
                    "E_TRANSPORT_FAILURE",
                    f"Unexpected HTTP {resp.status} for MCP notification {method!r}",
                )
        except PluginContractError:
            raise
        except (socket.timeout, TimeoutError) as exc:
            raise PluginContractError("E_DEADLINE", f"MCP HTTP notification {method!r} timed out") from exc
        except OSError as exc:
            raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP HTTP notification {method!r} failed: {exc}") from exc
        finally:
            with self._lock:
                self._active_connections.discard(conn)
            try:
                conn.close()
            except Exception:
                pass

    def _send_cancelled_best_effort(self, request_id: str, reason: str, invocation_context: Any = None) -> None:
        self.counters.record_cancel()
        try:
            self.notify(
                "notifications/cancelled",
                {"requestId": request_id, "reason": sanitize_error_message(reason, max_len=128)},
                timeout_s=0.5,
                invocation_context=invocation_context,
            )
        except Exception:
            pass

    def _read_sse_response(
        self,
        resp: http.client.HTTPResponse,
        *,
        request_id: str,
        method: str,
        deadline: float,
        cancel_token: CancelToken | None,
    ) -> dict[str, Any]:
        total_rx = 0
        data_lines: list[str] = []

        def _flush_event() -> dict[str, Any] | None:
            if not data_lines:
                return None
            raw_data = "\n".join(data_lines).strip()
            data_lines.clear()
            if not raw_data or raw_data == "[DONE]":
                return None
            parsed = json.loads(raw_data)
            messages = parsed if isinstance(parsed, list) else [parsed]
            for msg in messages:
                if not isinstance(msg, Mapping):
                    continue
                if "method" in msg and "id" not in msg:
                    m_name = str(msg.get("method") or "")
                    m_params = msg.get("params")
                    self._dispatch_notification(m_name, dict(m_params) if isinstance(m_params, Mapping) else {})
                elif str(msg.get("id")) == request_id:
                    return dict(msg)
            return None

        while True:
            if cancel_token is not None and cancel_token.is_cancelled:
                raise PluginContractError("E_CANCELLED", f"MCP HTTP SSE {method!r} cancelled: {cancel_token.reason}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PluginContractError("E_DEADLINE", f"MCP HTTP SSE {method!r} exceeded deadline")

            raw_line = resp.readline(MAX_MCP_FRAME_BYTES + 1)
            if not raw_line:
                # EOF on SSE stream; flush any pending buffered event
                matched = _flush_event()
                if matched is not None:
                    self.counters.record_response_received(0)
                    return matched
                raise EOFError("SSE stream closed before JSON-RPC response arrived")

            total_rx += len(raw_line)
            self.counters.record_bytes_rx(len(raw_line))
            if total_rx > MAX_MCP_FRAME_BYTES:
                raise PluginContractError("E_BAD_MANIFEST", "SSE stream exceeded 4 MiB bound")

            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if line == "":
                matched = _flush_event()
                if matched is not None:
                    self.counters.record_response_received(0)
                    return matched
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                val = line[5:]
                if val.startswith(" "):
                    val = val[1:]
                data_lines.append(val)

    def _single_http_attempt(
        self,
        *,
        request_id: str,
        method: str,
        body: bytes,
        timeout_s: float,
        cancel_token: CancelToken | None,
        mutating: bool,
        invocation_context: Any,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[int, dict[str, Any] | None, bool, str]:
        """Returns (status_code, jsonrpc_response_or_none, had_auth_header, www_authenticate)."""
        headers, has_auth = self._build_headers(
            method=method,
            invocation_context=invocation_context,
            extra_headers=extra_headers,
        )
        deadline = time.monotonic() + timeout_s
        conn = self._open_connection(timeout_s)
        with self._lock:
            self._active_connections.add(conn)

        def _abort_conn(_reason: str) -> None:
            try:
                if conn.sock is not None:
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

        unsub_cancel = cancel_token.on_cancel(_abort_conn) if cancel_token is not None else None
        request_written = False
        try:
            conn.putrequest("POST", self._path)
            for k, v in headers.items():
                conn.putheader(k, v)
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            conn.send(body)
            request_written = True
            self.counters.record_request_sent(len(body))

            resp = conn.getresponse()
            sid = resp.getheader("Mcp-Session-Id")
            if sid:
                with self._lock:
                    self._session_id = sid

            www_auth = resp.getheader("WWW-Authenticate") or ""
            status = resp.status
            content_type = (resp.getheader("Content-Type") or "").lower()

            if status in (401, 403):
                raw_err = resp.read(65536)
                self.counters.record_bytes_rx(len(raw_err))
                return (status, None, has_auth, www_auth)

            if status in (202, 204):
                return (status, None, has_auth, www_auth)

            if status < 200 or status >= 300:
                raw_err = resp.read(65536)
                self.counters.record_bytes_rx(len(raw_err))
                snippet = sanitize_error_message(raw_err.decode("utf-8", errors="replace"), max_len=200)
                raise PluginContractError(
                    "E_TRANSPORT_FAILURE",
                    f"MCP HTTP {status} on {method!r}: {snippet or resp.reason}",
                    details={"http_status": status, "method": method},
                )

            if "text/event-stream" in content_type:
                matched = self._read_sse_response(
                    resp,
                    request_id=request_id,
                    method=method,
                    deadline=deadline,
                    cancel_token=cancel_token,
                )
                return (status, matched, has_auth, www_auth)

            raw_body = resp.read(MAX_MCP_FRAME_BYTES + 1)
            if len(raw_body) > MAX_MCP_FRAME_BYTES:
                raise PluginContractError("E_BAD_MANIFEST", "MCP HTTP response exceeds 4 MiB bound")
            self.counters.record_response_received(len(raw_body))
            if not raw_body.strip():
                raise EOFError("Empty HTTP response body for JSON-RPC request")
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                if request_written and mutating:
                    raise PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        f"MCP HTTP mutating call {method!r} returned malformed JSON response; outcome requires reconciliation",
                        details={"method": method, "request_id": request_id, "cause": "malformed_json"},
                    ) from exc
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Malformed MCP HTTP JSON response for {method!r}: {exc}",
                    details={"method": method},
                ) from exc
            if isinstance(parsed, list):
                matched_item = None
                for item in parsed:
                    if isinstance(item, Mapping):
                        if "method" in item and "id" not in item:
                            self._dispatch_notification(
                                str(item.get("method") or ""),
                                dict(item.get("params")) if isinstance(item.get("params"), Mapping) else {},
                            )
                        elif str(item.get("id")) == request_id:
                            matched_item = dict(item)
                if matched_item is None:
                    if request_written and mutating:
                        raise PluginContractError(
                            "E_UNKNOWN_SIDE_EFFECT",
                            f"MCP HTTP mutating call {method!r} returned no matching response id; outcome requires reconciliation",
                            details={"method": method, "request_id": request_id, "cause": "missing_response_id"},
                        )
                    raise PluginContractError("E_TRANSPORT_FAILURE", f"No matching response id for {method!r}")
                return (status, matched_item, has_auth, www_auth)
            if not isinstance(parsed, Mapping):
                if request_written and mutating:
                    raise PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        f"MCP HTTP mutating call {method!r} returned non-object JSON-RPC response; outcome requires reconciliation",
                        details={"method": method, "request_id": request_id, "cause": "invalid_response_schema"},
                    )
                raise PluginContractError("E_BAD_MANIFEST", "MCP HTTP JSON-RPC response must be an object")
            return (status, dict(parsed), has_auth, www_auth)
        except PluginContractError as exc:
            if request_written and exc.code == "E_CANCELLED":
                reason = cancel_token.reason if cancel_token is not None else "cancelled"
                self._send_cancelled_best_effort(request_id, reason, invocation_context)
            elif request_written and exc.code == "E_DEADLINE":
                self._send_cancelled_best_effort(request_id, "deadline_exceeded", invocation_context)
                if mutating:
                    raise PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        f"MCP HTTP mutating request {method!r} exceeded deadline ({timeout_s:.3f}s) after write; outcome requires reconciliation",
                        details={"method": method, "request_id": request_id, "cause": "deadline_exceeded"},
                    ) from exc
            elif request_written and mutating and exc.code == "E_BAD_MANIFEST":
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"MCP HTTP mutating request {method!r} returned schema-invalid response after write; outcome requires reconciliation",
                    details={"method": method, "request_id": request_id, "cause": "invalid_response_schema"},
                ) from exc
            raise
        except (socket.timeout, TimeoutError) as exc:
            if cancel_token is not None and cancel_token.is_cancelled:
                self._send_cancelled_best_effort(request_id, cancel_token.reason, invocation_context)
                raise PluginContractError("E_CANCELLED", f"MCP HTTP {method!r} cancelled") from exc
            self._send_cancelled_best_effort(request_id, "deadline_exceeded", invocation_context)
            if request_written and mutating:
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"MCP HTTP mutating request {method!r} exceeded deadline ({timeout_s:.3f}s) after write; outcome requires reconciliation",
                    details={"method": method, "request_id": request_id, "cause": "deadline_exceeded"},
                ) from exc
            raise PluginContractError(
                "E_DEADLINE",
                f"MCP HTTP request {method!r} exceeded deadline ({timeout_s:.3f}s)",
            ) from exc
        except (
            EOFError,
            http.client.IncompleteRead,
            http.client.RemoteDisconnected,
            http.client.BadStatusLine,
            ConnectionResetError,
            BrokenPipeError,
            OSError,
        ) as exc:
            if cancel_token is not None and cancel_token.is_cancelled:
                self._send_cancelled_best_effort(request_id, cancel_token.reason, invocation_context)
                raise PluginContractError(
                    "E_CANCELLED",
                    f"MCP HTTP request {method!r} cancelled: {cancel_token.reason}",
                ) from exc
            with self._lock:
                was_connected = self._connected
                if was_connected:
                    self._connected = False
            if was_connected:
                self._dispatch_disconnect(sanitize_error_message(str(exc) or "http_disconnect"))
            if request_written and mutating:
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"MCP HTTP connection dropped in flight during mutating call {method!r}; outcome requires reconciliation",
                    details={"method": method, "request_id": request_id},
                ) from exc
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"MCP HTTP transport error during {method!r}: {exc}",
                details={"method": method},
            ) from exc
        finally:
            if unsub_cancel is not None:
                unsub_cancel()
            with self._lock:
                self._active_connections.discard(conn)
            try:
                conn.close()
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
        invocation_context: Any = None,
        _allow_during_connect: bool = False,
    ) -> Any:
        if cancel_token is not None and cancel_token.is_cancelled:
            raise PluginContractError("E_CANCELLED", f"MCP HTTP request {method!r} cancelled before send")

        with self._lock:
            if self._closed:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Streamable HTTP MCP transport is closed")
            if not _allow_during_connect and not self._connected:
                raise PluginContractError("E_TRANSPORT_FAILURE", "Streamable HTTP MCP transport is not connected")

        req_timeout = float(timeout_s if timeout_s is not None else self.config.request_timeout_s)
        request_id = uuid.uuid4().hex
        message: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": dict(params) if params is not None else {},
        }
        body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_MCP_FRAME_BYTES:
            raise PluginContractError("E_BAD_MANIFEST", "Outgoing MCP HTTP request exceeds 4 MiB bound")

        extra_headers: Mapping[str, str] | None = None
        for attempt in range(2):
            try:
                status, response, has_auth, www_auth = self._single_http_attempt(
                    request_id=request_id,
                    method=method,
                    body=body,
                    timeout_s=req_timeout,
                    cancel_token=cancel_token,
                    mutating=mutating,
                    invocation_context=invocation_context,
                    extra_headers=extra_headers,
                )
            except PluginContractError:
                self.counters.record_error()
                raise

            if status == 401:
                if attempt == 0 and self.config.auth_refresh_handler is not None:
                    refreshed = self.config.auth_refresh_handler(
                        {
                            "owner_key": self.config.owner_key.as_tuple(),
                            "raw_provider_id": self.config.raw_provider_id,
                            "raw_server_id": self.config.raw_server_id,
                            "url": self.config.url,
                            "status": status,
                            "www_authenticate": www_auth,
                            "invocation_context": invocation_context,
                        }
                    )
                    if refreshed:
                        if isinstance(refreshed, Mapping):
                            extra_headers = dict(refreshed)
                        continue
                self.counters.record_error()
                code = "E_AUTH_EXPIRED" if has_auth else "E_AUTH_REQUIRED"
                raise PluginContractError(
                    code,
                    f"MCP HTTP endpoint returned 401 Unauthorized for {method!r}",
                    details={"http_status": 401, "method": method},
                )

            if status == 403:
                self.counters.record_error()
                raise PluginContractError(
                    "E_AUTH_REQUIRED",
                    f"MCP HTTP endpoint returned 403 Forbidden for {method!r}",
                    details={"http_status": 403, "method": method},
                )

            if response is None:
                self.counters.record_error()
                if mutating:
                    raise PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        f"MCP HTTP mutating endpoint returned status {status} without JSON-RPC response for {method!r}; outcome requires reconciliation",
                        details={"method": method, "request_id": request_id, "http_status": status},
                    )
                raise PluginContractError(
                    "E_TRANSPORT_FAILURE",
                    f"MCP HTTP endpoint returned status {status} without JSON-RPC response for {method!r}",
                )

            if "error" in response and response["error"] is not None:
                self.counters.record_error()
                err = response["error"]
                if isinstance(err, Mapping):
                    raise _map_http_rpc_error(err, method)
                raise PluginContractError("E_TRANSPORT_FAILURE", f"MCP HTTP RPC error in {method!r}: {err}")

            if mutating and "result" not in response:
                self.counters.record_error()
                raise PluginContractError(
                    "E_UNKNOWN_SIDE_EFFECT",
                    f"MCP HTTP mutating response for {method!r} missing 'result' field; outcome requires reconciliation",
                    details={"method": method, "request_id": request_id, "cause": "missing_result"},
                )

            return response.get("result")

        self.counters.record_error()
        raise PluginContractError("E_AUTH_EXPIRED", f"Authentication failed after refresh retry for {method!r}")

    def paginate(
        self,
        method: str,
        list_key: str,
        *,
        timeout_s: float | None = None,
        cancel_token: CancelToken | None = None,
        invocation_context: Any = None,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_MCP_PAGES):
            params = {"cursor": cursor} if cursor is not None else {}
            result = self.request(
                method,
                params,
                timeout_s=timeout_s,
                cancel_token=cancel_token,
                mutating=False,
                invocation_context=invocation_context,
            )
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

    def close(self, *, timeout_s: float | None = None, invocation_context: Any = None) -> McpCloseResult:
        budget = float(timeout_s if timeout_s is not None else self.config.close_timeout_s)
        with self._lock:
            self._closed = True
            self._connected = False
            sid = self._session_id
            active = list(self._active_connections)

        for conn in active:
            try:
                conn.close()
            except Exception:
                pass

        session_terminated: bool | None = None
        cleanup_error: str | None = None

        if sid:
            headers, _ = self._build_headers(
                method="session/delete",
                include_accept=False,
                include_content_type=False,
                invocation_context=invocation_context,
            )
            headers["Mcp-Session-Id"] = sid
            conn = self._open_connection(min(budget, 2.0))
            try:
                conn.request("DELETE", self._path, headers=headers)
                self.counters.record_notification_sent(0)
                resp = conn.getresponse()
                raw = resp.read(4096)
                self.counters.record_bytes_rx(len(raw))
                session_terminated = resp.status in (200, 202, 204, 404, 405)
                if not session_terminated:
                    cleanup_error = f"DELETE session returned HTTP {resp.status}"
            except Exception as exc:
                session_terminated = False
                cleanup_error = sanitize_error_message(f"DELETE session failed: {exc}")
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        with self._lock:
            self._session_id = None

        return McpCloseResult(
            close_confirmed=True,
            cleanup_error=cleanup_error,
            session_terminated=session_terminated,
        )
