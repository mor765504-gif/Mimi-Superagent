"""Unified Multi-Protocol Model Provider Client (Pure Python + httpx).

Supports:
- openai_responses / codex_responses
- openai_chat (also covers DeepSeek, MiniMax, MLX-LM server, Ollama OpenAI-compat, optional Magpie sidecar)
- anthropic_messages
- gemini_generate
- mlx_local (native local MLX OpenAI-compatible endpoint)

Reads connected providers & model_roles directly from frontend ProvidersStore SQLite
when configured, faithfully passes through reasoning.effort, and exposes
`on_wire_request(raw_before_redact, redacted_wire_body)` for Eval Runner capture.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence


@dataclass(frozen=True)
class ProviderRoute:
    provider_id: str
    protocol: str
    base_url: str
    model_id: str
    api_key: Optional[str] = None
    reasoning_effort: Optional[str] = None
    extra_headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderChunk:
    kind: str  # "text_delta" | "tool_call" | "usage" | "completed" | "interrupted" | "error"
    text: str = ""
    tool_call: Optional[dict[str, Any]] = None
    usage: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    finish_reason: Optional[str] = None


def load_role_route_from_providers_store(
    state_root: str | Path,
    role_id: str = "coordinator",
    *,
    override_provider: Optional[str] = None,
    override_model: Optional[str] = None,
    override_effort: Optional[str] = None,
) -> Optional[ProviderRoute]:
    """Read provider & model_roles directly from providers_env.sqlite3."""
    db_path = Path(state_root).expanduser() / "providers_env.sqlite3"
    if not db_path.is_file():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        role_row = conn.execute(
            "SELECT * FROM model_roles WHERE role_id = ?", (role_id,)
        ).fetchone()
        prov_id = override_provider or (role_row["provider_id"] if role_row else None)
        model_id = override_model or (role_row["model_id"] if role_row else None)
        effort = override_effort if override_effort is not None else (role_row["reasoning_effort"] if role_row else None)
        if not prov_id:
            return None
        prov_row = conn.execute(
            "SELECT * FROM connected_providers WHERE provider_id = ?", (prov_id,)
        ).fetchone()
        if prov_row is None:
            return None
        api_key: Optional[str] = None
        key_file = prov_row["key_file_path"]
        if key_file and Path(key_file).is_file():
            api_key = Path(key_file).read_text(encoding="utf-8").strip() or None
        return ProviderRoute(
            provider_id=prov_row["provider_id"],
            protocol=prov_row["protocol"],
            base_url=prov_row["base_url"].rstrip("/"),
            model_id=model_id or prov_row["default_model"],
            api_key=api_key,
            reasoning_effort=effort,
        )
    finally:
        conn.close()


def _decode_jwt_claims_nonsecret(token: str) -> dict[str, Any]:
    if not token or token.count(".") < 2:
        return {}
    try:
        payload_b64 = token.split(".")[1]
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        return decoded if isinstance(decoded, dict) else {}
    except Exception:
        return {}


def load_codex_oauth_route(
    *,
    model_id: str = "gpt-6.2-sol",
    reasoning_effort: Optional[str] = "medium",
    auth_path: Optional[str | Path] = None,
    base_url: str = "https://chatgpt.com/backend-api/codex/responses",
) -> Optional[ProviderRoute]:
    """Read local Codex CLI OAuth credentials in-memory without ever logging secrets."""
    if auth_path is not None:
        path = Path(auth_path).expanduser()
    elif os.environ.get("CODEX_HOME"):
        path = Path(os.environ["CODEX_HOME"]).expanduser() / "auth.json"
    else:
        path = Path.home() / ".codex" / "auth.json"
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    tokens = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else raw
    access_tok = tokens.get("access_token") if isinstance(tokens, dict) else None
    if not (isinstance(access_tok, str) and access_tok.strip()):
        api_key = raw.get("OPENAI_API_KEY")
        access_tok = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
    else:
        access_tok = access_tok.strip()
    if not access_tok:
        return None
    id_tok = tokens.get("id_token") if isinstance(tokens, dict) else None
    claims = _decode_jwt_claims_nonsecret(access_tok)
    id_claims = _decode_jwt_claims_nonsecret(id_tok or "")
    auth_claims = claims.get("https://api.openai.com/auth")
    if not isinstance(auth_claims, dict):
        auth_claims = id_claims.get("https://api.openai.com/auth")
    if not isinstance(auth_claims, dict):
        auth_claims = {}
    account_id = (
        (tokens.get("account_id") if isinstance(tokens, dict) else None)
        or auth_claims.get("chatgpt_account_id")
    )
    extra_headers: dict[str, str] = {"Accept": "text/event-stream"}
    if isinstance(account_id, str) and account_id.strip():
        extra_headers["chatgpt-account-id"] = account_id.strip()
    return ProviderRoute(
        provider_id="openai-codex",
        protocol="codex_responses",
        base_url=base_url.rstrip("/"),
        model_id=model_id,
        api_key=access_tok,
        reasoning_effort=reasoning_effort,
        extra_headers=extra_headers,
    )


def _to_responses_input_items(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Translate internal chat/tool history to OpenAI/Codex Responses `input` items."""
    items: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            text = str(m.get("content") or "")
            if text and text != "[tool_call]":
                items.append({"role": "assistant", "content": text})
            for idx, tc in enumerate(m.get("tool_calls") or ()):
                if not isinstance(tc, Mapping):
                    continue
                args = tc.get("arguments", {})
                args_str = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                items.append(
                    {
                        "type": "function_call",
                        "call_id": str(tc.get("call_id") or f"call_{idx}"),
                        "name": str(tc.get("name") or tc.get("tool_name") or ""),
                        "arguments": args_str,
                    }
                )
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": str(m.get("tool_call_id") or m.get("call_id") or ""),
                    "output": str(m.get("content") or ""),
                }
            )
        else:
            items.append({"role": str(role or "user"), "content": m.get("content", "")})
    return items


def build_wire_request(
    route: ProviderRoute,
    *,
    instructions: str,
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] = (),
    reasoning_effort: Optional[str] = None,
    stream: bool = True,
    max_output_tokens: Optional[int] = None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build protocol-exact (url, headers, json_body) for any supported provider."""
    proto = route.protocol
    effort = reasoning_effort if reasoning_effort is not None else route.reasoning_effort
    headers: dict[str, str] = {"Content-Type": "application/json", **dict(route.extra_headers)}

    if proto in ("openai_responses", "codex_responses"):
        url = route.base_url if route.base_url.endswith("/responses") else f"{route.base_url}/responses"
        if route.api_key:
            headers["Authorization"] = f"Bearer {route.api_key}"
        if proto == "codex_responses":
            headers.setdefault("Accept", "text/event-stream")
        body: dict[str, Any] = {
            "model": route.model_id,
            "instructions": instructions,
            "input": _to_responses_input_items(messages),
            "stream": stream,
        }
        if proto == "codex_responses":
            body["store"] = False
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
        if effort:
            body["reasoning"] = {"effort": effort}
        if max_output_tokens:
            body["max_output_tokens"] = max_output_tokens
        return url, headers, body

    if proto in ("openai_chat", "ollama_native", "mlx_local"):
        url = f"{route.base_url}/chat/completions"
        if route.api_key:
            headers["Authorization"] = f"Bearer {route.api_key}"
        chat_msgs = [{"role": "system", "content": instructions}, *[dict(m) for m in messages]]
        body = {
            "model": route.model_id,
            "messages": chat_msgs,
            "stream": stream,
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]
        if effort:
            body["reasoning_effort"] = effort
        if max_output_tokens:
            body["max_tokens"] = max_output_tokens
        return url, headers, body

    if proto == "anthropic_messages":
        url = f"{route.base_url}/messages"
        if route.api_key:
            headers["x-api-key"] = route.api_key
        headers.setdefault("anthropic-version", "2023-06-01")
        body = {
            "model": route.model_id,
            "system": instructions,
            "messages": [dict(m) for m in messages if m.get("role") != "system"],
            "max_tokens": max_output_tokens or 4096,
            "stream": stream,
        }
        if tools:
            body["tools"] = [
                {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
        if effort:
            budget_map = {"low": 1024, "medium": 4096, "high": 8192, "xhigh": 16384}
            body["thinking"] = {"type": "enabled", "budget_tokens": budget_map.get(effort, 4096)}
        return url, headers, body

    if proto == "gemini_generate":
        action = "streamGenerateContent?alt=sse" if stream else "generateContent"
        url = f"{route.base_url}/models/{route.model_id}:{action}"
        if route.api_key:
            headers["x-goog-api-key"] = route.api_key
        contents = [
            {
                "role": "model" if m.get("role") == "assistant" else "user",
                "parts": [{"text": str(m.get("content", ""))}],
            }
            for m in messages
            if m.get("role") != "system"
        ]
        body = {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": contents,
        }
        if max_output_tokens or effort:
            gen_cfg: dict[str, Any] = {}
            if max_output_tokens:
                gen_cfg["maxOutputTokens"] = max_output_tokens
            if effort:
                budget_map = {"low": 1024, "medium": 4096, "high": 8192, "xhigh": 16384}
                gen_cfg["thinkingConfig"] = {"thinkingBudget": budget_map.get(effort, 4096)}
            body["generationConfig"] = gen_cfg
        return url, headers, body

    raise ValueError(f"unsupported_provider_protocol:{proto}")


class UnifiedProviderClient:
    """Streams normalized ProviderChunks over httpx or an injectable mock transport."""

    def __init__(
        self,
        *,
        stream_transport: Optional[Callable[[ProviderRoute, dict[str, Any]], Iterator[ProviderChunk]]] = None,
        on_wire_request: Optional[Callable[[dict[str, Any], dict[str, Any]], None]] = None,
        timeout_seconds: float = 90.0,
    ) -> None:
        self._stream_transport = stream_transport
        self.on_wire_request = on_wire_request
        self.timeout_seconds = timeout_seconds

    def stream_turn(
        self,
        route: ProviderRoute,
        *,
        instructions: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] = (),
        reasoning_effort: Optional[str] = None,
        max_output_tokens: Optional[int] = None,
        raw_before_redact: Optional[dict[str, Any]] = None,
    ) -> Iterator[ProviderChunk]:
        url, headers, body = build_wire_request(
            route,
            instructions=instructions,
            messages=messages,
            tools=tools,
            reasoning_effort=reasoning_effort,
            stream=True,
            max_output_tokens=max_output_tokens,
        )
        if self.on_wire_request is not None:
            self.on_wire_request(raw_before_redact or {}, body)

        if self._stream_transport is not None:
            yield from self._stream_transport(route, body)
            return

        import httpx  # Lazy import so offline tests work even without httpx

        completed = False
        tool_buffers: dict[int, dict[str, Any]] = {}
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code >= 400:
                        err_text = resp.read().decode("utf-8", errors="replace")[:500]
                        yield ProviderChunk(kind="error", error=f"HTTP {resp.status_code}: {err_text}")
                        return
                    for raw_line in resp.iter_lines():
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            completed = True
                            break
                        try:
                            ev = json.loads(data_str)
                        except Exception:
                            continue
                        if not isinstance(ev, dict):
                            continue
                        # OpenAI / Codex Responses SSE
                        ev_type = str(ev.get("type") or "")
                        if ev_type == "response.output_text.delta" and isinstance(ev.get("delta"), str):
                            yield ProviderChunk(kind="text_delta", text=ev["delta"])
                        elif ev_type == "response.output_item.done" and isinstance(ev.get("item"), dict):
                            item = ev["item"]
                            if item.get("type") == "function_call":
                                raw_args = item.get("arguments") or "{}"
                                try:
                                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                                except Exception:
                                    parsed_args = {"_raw_arguments": raw_args}
                                yield ProviderChunk(
                                    kind="tool_call",
                                    tool_call={
                                        "call_id": str(item.get("call_id") or item.get("id") or f"call_{len(tool_buffers)}"),
                                        "tool_name": str(item.get("name") or ""),
                                        "arguments": parsed_args if isinstance(parsed_args, dict) else {},
                                    },
                                )
                        elif ev_type in ("response.failed", "error"):
                            err_obj = (ev.get("response") or {}).get("error") if isinstance(ev.get("response"), dict) else ev.get("error")
                            err_msg = (
                                err_obj.get("message")
                                if isinstance(err_obj, dict) and err_obj.get("message")
                                else str(err_obj or ev.get("message") or ev_type)
                            )
                            yield ProviderChunk(kind="error", error=str(err_msg))
                            return
                        elif ev_type in ("response.completed", "response.done"):
                            completed = True
                            usage = (ev.get("response") or {}).get("usage") if isinstance(ev.get("response"), dict) else None
                            if usage:
                                yield ProviderChunk(kind="usage", usage=usage)
                        # OpenAI Chat Completions SSE
                        elif "choices" in ev and isinstance(ev["choices"], list) and ev["choices"]:
                            choice = ev["choices"][0]
                            delta = choice.get("delta") or {}
                            if isinstance(delta.get("content"), str) and delta["content"]:
                                yield ProviderChunk(kind="text_delta", text=delta["content"])
                            for tc in delta.get("tool_calls") or []:
                                idx = int(tc.get("index", 0))
                                buf = tool_buffers.setdefault(idx, {"id": tc.get("id") or f"call_{idx}", "name": "", "arguments": ""})
                                if tc.get("id"):
                                    buf["id"] = tc["id"]
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    buf["name"] += fn["name"]
                                if fn.get("arguments"):
                                    buf["arguments"] += fn["arguments"]
                            if choice.get("finish_reason"):
                                completed = True
                        # Anthropic SSE
                        elif ev_type == "content_block_delta":
                            delta = ev.get("delta") or {}
                            if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                                yield ProviderChunk(kind="text_delta", text=delta["text"])
                        elif ev_type == "message_stop":
                            completed = True
                        # Gemini SSE
                        elif "candidates" in ev and isinstance(ev["candidates"], list) and ev["candidates"]:
                            cand = ev["candidates"][0]
                            parts = (cand.get("content") or {}).get("parts") or []
                            for part in parts:
                                if isinstance(part, dict) and isinstance(part.get("text"), str):
                                    yield ProviderChunk(kind="text_delta", text=part["text"])
                            if cand.get("finishReason"):
                                completed = True
        except Exception as exc:
            yield ProviderChunk(kind="interrupted", error=f"{type(exc).__name__}: {exc}")
            return

        for idx in sorted(tool_buffers.keys()):
            tb = tool_buffers[idx]
            try:
                parsed_args = json.loads(tb["arguments"]) if tb["arguments"] else {}
            except Exception:
                parsed_args = {"_raw_arguments": tb["arguments"]}
            yield ProviderChunk(
                kind="tool_call",
                tool_call={"call_id": tb["id"], "tool_name": tb["name"], "arguments": parsed_args},
            )

        if completed:
            yield ProviderChunk(kind="completed", finish_reason="stop")
        else:
            yield ProviderChunk(kind="interrupted", error="upstream_stream_ended_without_terminal_signal")
