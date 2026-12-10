"""SEAM-01 Mimi Privacy Placeholder Gateway & Streaming Restoration."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import copy
from dataclasses import dataclass, field
import json
import re
from threading import RLock
from typing import Any, Callable

import asyncio
import hashlib
import os
from pathlib import Path
from typing import Sequence

from .adapters import DEFAULT_REGEX_PATTERNS, build_detector
from .gateway import Gateway, Hit, PREFIX, PrivacyRefusal, SECRET_LABELS, Scope, TOKEN, Vault, _unique_pairs
from .persistent_vault import PersistentVault

try:
    from deploy.mimi_cli.chat_cli import RedactionContext as _BaseRedactionContext
except Exception:  # pragma: no cover - standalone fallback when deploy.mimi_cli is absent
    @dataclass
    class _BaseRedactionContext:  # type: ignore[no-redef]
        principal: str
        profile: str
        account: str
        lineage: str
        auth_generation: str
        placeholders: dict = field(default_factory=dict)


GATEWAY_COVERAGE: dict[str, Any] = {
    "scope": "mimi_harness_boundaries",
    "covered_paths": (
        "primary_llm_requests",
        "auxiliary_llm_requests",
        "retries",
        "provider_switches",
        "memory_context_injection",
        "search_context_injection",
        "mcp_tool_inputs_and_results",
        "sse_streaming_restore",
    ),
    "excluded_paths": (
        "external_oar_internal_reasoning",
        "global_device_proxy",
        "os_level_network_interception",
    ),
    "claims": {
        "global_proxy": False,
        "full_device_protection": False,
        "zero_access_inference": False,
        "oar_internal_reasoning": False,
    },
    "fail_closed": True,
}

_SAFE_PASSTHROUGH_KEYS = frozenset({
    "model",
    "stream",
    "temperature",
    "top_p",
    "max_tokens",
    "max_completion_tokens",
    "n",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    "parallel_tool_calls",
    "stream_options",
    "subsystem",
    "task",
    "timeout",
    "max_tool_rounds",
})

SUPPORTED_PRIVACY_TRANSPORTS = frozenset({
    "http_json",
    "openai_chat_completions",
    "openai_responses",
    "codex_responses",
    "anthropic_messages",
    "auxiliary_json",
})

_FORBIDDEN_WHOLE_DECRYPT_FIELDS = frozenset({
    "shell",
    "command",
    "cmd",
    "script",
    "code",
    "eval",
    "sql",
    "raw_json",
    "raw_body",
})

_BINARY_ATTACHMENT_KEYS = frozenset({
    "bytes",
    "raw_bytes",
    "binary",
    "image_url",
    "input_image",
    "audio",
    "input_audio",
    "file_bytes",
})

_SECRET_AUDIT_PATTERNS = tuple(
    re.compile(DEFAULT_REGEX_PATTERNS[lbl])
    for lbl in ("API_KEY", "SECRET", "PRIVATE_KEY", "JWT", "BEARER_TOKEN")
    if lbl in DEFAULT_REGEX_PATTERNS
)

_MAX_MIMI_TOKEN_LEN = len(PREFIX) + 32 + 1 + 32 + 2  # <<MIMIPII_ + LABEL(32) + : + hex(32) + >> = 77
_PARTIAL_AFTER_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}(?::[a-f0-9]{0,32}>?)?$")


def _run_async(coro):
    """Run an async gateway coroutine cleanly from sync or active-loop callers."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_generation(raw: Any) -> int:
    if type(raw) is int:
        gen = raw
    elif isinstance(raw, str) and raw.isdigit():
        gen = int(raw)
    else:
        raise PrivacyRefusal("invalid host scope")
    if gen < 0:
        raise PrivacyRefusal("invalid host scope")
    return gen


def _contains_prefix(value: Any) -> bool:
    if isinstance(value, str):
        return PREFIX in value
    if isinstance(value, list):
        return any(_contains_prefix(item) for item in value)
    if isinstance(value, dict):
        return any(_contains_prefix(k) or _contains_prefix(v) for k, v in value.items())
    return False


@dataclass
class GatewayRedactionContext(_BaseRedactionContext):
    """SEAM-01 RedactionContext carrying gateway coverage metadata and internal scope binding."""

    gateway_coverage: dict = field(default_factory=lambda: copy.deepcopy(GATEWAY_COVERAGE))
    _scope_key: tuple[str, str, str] = field(default=("", "", ""), repr=False)
    _generation: int = field(default=0, repr=False)
    _stream_restorer: Any = field(default=None, repr=False)


class _PersistentVaultProxy:
    """Vault-compatible adapter backed by encrypted PersistentVault (PG07)."""

    def __init__(
        self,
        store: PersistentVault,
        principal: str,
        profile: str,
        account: str,
        *,
        ttl_seconds: float | None = None,
    ):
        self._store = store
        self._principal = principal
        self._profile = profile
        self._account = account
        self._ttl_seconds = ttl_seconds
        self._closed = False
        self._active_lineage = "session"
        self._active_generation = 0

    def bind_context(self, lineage: str, generation: int) -> None:
        self._active_lineage = lineage
        self._active_generation = generation

    def _check(self, scope: Scope) -> None:
        if self._closed or (scope.principal, scope.profile, scope.account) != (
            self._principal,
            self._profile,
            self._account,
        ):
            raise PrivacyRefusal("inactive or mismatched scope")
        self._store.check_scope(
            self._principal,
            self._profile,
            self._account,
            generation=self._active_generation,
        )

    def close(self) -> None:
        self._closed = True
        self._store.revoke(self._principal, self._profile, self._account, min_generation=None)

    def issue(self, scope: Scope, label: str, value: str) -> str:
        self._check(scope)
        return self._store.issue(
            self._principal,
            self._profile,
            self._account,
            label=label,
            value=value,
            lineage=self._active_lineage,
            generation=self._active_generation,
            ttl_seconds=self._ttl_seconds,
        )

    def resolve(self, scope: Scope, token: str, allow: Callable[[str, str], bool]) -> str:
        self._check(scope)
        return self._store.resolve(
            self._principal,
            self._profile,
            self._account,
            token=token,
            generation=self._active_generation,
            allow=allow,
            lineage=self._active_lineage,
            require_lineage=False,
        )

    def has_token(self, scope: Scope, token: str) -> bool:
        self._check(scope)
        return self._store.has_token(
            self._principal,
            self._profile,
            self._account,
            token=token,
            generation=self._active_generation,
        )

    def token_label(self, scope: Scope, token: str) -> str | None:
        self._check(scope)
        return self._store.token_label(
            self._principal,
            self._profile,
            self._account,
            token=token,
            generation=self._active_generation,
        )

    def active_items(self, generation: int) -> tuple[tuple[str, str], ...]:
        return self._store.active_items(
            self._principal,
            self._profile,
            self._account,
            generation=generation,
        )

    def active_values(self, generation: int) -> tuple[str, ...]:
        return self._store.active_values(
            self._principal,
            self._profile,
            self._account,
            generation=generation,
        )

    def revoke(self, min_generation: int | None = None) -> None:
        if min_generation is None:
            self._closed = True
        self._store.revoke(self._principal, self._profile, self._account, min_generation=min_generation)

    def delete(self) -> bool:
        self._closed = True
        return self._store.delete_scope(self._principal, self._profile, self._account)


class _ScopedVaultState:
    """Thread-safe session vault tracking generation fencing and revocation."""

    def __init__(
        self,
        principal: str,
        profile: str,
        account: str,
        max_entries: int,
        *,
        persistent_vault: PersistentVault | None = None,
        ttl_seconds: float | None = None,
    ):
        self.key = (principal, profile, account)
        self.vault_scope = Scope(principal, profile, account, "session", 0)
        self._persistent = persistent_vault
        if persistent_vault is not None:
            self.vault = _PersistentVaultProxy(
                persistent_vault,
                principal,
                profile,
                account,
                ttl_seconds=ttl_seconds,
            )
        else:
            self.vault = Vault(self.vault_scope, max_entries=max_entries)
        self.min_valid_generation = 0
        self.token_generations: dict[str, int] = {}
        self.revoked = False

    def bind(self, lineage: str, generation: int) -> None:
        if isinstance(self.vault, _PersistentVaultProxy):
            self.vault.bind_context(lineage, generation)

    def check_generation(self, generation: int) -> None:
        if self.revoked or self.vault._closed or generation < self.min_valid_generation:
            raise PrivacyRefusal("inactive or revoked scope")
        if isinstance(self.vault, _PersistentVaultProxy):
            self.vault.bind_context(self.vault._active_lineage, generation)
            self.vault._store.check_scope(*self.key, generation=generation)

    def is_known_token(self, token: str, generation: int) -> bool:
        self.check_generation(generation)
        if isinstance(self.vault, _PersistentVaultProxy):
            return self.vault.has_token(self.vault_scope, token)
        if not self.vault.has_token(self.vault_scope, token):
            return False
        issued_gen = self.token_generations.get(token)
        if issued_gen is None or issued_gen < self.min_valid_generation:
            return False
        return True

    def record_token(self, token: str, generation: int) -> None:
        self.token_generations.setdefault(token, generation)

    def active_items(self, generation: int) -> tuple[tuple[str, str], ...]:
        self.check_generation(generation)
        if isinstance(self.vault, _PersistentVaultProxy):
            return self.vault.active_items(generation)
        with self.vault._lock:
            return tuple((entry.label, entry.value) for entry in self.vault._entries.values())

    def active_values(self, generation: int) -> tuple[str, ...]:
        self.check_generation(generation)
        if isinstance(self.vault, _PersistentVaultProxy):
            return self.vault.active_values(generation)
        with self.vault._lock:
            return tuple(self.vault._by_value.keys())

    def revoke(self, min_generation: int | None = None) -> None:
        if isinstance(self.vault, _PersistentVaultProxy):
            self.vault.revoke(min_generation)
        if min_generation is None:
            self.revoked = True
            self.vault.close()
            self.token_generations.clear()
        else:
            self.min_valid_generation = max(self.min_valid_generation, min_generation)
            stale = [tok for tok, g in self.token_generations.items() if g < self.min_valid_generation]
            for tok in stale:
                self.token_generations.pop(tok, None)

    def delete(self) -> bool:
        self.revoked = True
        self.token_generations.clear()
        if isinstance(self.vault, _PersistentVaultProxy):
            return self.vault.delete()
        self.vault.close()
        return True


class StreamingRestorer:
    """Chunk-boundary state machine for restoring placeholders across streamed text deltas.

    Holds back only trailing fragments that could form a valid `<<MIMIPII_...>>` token,
    emits safe literal text (including ordinary `<` / `<<` text once diverged) immediately,
    and fails closed on malformed, truncated, unauthorized, cancelled, or revoked tokens.
    """

    def __init__(self, resolve: Callable[[str], str], *, pre_check: Callable[[], None] | None = None):
        self._resolve = resolve
        self._pre_check = pre_check
        self._buffer = ""
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True
        self._buffer = ""

    def _ensure_active(self) -> None:
        if self._cancelled:
            raise PrivacyRefusal("stream cancelled")
        if self._pre_check is not None:
            self._pre_check()

    def _validate_tail(self, tail: str) -> None:
        if len(tail) > _MAX_MIMI_TOKEN_LEN:
            self._buffer = ""
            raise PrivacyRefusal("malformed placeholder")
        after = tail[len(PREFIX):]
        if after and not _PARTIAL_AFTER_PREFIX_RE.fullmatch(after):
            self._buffer = ""
            raise PrivacyRefusal("malformed placeholder")

    def feed(self, chunk: str) -> str:
        self._ensure_active()
        if not isinstance(chunk, str):
            raise PrivacyRefusal("invalid stream chunk")
        if not chunk:
            return ""
        self._buffer += chunk
        emitted: list[str] = []
        cursor = 0
        for match in TOKEN.finditer(self._buffer):
            before = self._buffer[cursor:match.start()]
            if PREFIX in before:
                self._buffer = ""
                raise PrivacyRefusal("malformed placeholder")
            emitted.append(before)
            self._ensure_active()
            emitted.append(self._resolve(match.group()))
            cursor = match.end()

        remaining = self._buffer[cursor:]
        idx = remaining.find(PREFIX)
        if idx != -1:
            emitted.append(remaining[:idx])
            tail = remaining[idx:]
            self._validate_tail(tail)
            self._buffer = tail
            return "".join(emitted)

        held = 0
        max_prefix = min(len(remaining), len(PREFIX) - 1)
        for size in range(max_prefix, 0, -1):
            if remaining.endswith(PREFIX[:size]):
                held = size
                break
        if held:
            emitted.append(remaining[:-held])
            self._buffer = remaining[-held:]
        else:
            emitted.append(remaining)
            self._buffer = ""
        return "".join(emitted)

    def flush(self) -> str:
        self._ensure_active()
        tail = self._buffer
        self._buffer = ""
        if not tail:
            return ""
        if PREFIX in tail or (len(tail) >= 3 and PREFIX.startswith(tail)) or TOKEN.search(tail):
            raise PrivacyRefusal("malformed placeholder")
        return tail


class SSEStreamRestorer:
    """SSE-aware streaming restorer for OpenAI delta chunks, mimi-ui/1 frames, and raw lines."""

    def __init__(self, restorer: StreamingRestorer):
        self._restorer = restorer

    def cancel(self) -> None:
        self._restorer.cancel()

    def flush(self) -> str:
        return self._restorer.flush()

    def feed_chunk(self, chunk: dict | str) -> dict | str:
        if isinstance(chunk, str):
            return self._restorer.feed(chunk)
        if not isinstance(chunk, dict):
            raise PrivacyRefusal("unsupported stream chunk")
        out = copy.deepcopy(chunk)

        # OpenAI Chat Completions streaming chunk: {"choices": [{"delta": {...}, "finish_reason": ...}]}
        if isinstance(out.get("choices"), list):
            for choice in out["choices"]:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta")
                if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                    delta["content"] = self._restorer.feed(delta["content"])
                # Never restore delta.tool_calls; tool arguments require explicit authority_check.
                if choice.get("finish_reason") is not None:
                    flushed = self._restorer.flush()
                    if flushed:
                        if isinstance(delta, dict):
                            delta["content"] = (delta.get("content") or "") + flushed
                        else:
                            choice["delta"] = {"content": flushed}
            return out

        # mimi-ui/1 event dict
        if out.get("contract") == "mimi-ui/1":
            ev_type = out.get("type")
            payload = out.get("payload")
            if ev_type == "text.delta" and isinstance(payload, dict) and isinstance(payload.get("delta"), str):
                payload["delta"] = self._restorer.feed(payload["delta"])
            elif ev_type == "turn.completed":
                flushed = self._restorer.flush()
                if flushed and isinstance(payload, dict):
                    payload["flushed_tail"] = flushed
            return out

        if isinstance(out.get("delta"), str):
            out["delta"] = self._restorer.feed(out["delta"])
            return out

        if isinstance(out.get("content"), str):
            out["content"] = self._restorer.feed(out["content"])
            return out

        return out

    def feed_sse_line(self, line: str) -> str:
        stripped = line.rstrip("\r\n")
        if not stripped.startswith("data:"):
            return line
        data_part = stripped[5:].lstrip()
        if data_part == "[DONE]":
            flushed = self._restorer.flush()
            if flushed:
                done_delta = json.dumps({"choices": [{"delta": {"content": flushed}, "finish_reason": None}]}, ensure_ascii=False)
                return f"data: {done_delta}\n\ndata: [DONE]\n\n"
            return line
        parsed = json.loads(data_part)
        restored = self.feed_chunk(parsed)
        return f"data: {json.dumps(restored, ensure_ascii=False)}\n"


class MimiPrivacyHook:
    """Concrete SEAM-01 privacy hook backed by Gateway, Vault, and piighost/Presidio detectors."""

    def __init__(
        self,
        *,
        detect: Callable | None = None,
        known: tuple[tuple[str, str], ...] = (),
        max_entries: int = 4096,
        display_allow: Callable[[str, str], bool] | None = None,
        tool_allow: Callable[[str, str, str], bool] | None = None,
        default_authority_check: Callable[[str, dict, Any], bool] | None = None,
        require_authority_for_restore: bool = True,
        persistent_vault: PersistentVault | None = None,
        vault_dir: Path | str | None = None,
        vault_master_key: bytes | None = None,
        default_ttl_seconds: float | None = None,
    ):
        if detect is None:
            try:
                detect = build_detector()
            except Exception as exc:
                raise PrivacyRefusal("privacy engine unavailable") from exc
        if not callable(detect):
            raise PrivacyRefusal("no detector configured")
        self._detect = detect
        self._known = tuple(known)
        self._max_entries = max_entries
        self._display_allow = display_allow or (lambda _token, _label: True)
        self._tool_allow = tool_allow or (lambda _tool, _token, _label: True)
        self._default_authority_check = default_authority_check
        self._require_authority_for_restore = require_authority_for_restore
        if persistent_vault is not None:
            self._persistent_vault: PersistentVault | None = persistent_vault
        elif vault_dir is not None:
            self._persistent_vault = PersistentVault(
                vault_dir,
                master_key=vault_master_key,
                max_entries=max_entries,
            )
        else:
            env_dir = os.environ.get("MIMI_PRIVACY_VAULT_DIR", "").strip()
            self._persistent_vault = (
                PersistentVault(env_dir, master_key=vault_master_key, max_entries=max_entries)
                if env_dir
                else None
            )
        self._default_ttl_seconds = default_ttl_seconds
        self._vaults: dict[tuple[str, str, str], _ScopedVaultState] = {}
        self._lock = RLock()

    @property
    def gateway_coverage(self) -> dict[str, Any]:
        return copy.deepcopy(GATEWAY_COVERAGE)

    def _get_or_create_state(self, scope: dict) -> tuple[_ScopedVaultState, int]:
        if not isinstance(scope, dict):
            raise PrivacyRefusal("invalid host scope")
        principal = scope.get("principal")
        profile = scope.get("profile")
        account = scope.get("account")
        lineage = scope.get("lineage")
        if not all(isinstance(v, str) and v for v in (principal, profile, account, lineage)):
            raise PrivacyRefusal("invalid host scope")
        generation = _parse_generation(scope.get("auth_generation"))
        key = (principal, profile, account)
        with self._lock:
            state = self._vaults.get(key)
            if state is None:
                state = _ScopedVaultState(
                    principal,
                    profile,
                    account,
                    self._max_entries,
                    persistent_vault=self._persistent_vault,
                    ttl_seconds=self._default_ttl_seconds,
                )
                self._vaults[key] = state
            state.bind(lineage, generation)
            state.check_generation(generation)
            return state, generation

    def _state_for_ctx(self, ctx: Any) -> _ScopedVaultState:
        if not isinstance(ctx, GatewayRedactionContext):
            raise PrivacyRefusal("invalid redaction context")
        with self._lock:
            state = self._vaults.get(ctx._scope_key)
            if state is None:
                if self._persistent_vault is not None and len(ctx._scope_key) == 3 and all(ctx._scope_key):
                    principal, profile, account = ctx._scope_key
                    state = _ScopedVaultState(
                        principal,
                        profile,
                        account,
                        self._max_entries,
                        persistent_vault=self._persistent_vault,
                        ttl_seconds=self._default_ttl_seconds,
                    )
                    self._vaults[ctx._scope_key] = state
                else:
                    raise PrivacyRefusal("inactive or mismatched scope")
            state.bind(ctx.lineage or "session", ctx._generation)
            state.check_generation(ctx._generation)
            return state

    def rebind_context(
        self,
        scope: dict,
        *,
        placeholders: dict[str, str] | None = None,
    ) -> GatewayRedactionContext:
        """Re-hydrate a GatewayRedactionContext in a new worker/restart against PersistentVault."""
        state, generation = self._get_or_create_state(scope)
        return GatewayRedactionContext(
            principal=scope["principal"],
            profile=scope["profile"],
            account=scope["account"],
            lineage=scope["lineage"],
            auth_generation=str(generation),
            placeholders=dict(placeholders or {}),
            gateway_coverage=copy.deepcopy(GATEWAY_COVERAGE),
            _scope_key=state.key,
            _generation=generation,
        )

    def revoke(
        self,
        *,
        principal: str,
        profile: str,
        account: str,
        min_generation: int | None = None,
    ) -> None:
        key = (principal, profile, account)
        with self._lock:
            state = self._vaults.get(key)
            if state is not None:
                state.revoke(min_generation)
            elif self._persistent_vault is not None:
                self._persistent_vault.revoke(principal, profile, account, min_generation=min_generation)

    def delete_scope(
        self,
        *,
        principal: str,
        profile: str,
        account: str,
    ) -> bool:
        key = (principal, profile, account)
        with self._lock:
            state = self._vaults.pop(key, None)
            if state is not None:
                return state.delete()
            if self._persistent_vault is not None:
                return self._persistent_vault.delete_scope(principal, profile, account)
            return False

    def _make_gateway(self, state: _ScopedVaultState, generation: int | None = None) -> Gateway:
        known_items = list(self._known)
        seen_vals = {val for _lbl, val in known_items}
        if generation is not None:
            for lbl, val in sorted(state.active_items(generation), key=lambda item: len(item[1]), reverse=True):
                if val and val not in seen_vals:
                    known_items.append((lbl, val))
                    seen_vals.add(val)
        return Gateway(state.vault, self._detect, tuple(known_items))

    async def _mask_string(
        self,
        gw: Gateway,
        state: _ScopedVaultState,
        generation: int,
        text: str,
        seen_tokens: dict[str, str],
    ) -> str:
        masked = await gw.mask_text_idempotent(
            state.vault_scope,
            text,
            lambda tok: state.is_known_token(tok, generation),
        )
        for match in TOKEN.finditer(masked):
            tok = match.group()
            state.record_token(tok, generation)
            label = state.vault.token_label(state.vault_scope, tok)
            if label is not None:
                seen_tokens[tok] = label
        return masked

    async def _mask_json_value(
        self,
        gw: Gateway,
        state: _ScopedVaultState,
        generation: int,
        value: Any,
        seen_tokens: dict[str, str],
    ) -> Any:
        if isinstance(value, str):
            return await self._mask_string(gw, state, generation, value, seen_tokens)
        if value is None or type(value) is bool:
            return value
        if type(value) in (int, float):
            if await self._mask_string(gw, state, generation, str(value), seen_tokens) != str(value):
                raise PrivacyRefusal("sensitive numeric field needs a typed adapter")
            return value
        if isinstance(value, list):
            return [await self._mask_json_value(gw, state, generation, item, seen_tokens) for item in value]
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if not isinstance(k, str) or await self._mask_string(gw, state, generation, k, seen_tokens) != k:
                    raise PrivacyRefusal("sensitive or invalid structural key")
                out[k] = await self._mask_json_value(gw, state, generation, v, seen_tokens)
            return out
        raise PrivacyRefusal("unsupported content")

    async def _mask_tool_definition(
        self,
        gw: Gateway,
        state: _ScopedVaultState,
        generation: int,
        tool_def: Any,
        seen_tokens: dict[str, str],
    ) -> Any:
        if not isinstance(tool_def, dict):
            raise PrivacyRefusal("unsupported tool definition")
        out = copy.deepcopy(tool_def)
        fn = out.get("function") if isinstance(out.get("function"), dict) else out
        name = fn.get("name")
        if isinstance(name, str):
            if await self._mask_string(gw, state, generation, name, seen_tokens) != name:
                raise PrivacyRefusal("sensitive tool identifier")
        if isinstance(fn.get("description"), str):
            fn["description"] = await self._mask_string(gw, state, generation, fn["description"], seen_tokens)
        if "parameters" in fn and fn["parameters"] is not None:
            fn["parameters"] = await self._mask_schema_node(gw, state, generation, fn["parameters"], seen_tokens)
        return out

    async def _mask_schema_node(
        self,
        gw: Gateway,
        state: _ScopedVaultState,
        generation: int,
        node: Any,
        seen_tokens: dict[str, str],
    ) -> Any:
        if isinstance(node, str):
            return await self._mask_string(gw, state, generation, node, seen_tokens)
        if node is None or type(node) in (bool, int, float):
            return node
        if isinstance(node, list):
            return [await self._mask_schema_node(gw, state, generation, item, seen_tokens) for item in node]
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if not isinstance(k, str):
                    raise PrivacyRefusal("invalid schema key")
                if k == "properties" and isinstance(v, dict):
                    props = {}
                    for prop_name, prop_schema in v.items():
                        if not isinstance(prop_name, str) or PREFIX in prop_name:
                            raise PrivacyRefusal("invalid schema property name")
                        props[prop_name] = await self._mask_schema_node(gw, state, generation, prop_schema, seen_tokens)
                    out[k] = props
                elif k == "required" and isinstance(v, list):
                    out[k] = list(v)
                else:
                    out[k] = await self._mask_schema_node(gw, state, generation, v, seen_tokens)
            return out
        raise PrivacyRefusal("unsupported schema content")

    async def _mask_message_row(
        self,
        gw: Gateway,
        state: _ScopedVaultState,
        generation: int,
        row: Any,
        seen_tokens: dict[str, str],
    ) -> dict:
        if not isinstance(row, dict) or row.get("role") not in {"system", "developer", "user", "assistant", "tool"}:
            raise PrivacyRefusal("unsupported message envelope")
        allowed_keys = {"role", "content", "tool_calls", "tool_call_id", "name"}
        if set(row) - allowed_keys:
            raise PrivacyRefusal("unsupported message envelope")
        out = dict(row)
        for key in ("name", "tool_call_id"):
            if key in row:
                val = row[key]
                if not isinstance(val, str) or await self._mask_string(gw, state, generation, val, seen_tokens) != val:
                    raise PrivacyRefusal("sensitive structural identifier")
        if "content" in row and row["content"] is not None:
            content = row["content"]
            if isinstance(content, str):
                out["content"] = await self._mask_string(gw, state, generation, content, seen_tokens)
            elif isinstance(content, list):
                masked_parts = []
                for part in content:
                    if not isinstance(part, dict) or part.get("type") not in ("text", "input_text", "output_text") or not isinstance(part.get("text"), str):
                        raise PrivacyRefusal("non-text content not supported")
                    part_copy = dict(part)
                    part_copy["text"] = await self._mask_string(gw, state, generation, part["text"], seen_tokens)
                    masked_parts.append(part_copy)
                out["content"] = masked_parts
            else:
                raise PrivacyRefusal("non-text content not supported")
        if "tool_calls" in row and row["tool_calls"] is not None:
            calls = []
            for call in row["tool_calls"]:
                if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                    raise PrivacyRefusal("unsupported tool call envelope")
                call_type = call.get("type", "function")
                if call_type != "function":
                    raise PrivacyRefusal("unsupported tool call envelope")
                fn = call["function"]
                call_id = call.get("id", "")
                fn_name = fn.get("name", "")
                for item in (call_id, fn_name):
                    if not isinstance(item, str) or await self._mask_string(gw, state, generation, item, seen_tokens) != item:
                        raise PrivacyRefusal("sensitive tool identifier")
                raw_args = fn.get("arguments", "{}")
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args, object_pairs_hook=_unique_pairs) if raw_args.strip() else {}
                    except (ValueError, TypeError):
                        raise PrivacyRefusal("invalid tool JSON") from None
                elif isinstance(raw_args, dict):
                    args = raw_args
                else:
                    raise PrivacyRefusal("invalid tool JSON")
                if not isinstance(args, dict):
                    raise PrivacyRefusal("tool arguments must be an object")
                masked_args = await self._mask_json_value(gw, state, generation, args, seen_tokens)
                call_copy = copy.deepcopy(call)
                call_copy["function"]["arguments"] = json.dumps(masked_args, ensure_ascii=False, allow_nan=False)
                calls.append(call_copy)
            out["tool_calls"] = calls
        return out

    async def _redact_payload_async(
        self,
        state: _ScopedVaultState,
        generation: int,
        payload: dict,
        seen_tokens: dict[str, str],
    ) -> dict:
        if not isinstance(payload, dict):
            raise PrivacyRefusal("payload must be an object")
        gw = self._make_gateway(state, generation)
        redacted: dict[str, Any] = {}
        for key, value in payload.items():
            if not isinstance(key, str) or PREFIX in key:
                raise PrivacyRefusal("sensitive or invalid structural key")
            if key == "messages":
                if not isinstance(value, list):
                    raise PrivacyRefusal("messages must be a list")
                redacted["messages"] = [
                    await self._mask_message_row(gw, state, generation, row, seen_tokens) for row in value
                ]
            elif key == "tools":
                if not isinstance(value, list):
                    raise PrivacyRefusal("tools must be a list")
                redacted["tools"] = [
                    await self._mask_tool_definition(gw, state, generation, tool_def, seen_tokens) for tool_def in value
                ]
            elif key == "attachments":
                if not isinstance(value, list):
                    raise PrivacyRefusal("attachments must be a list")
                masked_attachments = []
                for item in value:
                    if isinstance(item, dict):
                        if any(bk in item for bk in _BINARY_ATTACHMENT_KEYS):
                            raise PrivacyRefusal("unconvertible binary or non-text attachment")
                        data_val = item.get("data")
                        if isinstance(data_val, str) and data_val.strip().lower().startswith("data:") and not (
                            isinstance(item.get("extracted_text"), str) or isinstance(item.get("text"), str)
                        ):
                            raise PrivacyRefusal("unconvertible binary or non-text attachment")
                    masked_attachments.append(
                        await self._mask_json_value(gw, state, generation, item, seen_tokens)
                    )
                redacted["attachments"] = masked_attachments
            elif key in _SAFE_PASSTHROUGH_KEYS:
                if _contains_prefix(value):
                    raise PrivacyRefusal("invalid or reserved input text")
                if isinstance(value, str):
                    # Verify no known secret or credential is smuggled via passthrough string fields.
                    if await self._mask_string(gw, state, generation, value, seen_tokens) != value and key == "model":
                        raise PrivacyRefusal("sensitive structural identifier")
                redacted[key] = copy.deepcopy(value)
            else:
                redacted[key] = await self._mask_json_value(gw, state, generation, value, seen_tokens)
        state.check_generation(generation)
        return redacted

    def audit_wire_bytes(self, wire_bytes: bytes, ctx: GatewayRedactionContext) -> None:
        """Verify serialized outbound JSON wire bytes contain zero vault plaintext or raw secrets."""
        if not isinstance(wire_bytes, (bytes, bytearray)):
            raise PrivacyRefusal("outbound wire payload must be bytes")
        try:
            wire_text = bytes(wire_bytes).decode("utf-8")
        except UnicodeDecodeError:
            raise PrivacyRefusal("outbound wire payload must be utf-8") from None
        state = self._state_for_ctx(ctx)
        with self._lock:
            state.check_generation(ctx._generation)
            for raw_secret in state.active_values(ctx._generation):
                if raw_secret and (raw_secret in wire_text or json.dumps(raw_secret)[1:-1] in wire_text):
                    raise PrivacyRefusal("outbound wire audit failed")
        for pat in _SECRET_AUDIT_PATTERNS:
            if pat.search(wire_text):
                raise PrivacyRefusal("outbound wire audit failed")

    def prepare_request(
        self,
        payload: dict,
        *,
        scope: dict,
        transport: str = "http_json",
    ) -> tuple[dict, bytes, GatewayRedactionContext]:
        """Redact, serialize, and audit final outbound JSON wire bytes; fail closed on unsupported transport."""
        if transport not in SUPPORTED_PRIVACY_TRANSPORTS:
            raise PrivacyRefusal("unsupported transport for privacy mode")
        redacted, ctx = self.redact_request(payload, scope=scope)
        try:
            wire_bytes = json.dumps(redacted, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError):
            raise PrivacyRefusal("unable to serialize redacted request") from None
        self.audit_wire_bytes(wire_bytes, ctx)
        return redacted, wire_bytes, ctx

    def redact_request(self, payload: dict, *, scope: dict) -> tuple[dict, GatewayRedactionContext]:
        """Redact a primary or auxiliary LLM payload before wire egress; fail closed on error."""
        state, generation = self._get_or_create_state(scope)
        seen_tokens: dict[str, str] = {}
        with self._lock:
            redacted = _run_async(self._redact_payload_async(state, generation, payload, seen_tokens))
        ctx = GatewayRedactionContext(
            principal=scope["principal"],
            profile=scope["profile"],
            account=scope["account"],
            lineage=scope["lineage"],
            auth_generation=str(scope["auth_generation"]),
            placeholders=seen_tokens,
            gateway_coverage=copy.deepcopy(GATEWAY_COVERAGE),
            _scope_key=state.key,
            _generation=generation,
        )
        return redacted, ctx

    def _resolve_display(self, state: _ScopedVaultState, generation: int, token: str, allow=None) -> str:
        with self._lock:
            state.check_generation(generation)
            if not state.is_known_token(token, generation):
                raise PrivacyRefusal("placeholder not authorized")
            policy = allow or self._display_allow
            return state.vault.resolve(state.vault_scope, token, policy)

    def _restore_text(self, state: _ScopedVaultState, generation: int, text: str, allow=None) -> str:
        with self._lock:
            state.check_generation(generation)
            if PREFIX in TOKEN.sub("", text):
                raise PrivacyRefusal("malformed placeholder")
            return TOKEN.sub(lambda m: self._resolve_display(state, generation, m.group(), allow), text)

    def create_stream_restorer(
        self,
        ctx: RedactionContext,
        *,
        allow: Callable[[str, str], bool] | None = None,
    ) -> StreamingRestorer:
        state = self._state_for_ctx(ctx)
        generation = ctx._generation
        return StreamingRestorer(
            lambda tok: self._resolve_display(state, generation, tok, allow),
            pre_check=lambda: state.check_generation(generation),
        )

    def create_sse_restorer(
        self,
        ctx: RedactionContext,
        *,
        allow: Callable[[str, str], bool] | None = None,
    ) -> SSEStreamRestorer:
        return SSEStreamRestorer(self.create_stream_restorer(ctx, allow=allow))

    def _get_or_create_sse_restorer(self, ctx: GatewayRedactionContext) -> SSEStreamRestorer:
        if ctx._stream_restorer is None:
            ctx._stream_restorer = self.create_sse_restorer(ctx)
        return ctx._stream_restorer

    def flush_response(self, ctx: RedactionContext) -> str:
        state = self._state_for_ctx(ctx)
        state.check_generation(ctx._generation)
        if ctx._stream_restorer is None:
            return ""
        return ctx._stream_restorer.flush()

    def restore_response(
        self,
        chunk_or_message: dict | str,
        ctx: RedactionContext,
        *,
        streaming: bool | None = None,
    ) -> dict | str:
        """Restore authorized display text in a message or SSE delta chunk; never restores tool_calls."""
        state = self._state_for_ctx(ctx)
        generation = ctx._generation

        if isinstance(chunk_or_message, str):
            if streaming:
                return self._get_or_create_sse_restorer(ctx).feed_chunk(chunk_or_message)
            return self._restore_text(state, generation, chunk_or_message)

        if not isinstance(chunk_or_message, dict):
            raise PrivacyRefusal("unsupported response content")

        out = copy.deepcopy(chunk_or_message)

        # OpenAI SSE delta chunk
        if isinstance(out.get("choices"), list):
            has_delta = any(isinstance(c, dict) and isinstance(c.get("delta"), dict) for c in out["choices"])
            if has_delta or streaming:
                return self._get_or_create_sse_restorer(ctx).feed_chunk(out)
            for choice in out["choices"]:
                if isinstance(choice, dict) and isinstance(choice.get("message"), dict):
                    msg = choice["message"]
                    if isinstance(msg.get("content"), str):
                        msg["content"] = self._restore_text(state, generation, msg["content"])
                    # Explicitly keep msg["tool_calls"] redacted.
            return out

        # mimi-ui/1 event dict
        if out.get("contract") == "mimi-ui/1":
            if streaming or (out.get("type") == "turn.completed" and ctx._stream_restorer is not None):
                return self._get_or_create_sse_restorer(ctx).feed_chunk(out)
            if out.get("type") == "text.delta" and isinstance(out.get("payload"), dict):
                delta = out["payload"].get("delta")
                if isinstance(delta, str):
                    out["payload"]["delta"] = self._restore_text(state, generation, delta)
            return out

        if streaming:
            return self._get_or_create_sse_restorer(ctx).feed_chunk(out)

        if isinstance(out.get("content"), str):
            out["content"] = self._restore_text(state, generation, out["content"])
        elif isinstance(out.get("delta"), str):
            out["delta"] = self._restore_text(state, generation, out["delta"])
        return out

    def _restore_json_for_tool(
        self,
        state: _ScopedVaultState,
        generation: int,
        tool_name: str,
        value: Any,
    ) -> Any:
        if isinstance(value, str):
            return self._restore_text(
                state,
                generation,
                value,
                allow=lambda tok, label: self._tool_allow(tool_name, tok, label) is True,
            )
        if value is None or type(value) in (bool, int, float):
            return value
        if isinstance(value, list):
            return [self._restore_json_for_tool(state, generation, tool_name, item) for item in value]
        if isinstance(value, dict):
            return {
                k: self._restore_json_for_tool(state, generation, tool_name, v)
                for k, v in value.items()
            }
        raise PrivacyRefusal("unsupported tool argument")

    def restore_authorized_tool_args(
        self,
        tool_name: str,
        args: dict,
        ctx: RedactionContext,
        authority_check,
        *,
        target_fields: Sequence[str] | None = None,
    ) -> dict:
        """Restore placeholders in targeted tool arguments ONLY when live authority_check approves."""
        if not isinstance(args, dict):
            raise PrivacyRefusal("tool arguments must be an object")
        args_copy = copy.deepcopy(args)
        allowed_fields = frozenset(target_fields) if target_fields is not None else None
        for key, value in args_copy.items():
            if not _contains_prefix(value):
                continue
            if allowed_fields is not None and key not in allowed_fields:
                raise PermissionError(f"tool_field_not_authorized:{tool_name}:{key}")
            if allowed_fields is None and isinstance(key, str) and key.lower() in _FORBIDDEN_WHOLE_DECRYPT_FIELDS:
                raise PermissionError(f"tool_whole_decrypt_forbidden:{tool_name}:{key}")
        checker = authority_check if authority_check is not None else self._default_authority_check
        if checker is not None:
            try:
                approved = checker(tool_name, args_copy, ctx)
            except PermissionError:
                raise
            except Exception as exc:
                raise PermissionError(f"tool_authority_error:{tool_name}") from exc
            if approved is not True:
                raise PermissionError(f"tool_authority_denied:{tool_name}")
        elif self._require_authority_for_restore and _contains_prefix(args_copy):
            raise PermissionError(f"tool_authority_required:{tool_name}")

        state = self._state_for_ctx(ctx)
        with self._lock:
            state.check_generation(ctx._generation)
            restored = self._restore_json_for_tool(state, ctx._generation, tool_name, args_copy)
            state.check_generation(ctx._generation)
            return restored


def build_seam01_hook(**kwargs) -> MimiPrivacyHook:
    """Convenience constructor for I0 wiring into StandaloneChatRuntime / Hermes."""
    return MimiPrivacyHook(**kwargs)
