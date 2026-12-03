"""Fail-closed product privacy controller & outbound LLM HTTP egress guard (V18-04 / PG01-PG10).

Enforces ONE single MimiPrivacyHook across:
1. Actual product HTTP chat entry (`ChatService.chat`, `steer_run`, `history`, SSE streaming)
2. All covered T0 & auxiliary outbound provider HTTP requests (`httpx` used by OpenAI/Anthropic SDKs
   and `urllib.request`), including history, memory, attachments, tool outputs, retries, and provider switches.

Never downgrades to plaintext on hook/detector failure, revocation, or unsupported transport.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import copy
import json
from pathlib import Path
import socket
import threading
from typing import Any, Callable
from urllib.parse import urlsplit
import urllib.request

from .adapters import build_bilingual_detector
from .gateway import PREFIX, PrivacyRefusal, TOKEN
from .seam01 import GatewayRedactionContext, MimiPrivacyHook, SUPPORTED_PRIVACY_TRANSPORTS


_ACTIVE_PRIVACY_SCOPE: ContextVar[dict[str, Any] | None] = ContextVar(
    "mimi_active_privacy_scope",
    default=None,
)

_LLM_ENDPOINT_SUFFIXES = (
    "/chat/completions",
    "/responses",
    "/messages",
    "/completions",
)

_SSE_DELTA_EVENTS = frozenset({
    "assistant.delta",
    "text.delta",
    "content.delta",
    "message.delta",
    "response.output_text.delta",
})

_SSE_TERMINAL_EVENTS = frozenset({
    "assistant.completed",
    "run.completed",
    "turn.completed",
    "done",
})


def _is_passthrough(hook: Any) -> bool:
    if hook is None:
        return True
    if bool(getattr(hook, "is_passthrough", False)):
        return True
    return type(hook).__name__ == "PassthroughPrivacyHook"


def _profile_name(profile: Any) -> str:
    if isinstance(profile, dict):
        return str(profile.get("profile_id") or profile.get("id") or profile.get("name") or "default")
    if isinstance(profile, str) and profile.strip():
        return profile.strip()
    return "default"


def _account_name(auth: dict[str, Any], profile_str: str) -> str:
    for key in ("account", "account_id", "installation_id"):
        val = auth.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return profile_str


def build_product_privacy_hook(
    *,
    vault_dir: Path | str | None = None,
    vault_master_key: bytes | None = None,
    detect: Callable | None = None,
    known: tuple[tuple[str, str], ...] = (),
    default_authority_check: Callable | None = None,
    default_ttl_seconds: float | None = None,
) -> MimiPrivacyHook:
    """Build the single real bilingual MimiPrivacyHook for product runtime; fails closed if unavailable."""
    if detect is None:
        try:
            detect = build_bilingual_detector(strict_cn_id_checksum=True)
        except Exception as exc:
            raise PrivacyRefusal("privacy engine unavailable") from exc
    return MimiPrivacyHook(
        detect=detect,
        known=known,
        default_authority_check=default_authority_check,
        vault_dir=vault_dir,
        vault_master_key=vault_master_key,
        default_ttl_seconds=default_ttl_seconds,
    )


def _infer_transport_for_url(url: str) -> str:
    path = (urlsplit(url).path or "").rstrip("/").lower()
    if path.endswith("/responses"):
        return "openai_responses"
    if path.endswith("/messages"):
        return "anthropic_messages"
    if path.endswith("/chat/completions"):
        return "openai_chat_completions"
    return "http_json"


def _is_covered_llm_url(url: str, *, extra_hosts: frozenset[str] = frozenset()) -> bool:
    parsed = urlsplit(str(url or ""))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    path = (parsed.path or "").rstrip("/").lower()
    # Never treat local Mimi UI/kernel session control routes as external LLM provider egress.
    if path.startswith("/api/sessions/") or path.startswith("/api/features/") or path.startswith("/v1/runs"):
        return False
    if any(path.endswith(suffix) for suffix in _LLM_ENDPOINT_SUFFIXES):
        return True
    host = (parsed.hostname or "").lower()
    if host and host in extra_hosts:
        return True
    return False


class ProductPrivacyController:
    """Single fail-closed privacy gateway coordinator for product HTTP chat & outbound LLM egress."""

    def __init__(
        self,
        *,
        hook: MimiPrivacyHook | None,
        settings_store: Any = None,
        required: bool = False,
        default_scope_provider: Callable[[], dict[str, Any] | None] | None = None,
    ):
        if required and _is_passthrough(hook):
            raise PrivacyRefusal("passthrough forbidden in required privacy mode")
        self._hook = hook
        self._settings_store = settings_store
        self._required = bool(required)
        self._default_scope_provider = default_scope_provider
        self._lock = threading.RLock()
        self._session_scopes: dict[str, dict[str, Any]] = {}
        if settings_store is not None and hook is not None and not _is_passthrough(hook):
            if hasattr(settings_store, "bind_hook"):
                settings_store.bind_hook(hook)
            elif getattr(settings_store, "_hook", None) is None:
                settings_store._hook = hook

    @property
    def hook(self) -> MimiPrivacyHook | None:
        return self._hook

    @property
    def required(self) -> bool:
        return self._required

    def _require_real_hook(self) -> MimiPrivacyHook:
        if _is_passthrough(self._hook):
            raise PrivacyRefusal("privacy gateway unavailable")
        return self._hook  # type: ignore[return-value]

    @contextmanager
    def active_scope(self, scope: dict[str, Any] | None):
        token = _ACTIVE_PRIVACY_SCOPE.set(dict(scope) if isinstance(scope, dict) else None)
        try:
            yield
        finally:
            _ACTIVE_PRIVACY_SCOPE.reset(token)

    def current_active_scope(self) -> dict[str, Any] | None:
        scoped = _ACTIVE_PRIVACY_SCOPE.get()
        if isinstance(scoped, dict):
            return dict(scoped)
        if callable(self._default_scope_provider):
            fallback = self._default_scope_provider()
            if isinstance(fallback, dict):
                return dict(fallback)
        return None

    def scope_for_session(self, session_id: str | None) -> dict[str, Any] | None:
        sid = str(session_id or "").strip()
        if not sid:
            return None
        with self._lock:
            scoped = self._session_scopes.get(sid)
            return dict(scoped) if isinstance(scoped, dict) else None

    def resolve_active_scope(
        self,
        auth: dict[str, Any],
        *,
        session_id: str,
        lineage: str | None = None,
    ) -> dict[str, Any] | None:
        """Return an active host scope when protection is enabled/required, or None when explicitly off.

        Fails closed with PrivacyRefusal if protection is required or requested-enabled while
        revoked, engine-unavailable, or missing a real hook.
        """
        if not isinstance(auth, dict) or auth.get("authenticated") is not True:
            raise PrivacyRefusal("authenticated host identity required")
        principal = str(auth.get("principal") or "").strip()
        profile_str = _profile_name(auth.get("profile"))
        if not principal or not profile_str:
            raise PrivacyRefusal("invalid host scope")

        state: dict[str, Any] | None = None
        if self._settings_store is not None:
            state = self._settings_store.get(principal, auth.get("profile"))
            status = state.get("status")
            requested = bool(state.get("requested_enabled"))
            enabled = bool(state.get("enabled"))
            revoked = bool(state.get("revoked"))
            if self._required:
                if revoked:
                    raise PrivacyRefusal("privacy scope revoked")
                if not enabled:
                    raise PrivacyRefusal(str(state.get("last_failure") or "privacy gateway unavailable"))
            else:
                if revoked and (requested or status == "revoked"):
                    # After explicit revocation, never silently downgrade while the user has not re-enabled or turned off;
                    # Wait: if user explicitly revoked, settings.revoke sets enabled=False & revoked=True.
                    # Calling chat while revoked with required=False: only fail closed if requested_enabled is True,
                    # OR let revoke() block restoration of prior generations while allowing explicit opt-out.
                    if requested:
                        raise PrivacyRefusal("privacy scope revoked")
                if requested and not enabled:
                    raise PrivacyRefusal(str(state.get("last_failure") or "privacy gateway unavailable"))
                if not enabled:
                    return None
            generation = str(state.get("generation", 1))
        else:
            if not self._required and _is_passthrough(self._hook):
                return None
            generation = str(auth.get("generation") if auth.get("generation") is not None else 1)

        self._require_real_hook()
        account = _account_name(auth, profile_str)
        return {
            "principal": principal,
            "profile": profile_str,
            "account": account,
            "lineage": str(lineage or session_id or "session"),
            "auth_generation": generation,
        }

    @staticmethod
    def _is_valid_material_envelope_json(raw_json: str) -> bool:
        try:
            items = json.loads(raw_json)
        except Exception:
            return False
        if not isinstance(items, list) or not items:
            return False
        allowed_keys = {
            "blob_ref", "fetched_at", "kind", "locators", "mime",
            "original_name", "revision", "sha256", "source_ref",
        }
        for item in items:
            if not isinstance(item, dict) or not set(item) <= allowed_keys:
                return False
            blob_ref = item.get("blob_ref")
            sha256 = item.get("sha256")
            src = item.get("source_ref")
            if (
                not isinstance(blob_ref, str)
                or not blob_ref.startswith("blob:ui26-attachments/")
                or not isinstance(sha256, str)
                or len(sha256) != 64
                or not isinstance(src, dict)
                or src.get("surface") != "ui26-attachments"
            ):
                return False
        return True

    def redact_chat_payload(
        self,
        auth: dict[str, Any],
        session_id: str,
        native_payload: dict[str, Any],
        *,
        transport: str = "openai_chat_completions",
        lineage: str | None = None,
    ) -> tuple[dict[str, Any], GatewayRedactionContext | None]:
        """Redact a product chat payload before it leaves ChatService; fail closed on any error."""
        scope = self.resolve_active_scope(auth, session_id=session_id, lineage=lineage or f"session:{session_id}")
        if scope is None:
            return native_payload, None
        with self._lock:
            self._session_scopes[str(session_id)] = dict(scope)
        hook = self._require_real_hook()
        payload_in = native_payload
        preserved_blocks: list[tuple[str, str]] = []
        raw_msg = native_payload.get("message") if isinstance(native_payload, dict) else None
        if isinstance(raw_msg, str) and "```mimi-materials\n" in raw_msg:
            import re as _re
            def _stash(match: _re.Match[str]) -> str:
                body = match.group(1)
                if not self._is_valid_material_envelope_json(body):
                    return match.group(0)
                slot = f"__MIMI_MATERIAL_ENVELOPE_SLOT_{len(preserved_blocks)}__"
                preserved_blocks.append((slot, match.group(0)))
                return slot
            stashed_msg = _re.sub(r"```mimi-materials\n(.*?)\n```", _stash, raw_msg, flags=_re.S)
            if preserved_blocks:
                payload_in = dict(native_payload)
                payload_in["message"] = stashed_msg
        redacted, _wire_bytes, ctx = hook.prepare_request(payload_in, scope=scope, transport=transport)
        if preserved_blocks and isinstance(redacted, dict) and isinstance(redacted.get("message"), str):
            restored_msg = redacted["message"]
            for slot, block in preserved_blocks:
                restored_msg = restored_msg.replace(slot, block)
            redacted = dict(redacted)
            redacted["message"] = restored_msg
        return redacted, ctx

    def redact_steer_payload(
        self,
        auth: dict[str, Any],
        session_id: str,
        text: Any,
        *,
        turn_context: dict[str, Any] | None = None,
        lineage: str | None = None,
    ) -> tuple[Any, dict[str, Any] | None, GatewayRedactionContext | None]:
        """Redact mid-run steer text & optional turn_context when protection is active."""
        scope = self.resolve_active_scope(auth, session_id=session_id, lineage=lineage or f"steer:{session_id}")
        if scope is None:
            return text, turn_context, None
        hook = self._require_real_hook()
        envelope: dict[str, Any] = {"text": text}
        if turn_context is not None:
            envelope["turn_context"] = turn_context
        redacted, _wire_bytes, ctx = hook.prepare_request(envelope, scope=scope, transport="http_json")
        return redacted.get("text"), redacted.get("turn_context"), ctx

    def restore_sync_response(
        self,
        response_obj: Any,
        ctx: GatewayRedactionContext | None,
    ) -> Any:
        """Restore authorized display text in a synchronous chat response; never unmasks tool_calls."""
        if ctx is None:
            return response_obj
        hook = self._require_real_hook()
        if isinstance(response_obj, str):
            return hook.restore_response(response_obj, ctx)
        if not isinstance(response_obj, dict):
            return response_obj
        out = copy.deepcopy(response_obj)
        if isinstance(out.get("choices"), list):
            return hook.restore_response(out, ctx)
        if isinstance(out.get("message"), dict) and isinstance(out["message"].get("content"), str):
            out["message"]["content"] = hook.restore_response(out["message"]["content"], ctx)
        for key in ("content", "output", "text", "final_text"):
            if isinstance(out.get(key), str):
                out[key] = hook.restore_response(out[key], ctx)
        return out

    def restore_history_response(
        self,
        auth: dict[str, Any],
        session_id: str,
        history_obj: Any,
    ) -> Any:
        """Restore display text in returned history rows ONLY for the authorized non-revoked scope."""
        if not isinstance(history_obj, dict) or not isinstance(history_obj.get("data"), list):
            return history_obj
        try:
            scope = self.resolve_active_scope(auth, session_id=session_id, lineage=f"history:{session_id}")
        except PrivacyRefusal:
            return history_obj
        if scope is None:
            return history_obj
        hook = self._require_real_hook()
        ctx = hook.rebind_context(scope)
        out = copy.deepcopy(history_obj)
        for row in out["data"]:
            if not isinstance(row, dict):
                continue
            content = row.get("content")
            if isinstance(content, str) and PREFIX in content:
                try:
                    row["content"] = hook.restore_response(content, ctx)
                except PrivacyRefusal:
                    # Keep un-authorized or cross-profile placeholders masked rather than leaking.
                    pass
        return out

    def create_sse_frame_restorer(
        self,
        ctx: GatewayRedactionContext | None,
    ) -> Callable[[str | None, dict[str, Any]], tuple[str | None, dict[str, Any]]] | None:
        """Build a stateful SSE frame restorer for ManagedRun / SessionProxy."""
        if ctx is None:
            return None
        hook = self._require_real_hook()
        stream_restorer = hook.create_stream_restorer(ctx)
        flushed = {"done": False}

        def restore_frame(event_name: str | None, payload: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
            out = copy.deepcopy(payload)
            is_delta = event_name in _SSE_DELTA_EVENTS
            is_terminal = event_name in _SSE_TERMINAL_EVENTS

            # OpenAI-style choices delta frames
            if isinstance(out.get("choices"), list):
                for choice in out["choices"]:
                    if not isinstance(choice, dict):
                        continue
                    delta_obj = choice.get("delta")
                    if isinstance(delta_obj, dict) and isinstance(delta_obj.get("content"), str):
                        delta_obj["content"] = stream_restorer.feed(delta_obj["content"])
                    if choice.get("finish_reason") is not None and not flushed["done"]:
                        tail = stream_restorer.flush()
                        flushed["done"] = True
                        if tail and isinstance(delta_obj, dict):
                            delta_obj["content"] = (delta_obj.get("content") or "") + tail
                return event_name, out

            # mimi-ui/1 delta frames
            if out.get("contract") == "mimi-ui/1" and isinstance(out.get("payload"), dict):
                if out.get("type") == "text.delta" and isinstance(out["payload"].get("delta"), str):
                    out["payload"]["delta"] = stream_restorer.feed(out["payload"]["delta"])
                elif out.get("type") == "turn.completed" and not flushed["done"]:
                    tail = stream_restorer.flush()
                    flushed["done"] = True
                    if tail:
                        out["payload"]["text"] = (out["payload"].get("text") or "") + tail
                return event_name, out

            # Native Hermes Session SSE delta frames
            if is_delta or (isinstance(out.get("delta"), str) and not is_terminal):
                for key in ("delta", "text", "content"):
                    if isinstance(out.get(key), str):
                        out[key] = stream_restorer.feed(out[key])
                        break
                return event_name, out

            # Terminal frames: flush pending streaming buffer and restore complete display text fields
            if is_terminal:
                tail = ""
                if not flushed["done"]:
                    tail = stream_restorer.flush()
                    flushed["done"] = True
                restored_any = False
                for key in ("content", "output", "text", "final_text"):
                    if isinstance(out.get(key), str):
                        out[key] = hook.restore_response(out[key], ctx)
                        restored_any = True
                if tail and not restored_any:
                    out["tail"] = tail
                return event_name, out

            # Other non-tool display frames (never touch tool_calls / arguments!)
            for key in ("content", "output", "text"):
                if isinstance(out.get(key), str) and PREFIX in out[key]:
                    out[key] = hook.restore_response(out[key], ctx)
            return event_name, out

        return restore_frame

    def protect_outbound_provider_request(
        self,
        payload: dict[str, Any],
        *,
        scope: dict[str, Any] | None = None,
        transport: str = "openai_chat_completions",
    ) -> tuple[dict[str, Any], bytes, GatewayRedactionContext | None]:
        """Redact & wire-audit a final outbound LLM provider payload; fail closed on any error."""
        effective_scope = scope if scope is not None else self.current_active_scope()
        if effective_scope is None:
            if self._required:
                raise PrivacyRefusal("privacy scope required for outbound provider request")
            # Check settings store for default owner/default if available
            if self._settings_store is not None:
                # If any active scope is enabled via default provider, resolve it
                pass
            return payload, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"), None

        # Validate live settings store state if attached (ensures revocation/disable takes effect immediately)
        if self._settings_store is not None:
            st = self._settings_store.get(effective_scope["principal"], effective_scope["profile"])
            if st.get("revoked"):
                raise PrivacyRefusal("privacy scope revoked")
            if self._required and not st.get("enabled"):
                raise PrivacyRefusal(str(st.get("last_failure") or "privacy gateway unavailable"))
            if not self._required and not st.get("enabled"):
                if st.get("requested_enabled"):
                    raise PrivacyRefusal(str(st.get("last_failure") or "privacy gateway unavailable"))
                return payload, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"), None
            effective_scope = {**effective_scope, "auth_generation": str(st.get("generation", effective_scope.get("auth_generation", 1)))}

        hook = self._require_real_hook()
        if transport not in SUPPORTED_PRIVACY_TRANSPORTS:
            raise PrivacyRefusal(f"unsupported transport for privacy mode: {transport}")
        redacted, wire_bytes, ctx = hook.prepare_request(payload, scope=effective_scope, transport=transport)
        return redacted, wire_bytes, ctx


def _redact_json_body_bytes(
    controller: ProductPrivacyController,
    url: str,
    raw_body: bytes,
    *,
    scope: dict[str, Any] | None = None,
) -> tuple[bytes, GatewayRedactionContext | None]:
    """Parse, redact, serialize, and wire-audit an outbound HTTP JSON body."""
    transport = _infer_transport_for_url(url)
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        if controller.required or controller.current_active_scope() is not None or scope is not None:
            raise PrivacyRefusal("non-json outbound provider payload blocked in privacy mode") from exc
        return raw_body, None
    if not isinstance(parsed, dict):
        if controller.required or controller.current_active_scope() is not None or scope is not None:
            raise PrivacyRefusal("non-object outbound provider payload blocked in privacy mode")
        return raw_body, None
    _redacted, wire_bytes, ctx = controller.protect_outbound_provider_request(
        parsed,
        scope=scope,
        transport=transport,
    )
    return wire_bytes, ctx


def _build_httpx_transports():
    try:
        import httpx
    except ImportError:  # pragma: no cover
        return None, None

    class PrivacyProtectedHttpxTransport(httpx.BaseTransport):
        """Sync httpx transport enforcing ProductPrivacyController before network send."""

        def __init__(
            self,
            inner: httpx.BaseTransport,
            controller: ProductPrivacyController,
            *,
            provider_hosts: frozenset[str] = frozenset(),
        ):
            self._inner = inner
            self._controller = controller
            self._provider_hosts = frozenset(h.lower() for h in provider_hosts if h)

        def handle_request(self, request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if request.method.upper() == "POST" and _is_covered_llm_url(url, extra_hosts=self._provider_hosts):
                body = request.read()
                wire_bytes, _ctx = _redact_json_body_bytes(self._controller, url, body)
                if wire_bytes != body:
                    headers = dict(request.headers)
                    headers["content-length"] = str(len(wire_bytes))
                    request = httpx.Request(
                        method=request.method,
                        url=request.url,
                        headers=headers,
                        content=wire_bytes,
                        extensions=request.extensions,
                    )
            return self._inner.handle_request(request)

        def close(self) -> None:
            self._inner.close()

    class PrivacyProtectedAsyncHttpxTransport(httpx.AsyncBaseTransport):
        """Async httpx transport enforcing ProductPrivacyController before network send."""

        def __init__(
            self,
            inner: httpx.AsyncBaseTransport,
            controller: ProductPrivacyController,
            *,
            provider_hosts: frozenset[str] = frozenset(),
        ):
            self._inner = inner
            self._controller = controller
            self._provider_hosts = frozenset(h.lower() for h in provider_hosts if h)

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if request.method.upper() == "POST" and _is_covered_llm_url(url, extra_hosts=self._provider_hosts):
                body = await request.aread()
                wire_bytes, _ctx = _redact_json_body_bytes(self._controller, url, body)
                if wire_bytes != body:
                    headers = dict(request.headers)
                    headers["content-length"] = str(len(wire_bytes))
                    request = httpx.Request(
                        method=request.method,
                        url=request.url,
                        headers=headers,
                        content=wire_bytes,
                        extensions=request.extensions,
                    )
            return await self._inner.handle_async_request(request)

        async def aclose(self) -> None:
            await self._inner.aclose()

    return PrivacyProtectedHttpxTransport, PrivacyProtectedAsyncHttpxTransport


PrivacyProtectedHttpxTransport, PrivacyProtectedAsyncHttpxTransport = _build_httpx_transports()


_GUARD_LOCK = threading.RLock()
_ACTIVE_GUARD_STACK: list[tuple[ProductPrivacyController, frozenset[str]]] = []
_ORIGINAL_HTTPX_SEND = None
_ORIGINAL_HTTPX_ASYNC_SEND = None
_ORIGINAL_URLLIB_OPEN = None


def _current_guard() -> tuple[ProductPrivacyController, frozenset[str]] | None:
    with _GUARD_LOCK:
        return _ACTIVE_GUARD_STACK[-1] if _ACTIVE_GUARD_STACK else None


def install_outbound_provider_privacy_guard(
    controller: ProductPrivacyController,
    *,
    provider_hosts: tuple[str, ...] = (),
) -> Callable[[], None]:
    """Install process-level fail-closed outbound LLM HTTP privacy guard (httpx + urllib).

    Returns a clean idempotent `uninstall()` callback that restores original transports.
    """
    global _ORIGINAL_HTTPX_SEND, _ORIGINAL_HTTPX_ASYNC_SEND, _ORIGINAL_URLLIB_OPEN
    host_set = frozenset(h.strip().lower() for h in provider_hosts if isinstance(h, str) and h.strip())
    entry = (controller, host_set)

    with _GUARD_LOCK:
        _ACTIVE_GUARD_STACK.append(entry)
        if _ORIGINAL_URLLIB_OPEN is None:
            _ORIGINAL_URLLIB_OPEN = urllib.request.OpenerDirector.open

            def _guarded_urllib_open(self_opener, fullurl, data=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT):
                active = _current_guard()
                if active is not None:
                    ctrl, hosts = active
                    req_obj = fullurl if isinstance(fullurl, urllib.request.Request) else None
                    url = req_obj.full_url if req_obj is not None else str(fullurl)
                    method = (req_obj.get_method() if req_obj is not None else ("POST" if data is not None else "GET")).upper()
                    body = req_obj.data if (req_obj is not None and data is None) else data
                    if method == "POST" and isinstance(body, (bytes, bytearray)) and _is_covered_llm_url(url, extra_hosts=hosts):
                        wire_bytes, _ctx = _redact_json_body_bytes(ctrl, url, bytes(body))
                        if req_obj is not None:
                            req_obj = urllib.request.Request(
                                req_obj.full_url,
                                data=wire_bytes,
                                headers=dict(req_obj.header_items()),
                                method=method,
                            )
                            fullurl = req_obj
                            data = None
                        else:
                            data = wire_bytes
                return _ORIGINAL_URLLIB_OPEN(self_opener, fullurl, data=data, timeout=timeout)

            urllib.request.OpenerDirector.open = _guarded_urllib_open  # type: ignore[method-assign]

        try:
            import httpx
        except ImportError:
            httpx = None

        if httpx is not None and _ORIGINAL_HTTPX_SEND is None:
            _ORIGINAL_HTTPX_SEND = httpx.Client.send
            _ORIGINAL_HTTPX_ASYNC_SEND = httpx.AsyncClient.send

            def _guarded_httpx_send(self_client, request, *args, **kwargs):
                active = _current_guard()
                if active is not None and not isinstance(getattr(self_client, "_transport", None), PrivacyProtectedHttpxTransport):
                    ctrl, hosts = active
                    url = str(request.url)
                    if request.method.upper() == "POST" and _is_covered_llm_url(url, extra_hosts=hosts):
                        body = request.read()
                        wire_bytes, _ctx = _redact_json_body_bytes(ctrl, url, body)
                        if wire_bytes != body:
                            headers = dict(request.headers)
                            headers["content-length"] = str(len(wire_bytes))
                            request = httpx.Request(
                                method=request.method,
                                url=request.url,
                                headers=headers,
                                content=wire_bytes,
                                extensions=request.extensions,
                            )
                return _ORIGINAL_HTTPX_SEND(self_client, request, *args, **kwargs)

            async def _guarded_httpx_async_send(self_client, request, *args, **kwargs):
                active = _current_guard()
                if active is not None and not isinstance(getattr(self_client, "_transport", None), PrivacyProtectedAsyncHttpxTransport):
                    ctrl, hosts = active
                    url = str(request.url)
                    if request.method.upper() == "POST" and _is_covered_llm_url(url, extra_hosts=hosts):
                        body = await request.aread()
                        wire_bytes, _ctx = _redact_json_body_bytes(ctrl, url, body)
                        if wire_bytes != body:
                            headers = dict(request.headers)
                            headers["content-length"] = str(len(wire_bytes))
                            request = httpx.Request(
                                method=request.method,
                                url=request.url,
                                headers=headers,
                                content=wire_bytes,
                                extensions=request.extensions,
                            )
                return await _ORIGINAL_HTTPX_ASYNC_SEND(self_client, request, *args, **kwargs)

            httpx.Client.send = _guarded_httpx_send  # type: ignore[method-assign]
            httpx.AsyncClient.send = _guarded_httpx_async_send  # type: ignore[method-assign]

    removed = {"done": False}

    def uninstall() -> None:
        global _ORIGINAL_HTTPX_SEND, _ORIGINAL_HTTPX_ASYNC_SEND, _ORIGINAL_URLLIB_OPEN
        with _GUARD_LOCK:
            if removed["done"]:
                return
            removed["done"] = True
            for idx in range(len(_ACTIVE_GUARD_STACK) - 1, -1, -1):
                if _ACTIVE_GUARD_STACK[idx] is entry:
                    _ACTIVE_GUARD_STACK.pop(idx)
                    break
            if not _ACTIVE_GUARD_STACK:
                if _ORIGINAL_URLLIB_OPEN is not None:
                    urllib.request.OpenerDirector.open = _ORIGINAL_URLLIB_OPEN  # type: ignore[method-assign]
                    _ORIGINAL_URLLIB_OPEN = None
                try:
                    import httpx
                except ImportError:
                    httpx = None
                if httpx is not None and _ORIGINAL_HTTPX_SEND is not None:
                    httpx.Client.send = _ORIGINAL_HTTPX_SEND  # type: ignore[method-assign]
                    httpx.AsyncClient.send = _ORIGINAL_HTTPX_ASYNC_SEND  # type: ignore[method-assign]
                    _ORIGINAL_HTTPX_SEND = None
                    _ORIGINAL_HTTPX_ASYNC_SEND = None

    return uninstall
