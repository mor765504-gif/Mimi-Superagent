"""L1 Tool Registry and Effect/Egress-Gated ToolExecutor.

Enforces:
1. G09 mounted-only execution (discovery != authorization).
2. G01/G02 grants + writable-root boundary checks.
3. E0-E3 side-effect level gating with host-signed approval tokens.
4. G04 SQLite idempotency ledger (no blind retry on UNKNOWN).
5. Orthogonal EgressScope privacy gate: EXTERNAL_NETWORK tools NEVER auto-restore
   privacy placeholders (even when E0_READ_ONLY); whole-decrypt fields are forbidden.
"""
from __future__ import annotations

import re
import time
from typing import Any, Mapping, Optional

from .authority import (
    ApprovalRequiredError,
    ApprovalVerifier,
    AuthorityDeniedError,
    ExternalEgressPrivacyError,
    IdempotencyLedger,
    UnknownEffectStateError,
    UnmountedToolError,
    canonical_request_key,
    check_writable_roots,
)
from .contracts import (
    AuthorityContext,
    EffectLevel,
    EgressScope,
    EvidenceLevel,
    ToolCall,
    ToolDescriptor,
    ToolResult,
)

# Inherited from seam01.py: forbid whole-body/envelope decryption in tool args.
FORBIDDEN_WHOLE_DECRYPT_FIELDS: frozenset[str] = frozenset({
    "body",
    "raw_body",
    "payload",
    "raw_payload",
    "messages",
    "prompt",
    "raw_text",
    "content",
    "input",
    "instructions",
})

_PLACEHOLDER_RE = re.compile(r"<<MIMIPII_[A-Z0-9_]+:[0-9a-fA-F]+>>")


def _contains_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_PLACEHOLDER_RE.search(value))
    if isinstance(value, Mapping):
        return any(_contains_placeholder(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_placeholder(v) for v in value)
    return False


class ToolRegistry:
    """Explicitly mounted tools for a runtime session.

    Supports progressive disclosure (compact summaries vs on-demand full schema).
    """

    def __init__(self, tools: Optional[list[ToolDescriptor]] = None) -> None:
        self._tools: dict[str, ToolDescriptor] = {}
        for tool in tools or []:
            self.mount(tool)

    def mount(self, tool: ToolDescriptor) -> None:
        if not tool.name or not isinstance(tool.name, str):
            raise ValueError("tool_name_required")
        self._tools[tool.name] = tool

    def unmount(self, name: str) -> None:
        self._tools.pop(name, None)

    def is_mounted(self, name: str) -> bool:
        return name in self._tools

    def get(self, name: str) -> Optional[ToolDescriptor]:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools.keys()))

    def groups(self) -> frozenset[str]:
        return frozenset(t.group for t in self._tools.values())

    def has_group(self, group: str) -> bool:
        return any(t.group == group for t in self._tools.values())

    def descriptors(self) -> tuple[ToolDescriptor, ...]:
        return tuple(self._tools[k] for k in sorted(self._tools.keys()))

    def compact_catalog(self) -> list[dict[str, str]]:
        """Progressive disclosure summary (minimal tokens)."""
        return [
            {
                "name": t.name,
                "group": t.group,
                "effect": t.effect_level.value,
                "egress": t.egress_scope.value,
                "summary": t.summary,
            }
            for t in self.descriptors()
        ]

    def full_schemas(self, names: Optional[list[str]] = None) -> list[dict[str, Any]]:
        selected = [self._tools[n] for n in names if n in self._tools] if names is not None else list(self.descriptors())
        return [
            {
                "name": t.name,
                "description": t.summary,
                "parameters": dict(t.schema),
                "effect_level": t.effect_level.value,
                "egress_scope": t.egress_scope.value,
            }
            for t in selected
        ]


class ToolExecutor:
    """L1 deterministic tool execution gate."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        ledger: Optional[IdempotencyLedger] = None,
        approvals: Optional[ApprovalVerifier] = None,
        privacy_gateway: Any = None,
    ) -> None:
        self.registry = registry
        self.ledger = ledger or IdempotencyLedger(":memory:")
        self.approvals = approvals or ApprovalVerifier()
        self.privacy_gateway = privacy_gateway

    def _prepare_arguments_with_privacy_gate(
        self,
        tool: ToolDescriptor,
        arguments: dict[str, Any],
        authority: AuthorityContext,
        approval_token: Optional[str],
        request_key: str,
    ) -> dict[str, Any]:
        if not _contains_placeholder(arguments):
            return arguments

        if tool.egress_scope == EgressScope.EXTERNAL_NETWORK:
            # Strict orthogonal rule: EXTERNAL_NETWORK tools NEVER auto-restore
            # placeholders, even if effect_level is E0_READ_ONLY.
            if tool.name not in authority.external_demask_grants:
                raise ExternalEgressPrivacyError(
                    tool.name,
                    "EXTERNAL_NETWORK tools forbid privacy placeholder restoration without explicit external_demask_grant",
                )
            self.approvals.verify(
                approval_token,
                authority=authority,
                tool_name=tool.name,
                request_key=request_key,
                require_external_demask=True,
            )

        # Even when authorized (LOCAL_ONLY or explicitly approved EXTERNAL_NETWORK),
        # never allow whole-envelope decryption; restore only explicitly whitelisted fields.
        restored = dict(arguments)
        for field_name, val in arguments.items():
            if not _contains_placeholder(val):
                continue
            if field_name in FORBIDDEN_WHOLE_DECRYPT_FIELDS:
                raise ExternalEgressPrivacyError(
                    tool.name,
                    f"Field '{field_name}' is forbidden from whole-body placeholder decryption",
                )
            if field_name not in tool.allowed_demask_fields:
                raise ExternalEgressPrivacyError(
                    tool.name,
                    f"Field '{field_name}' is not whitelisted in allowed_demask_fields for '{tool.name}'",
                )
            if self.privacy_gateway is not None:
                restored[field_name] = self.privacy_gateway.restore_structured(
                    val,
                    authority=authority,
                    field_name=field_name,
                )
        return restored

    def execute(
        self,
        call: ToolCall,
        authority: AuthorityContext,
        *,
        approval_token: Optional[str] = None,
    ) -> ToolResult:
        started = time.monotonic()
        tool = self.registry.get(call.tool_name)
        if tool is None:
            raise UnmountedToolError(call.tool_name)

        # G01/G02 grants check
        missing_grants = tool.required_grants - authority.grants
        if missing_grants:
            raise AuthorityDeniedError(
                f"Missing required grants for tool '{tool.name}': {sorted(missing_grants)}",
                details={"tool_name": tool.name, "missing_grants": sorted(missing_grants)},
            )

        effective_token = approval_token if approval_token is not None else call.approval_token
        req_key = canonical_request_key(
            authority,
            tool.name,
            call.arguments,
            key_fields=tool.idempotency_key_fields,
            explicit_key=call.request_key,
        )

        # Writable root check BEFORE side effects
        check_writable_roots(call.arguments, tool.writable_path_fields, authority.writable_roots)

        # E2/E3 approval gate
        if tool.effect_level in (EffectLevel.E2_EXTERNAL_IRREVERSIBLE, EffectLevel.E3_HIGH_PRIVILEGE):
            try:
                self.approvals.verify(
                    effective_token,
                    authority=authority,
                    tool_name=tool.name,
                    request_key=req_key,
                )
            except ApprovalRequiredError as exc:
                raise ApprovalRequiredError(tool.name, tool.effect_level, req_key, str(exc)) from exc

        # Orthogonal privacy egress gate
        prepared_args = self._prepare_arguments_with_privacy_gate(
            tool,
            dict(call.arguments),
            authority,
            effective_token,
            req_key,
        )

        # G04 Idempotency ledger for E1-E3
        track_idempotency = tool.effect_level != EffectLevel.E0_READ_ONLY
        if track_idempotency:
            action, existing = self.ledger.reserve(
                request_key=req_key,
                tool_name=tool.name,
                effect_level=tool.effect_level,
                authority_generation=authority.authority_generation,
            )
            if action == "replay" and existing is not None:
                return ToolResult(
                    call_id=call.call_id,
                    tool_name=tool.name,
                    status="succeeded",
                    output=existing["result"],
                    request_key=req_key,
                    idempotent_replay=True,
                    duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                )

        if tool.handler is None:
            if track_idempotency:
                self.ledger.mark_failed(req_key, "tool_handler_unconfigured")
            raise AuthorityDeniedError(f"Tool '{tool.name}' has no executable handler", code="TOOL_HANDLER_MISSING")

        try:
            output = tool.handler(prepared_args, authority)
        except TimeoutError as exc:
            if track_idempotency:
                self.ledger.mark_unknown(req_key, f"timeout:{exc}")
            raise UnknownEffectStateError(req_key, tool.name) from exc
        except Exception as exc:
            if track_idempotency:
                self.ledger.mark_failed(req_key, f"{type(exc).__name__}: {exc}")
            return ToolResult(
                call_id=call.call_id,
                tool_name=tool.name,
                status="failed",
                error=f"{type(exc).__name__}: {exc}",
                error_code="TOOL_EXECUTION_ERROR",
                request_key=req_key if track_idempotency else None,
                duration_ms=round((time.monotonic() - started) * 1000.0, 2),
            )

        if track_idempotency:
            self.ledger.mark_succeeded(req_key, output)

        return ToolResult(
            call_id=call.call_id,
            tool_name=tool.name,
            status="succeeded",
            output=output,
            request_key=req_key if track_idempotency else None,
            evidence_level=EvidenceLevel.CONTROLLED_CANDIDATE,
            duration_ms=round((time.monotonic() - started) * 1000.0, 2),
        )
