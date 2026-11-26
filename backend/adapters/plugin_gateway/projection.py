"""Capability/v1 Result Projection, mimi-ui/1 Bounded Event Stream, & Schema Validation (V17P-W06).

Responsibilities:
- Strict JSON Schema validation of invocation arguments BEFORE transport (`E_BAD_MANIFEST`).
- Projects plugin outputs and errors onto frozen W02 `PluginInvocationResult` and
  `adapters.capability_contracts.models.CapabilityResult` (`capability/v1`), separating
  `transport_ok` from task `status` and redacting all secret literals/fields.
- Maintains a thread-safe, bounded, cursor-addressable `mimi-ui/1` event stream (`PluginUiEvent`),
  stripping hidden reasoning keys and secrets automatically.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
import math
import re
import threading
from typing import Any

from adapters.capability_contracts.models import PROTOCOL_VERSION as CAPABILITY_PROTOCOL_VERSION
from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    MIMI_UI_CONTRACT,
    PluginContractError,
    PluginInvocationResult,
    PluginUiEvent,
    make_error_envelope,
    redact_secrets,
    sanitize_error_message,
)
from adapters.plugin_gateway.contracts.errors import check_json_value


def _matches_json_type(value: Any, expected_type: str) -> bool:
    if expected_type == "null":
        return value is None
    if expected_type == "boolean":
        return type(value) is bool
    if expected_type == "integer":
        return type(value) is int
    if expected_type == "number":
        return (type(value) in (int, float)) and math.isfinite(value)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "array":
        return isinstance(value, (list, tuple))
    if expected_type == "object":
        return isinstance(value, Mapping)
    return False


def validate_arguments_against_schema(
    arguments: Any,
    schema: Mapping[str, Any] | None,
    *,
    path: str = "$.arguments",
) -> None:
    """Fail-closed pure-stdlib JSON Schema validation for tool invocation arguments."""
    check_json_value(arguments, path, code="E_BAD_MANIFEST")
    if not isinstance(schema, Mapping) or not schema:
        if path == "$.arguments" and not isinstance(arguments, Mapping):
            raise PluginContractError("E_BAD_MANIFEST", "Tool arguments must be a JSON object", path=path)
        return

    schema_type = schema.get("type")
    if schema_type is not None:
        if isinstance(schema_type, str):
            allowed_types = (schema_type,)
        elif isinstance(schema_type, (list, tuple)):
            allowed_types = tuple(schema_type)
        else:
            allowed_types = ()
        if allowed_types and not any(_matches_json_type(arguments, t) for t in allowed_types):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Argument at {path} does not match schema type {schema_type!r}",
                path=path,
            )

    if "const" in schema:
        const_val = schema["const"]
        if type(arguments) is not type(const_val) or arguments != const_val:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Argument at {path} does not match required constant value",
                path=path,
            )

    if "enum" in schema and isinstance(schema["enum"], (list, tuple)):
        if not any(type(arguments) is type(opt) and arguments == opt for opt in schema["enum"]):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Argument at {path} is not in allowed enum values",
                path=path,
            )

    if isinstance(arguments, str):
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if type(min_len) is int and len(arguments) < min_len:
            raise PluginContractError("E_BAD_MANIFEST", f"String at {path} shorter than minLength={min_len}", path=path)
        if type(max_len) is int and len(arguments) > max_len:
            raise PluginContractError("E_BAD_MANIFEST", f"String at {path} longer than maxLength={max_len}", path=path)
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, arguments) is None:
            raise PluginContractError("E_BAD_MANIFEST", f"String at {path} does not match pattern", path=path)

    if type(arguments) in (int, float):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) and arguments < minimum:
            raise PluginContractError("E_BAD_MANIFEST", f"Number at {path} is less than minimum={minimum}", path=path)
        if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) and arguments > maximum:
            raise PluginContractError("E_BAD_MANIFEST", f"Number at {path} exceeds maximum={maximum}", path=path)

    if isinstance(arguments, (list, tuple)):
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if type(min_items) is int and len(arguments) < min_items:
            raise PluginContractError("E_BAD_MANIFEST", f"Array at {path} has fewer than {min_items} items", path=path)
        if type(max_items) is int and len(arguments) > max_items:
            raise PluginContractError("E_BAD_MANIFEST", f"Array at {path} has more than {max_items} items", path=path)
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for idx, item in enumerate(arguments):
                validate_arguments_against_schema(item, item_schema, path=f"{path}[{idx}]")

    if isinstance(arguments, Mapping):
        required = schema.get("required")
        if isinstance(required, (list, tuple)):
            for req_key in required:
                if req_key not in arguments:
                    raise PluginContractError(
                        "E_BAD_MANIFEST",
                        f"Missing required argument field {req_key!r}",
                        path=f"{path}.{req_key}",
                    )
        properties = schema.get("properties")
        props_map = properties if isinstance(properties, Mapping) else {}
        addl = schema.get("additionalProperties", True)
        for key, val in arguments.items():
            if key in props_map:
                if isinstance(props_map[key], Mapping):
                    validate_arguments_against_schema(val, props_map[key], path=f"{path}.{key}")
            elif addl is False:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Unexpected argument field {key!r} (additionalProperties=false)",
                    path=f"{path}.{key}",
                )
            elif isinstance(addl, Mapping):
                validate_arguments_against_schema(val, addl, path=f"{path}.{key}")


def error_code_to_capability_status(code: str) -> str:
    if code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED", "E_GRANT_DENIED", "E_GRANT_REVOKED"):
        return "needs_authorization"
    if code == "E_UNKNOWN_SIDE_EFFECT":
        return "unknown"
    if code in ("E_UNSUPPORTED", "E_NOT_INSTALLED", "E_OS_ISOLATION_UNAVAILABLE", "E_HEALTH_FAILED", "E_TRANSPORT_FAILURE"):
        return "unavailable"
    return "failed"


def error_code_to_activity_status(code: str) -> str:
    if code == "E_CANCELLED":
        return "cancelled"
    return error_code_to_capability_status(code)


def project_invocation_result(
    *,
    plugin_id: str,
    version: str,
    installation_id: str,
    generation: int,
    raw_provider_id: str,
    raw_server_id: str,
    raw_tool_name: str,
    raw_output: Any = None,
    transport_ok: bool = True,
    error: PluginContractError | Mapping[str, Any] | None = None,
    evidence_refs: tuple[Any, ...] | list[Any] = (),
    gaps: tuple[Any, ...] | list[Any] = (),
    usage_refs: tuple[Any, ...] | list[Any] = (),
    job_ref: str | None = None,
    sanitizer: Callable[[Any], Any] | None = None,
) -> PluginInvocationResult:
    """Normalize any provider/host response into a validated `PluginInvocationResult` (`capability/v1`)."""

    def _clean(val: Any) -> Any:
        cleaned = redact_secrets(val)
        if sanitizer is not None:
            cleaned = sanitizer(cleaned)
        return cleaned

    # Error path (pre-transport denial, transport failure, cancellation, unknown side effect, etc.)
    if error is not None:
        if isinstance(error, PluginContractError):
            err_env = error.to_dict()
        elif isinstance(error, Mapping):
            err_env = dict(error)
        else:
            err_env = make_error_envelope("E_TRANSPORT_FAILURE", sanitize_error_message(str(error)))
        err_env = _clean(err_env)
        cap_status = error_code_to_capability_status(str(err_env.get("code", "E_TRANSPORT_FAILURE")))
        res_gaps = list(gaps)
        if not res_gaps:
            res_gaps.append(err_env.get("message") or err_env.get("code") or "invocation_failed")
        return PluginInvocationResult(
            schema_version=CONTRACT_VERSION,
            capability_protocol=CAPABILITY_PROTOCOL_VERSION,
            plugin_id=plugin_id,
            version=version,
            installation_id=installation_id,
            generation=generation,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            raw_tool_name=raw_tool_name,
            status=cap_status,
            transport_ok=bool(transport_ok),
            data=_clean(raw_output) if raw_output is not None else None,
            evidence_refs=tuple(_clean(list(evidence_refs))),
            gaps=tuple(_clean(res_gaps)),
            usage_refs=tuple(_clean(list(usage_refs))),
            job_ref=job_ref,
            error=err_env,
        )

    # Already a Cordis/contract PluginInvocationResult-shaped mapping
    if (
        isinstance(raw_output, Mapping)
        and raw_output.get("schema_version") == CONTRACT_VERSION
        and raw_output.get("capability_protocol") == CAPABILITY_PROTOCOL_VERSION
        and "status" in raw_output
        and "transport_ok" in raw_output
    ):
        data = _clean(raw_output.get("data"))
        ev_refs = list(raw_output.get("evidence_refs") or evidence_refs)
        out_gaps = list(raw_output.get("gaps") or gaps)
        out_usage = list(raw_output.get("usage_refs") or usage_refs)
        out_job = raw_output.get("job_ref") if raw_output.get("job_ref") is not None else job_ref
        out_status = str(raw_output["status"])
        if out_status == "ok" and out_gaps:
            out_status = "partial"
        return PluginInvocationResult(
            schema_version=CONTRACT_VERSION,
            capability_protocol=CAPABILITY_PROTOCOL_VERSION,
            plugin_id=plugin_id,
            version=version,
            installation_id=installation_id,
            generation=generation,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            raw_tool_name=raw_tool_name,
            status=out_status,
            transport_ok=bool(raw_output.get("transport_ok", transport_ok)),
            data=data,
            evidence_refs=tuple(_clean(ev_refs)),
            gaps=tuple(_clean(out_gaps)),
            usage_refs=tuple(_clean(out_usage)),
            job_ref=out_job,
            error=_clean(raw_output["error"]) if raw_output.get("error") is not None else None,
        )

    # Standard MCP tools/call result shape: {content: [...], structuredContent?: ..., isError?: bool}
    if isinstance(raw_output, Mapping) and ("content" in raw_output or "isError" in raw_output or "structuredContent" in raw_output):
        is_error = bool(raw_output.get("isError", False))
        cleaned_output = _clean(dict(raw_output))
        if is_error:
            err_text = "MCP tool returned isError=true"
            content_list = cleaned_output.get("content")
            if isinstance(content_list, list) and content_list:
                first = content_list[0]
                if isinstance(first, Mapping) and isinstance(first.get("text"), str) and first["text"].strip():
                    err_text = sanitize_error_message(first["text"])
            err_env = make_error_envelope("E_HEALTH_FAILED", err_text)
            return PluginInvocationResult(
                schema_version=CONTRACT_VERSION,
                capability_protocol=CAPABILITY_PROTOCOL_VERSION,
                plugin_id=plugin_id,
                version=version,
                installation_id=installation_id,
                generation=generation,
                raw_provider_id=raw_provider_id,
                raw_server_id=raw_server_id,
                raw_tool_name=raw_tool_name,
                status="failed",
                transport_ok=bool(transport_ok),
                data=cleaned_output,
                evidence_refs=tuple(_clean(list(evidence_refs))),
                gaps=tuple(_clean(list(gaps) or [err_text])),
                usage_refs=tuple(_clean(list(usage_refs))),
                job_ref=job_ref,
                error=err_env,
            )
        status = "partial" if gaps else "ok"
        return PluginInvocationResult(
            schema_version=CONTRACT_VERSION,
            capability_protocol=CAPABILITY_PROTOCOL_VERSION,
            plugin_id=plugin_id,
            version=version,
            installation_id=installation_id,
            generation=generation,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            raw_tool_name=raw_tool_name,
            status=status,
            transport_ok=bool(transport_ok),
            data=cleaned_output,
            evidence_refs=tuple(_clean(list(evidence_refs))),
            gaps=tuple(_clean(list(gaps))),
            usage_refs=tuple(_clean(list(usage_refs))),
            job_ref=job_ref,
            error=None,
        )

    # Generic native / external adapter output
    cleaned_data = _clean(raw_output)
    status = "partial" if gaps else ("empty" if cleaned_data in (None, {}, []) else "ok")
    if status == "empty" and gaps:
        status = "partial"
    return PluginInvocationResult(
        schema_version=CONTRACT_VERSION,
        capability_protocol=CAPABILITY_PROTOCOL_VERSION,
        plugin_id=plugin_id,
        version=version,
        installation_id=installation_id,
        generation=generation,
        raw_provider_id=raw_provider_id,
        raw_server_id=raw_server_id,
        raw_tool_name=raw_tool_name,
        status=status,
        transport_ok=bool(transport_ok),
        data=cleaned_data if status != "empty" else None,
        evidence_refs=tuple(_clean(list(evidence_refs))),
        gaps=tuple(_clean(list(gaps))),
        usage_refs=tuple(_clean(list(usage_refs))),
        job_ref=job_ref,
        error=None,
    )


class PluginEventStream:
    """Bounded, thread-safe, cursor-addressable `mimi-ui/1` event buffer."""

    def __init__(
        self,
        *,
        max_events: int = 1000,
        sanitizer: Callable[[Any], Any] | None = None,
    ) -> None:
        if type(max_events) is not int or max_events < 1:
            raise PluginContractError("E_BAD_MANIFEST", "max_events must be an integer >= 1")
        self._max_events = max_events
        self._sanitizer = sanitizer
        self._lock = threading.RLock()
        self._seq = 0
        self._dropped_before = 0
        self._buffer: deque[dict[str, Any]] = deque(maxlen=max_events)

    def emit(
        self,
        *,
        event_type: str,
        session_id: str,
        run_id: str,
        activity_id: str,
        plugin_id: str,
        version: str,
        tool_name: str,
        generation: int,
        status: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_payload = dict(payload or {})
        if self._sanitizer is not None:
            raw_payload = self._sanitizer(raw_payload)
        with self._lock:
            self._seq += 1
            seq = self._seq
            event = PluginUiEvent(
                contract=MIMI_UI_CONTRACT,
                type=event_type,
                session_id=session_id,
                run_id=run_id,
                activity_id=activity_id,
                plugin_id=plugin_id,
                version=version,
                tool_name=tool_name,
                generation=generation,
                status=status,
                payload=raw_payload,
                seq=seq,
            )
            frame = event.to_mimi_ui_frame()
            if len(self._buffer) == self._max_events:
                evicted = self._buffer[0]
                self._dropped_before = max(self._dropped_before, int(evicted.get("seq", 0)))
            self._buffer.append(frame)
            return frame

    def read(
        self,
        *,
        cursor: int = 0,
        session_id: str | None = None,
        run_id: str | None = None,
        plugin_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        safe_cursor = max(0, int(cursor))
        safe_limit = max(1, min(int(limit), self._max_events))
        with self._lock:
            snapshot = list(self._buffer)
            latest_seq = self._seq
            dropped_before = self._dropped_before

        matched: list[dict[str, Any]] = []
        for frame in snapshot:
            if int(frame.get("seq", 0)) <= safe_cursor:
                continue
            if session_id is not None and frame.get("session_id") != session_id:
                continue
            if run_id is not None and frame.get("run_id") != run_id:
                continue
            if plugin_id is not None and frame.get("plugin_id") != plugin_id:
                continue
            matched.append(frame)

        has_more = len(matched) > safe_limit
        page = matched[:safe_limit]
        next_cursor = int(page[-1]["seq"]) if page else max(safe_cursor, latest_seq if not (session_id or run_id or plugin_id) else safe_cursor)
        return {
            "contract": MIMI_UI_CONTRACT,
            "cursor": next_cursor,
            "latest_seq": latest_seq,
            "dropped_before": dropped_before,
            "has_more": has_more,
            "events": page,
        }
