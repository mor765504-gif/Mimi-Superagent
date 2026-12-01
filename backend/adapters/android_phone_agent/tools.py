"""Mimi Core tool-registry adapter for the narrow Android Phone Agent.

Integrates with Mimi's existing `capability/v1` contracts:
- Strips model-supplied host bindings (`strip_model_supplied_bindings`) so model JSON
  can NEVER forge `owner_ref`, `task_ref`, `permissions`, `authorization`, etc.
- Returns validated `CapabilityResult` objects with truthful statuses and receipts.
- Marks all tools `experimental=True` and `default_enabled=False`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from adapters.capability_contracts import (
    CapabilityResult,
    strip_model_supplied_bindings,
)

from .policy import (
    ALLOWED_OS_INTENTS,
    ALLOWED_UI_ACTIONS,
    ANDROID_PHONE_AGENT_DEFAULT_ENABLED,
    AndroidDevicePolicyEngine,
    PolicyViolationError,
    TaskScopedGrant,
    check_package_hard_denial,
)
from .state_machine import (
    AgentSessionState,
    AndroidSessionStateMachine,
    EffectCommitState,
)
from .transport import AndroidDeviceTransport


@dataclass(frozen=True)
class HostInvocationContext:
    """Authenticated Mimi Core host bindings (never taken from model tool arguments)."""

    owner_ref: str
    device_id: str
    task_ref: str
    grant_id: str | None = None
    approval_ref: str | None = None


def get_tool_schemas() -> list[dict[str, Any]]:
    """Structured Mimi tool-registry declarations for Android Phone Agent."""
    meta = {
        "experimental": True,
        "default_enabled": ANDROID_PHONE_AGENT_DEFAULT_ENABLED,
        "surface": "android_phone_agent",
        "protocol_version": "capability/v1",
    }
    return [
        {
            "name": "android.device.capabilities",
            "description": "Discover paired Android device capabilities and API-version virtual display matrix.",
            "metadata": meta,
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "android.apps.discover_allowed",
            "description": "List only explicitly allowlisted apps installed on the paired Android device.",
            "metadata": meta,
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "android.display.launch_app",
            "description": "Launch an explicitly allowlisted app on a private Android virtual display.",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "required": ["package_name", "idempotency_key"],
                "properties": {
                    "package_name": {"type": "string"},
                    "idempotency_key": {"type": "string"},
                    "width": {"type": "integer", "minimum": 360, "maximum": 2160},
                    "height": {"type": "integer", "minimum": 640, "maximum": 3840},
                    "dpi": {"type": "integer", "minimum": 160, "maximum": 640},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "android.ui.observe",
            "description": "Observe safe structured Accessibility UI tree (optional screenshot if authorized and non-protected).",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "properties": {
                    "include_screenshot": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "android.ui.act",
            "description": "Perform a bounded UI action (tap, type_text, scroll, back) with idempotency and independent readback.",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "required": ["action", "idempotency_key"],
                "properties": {
                    "action": {"type": "string", "enum": sorted(ALLOWED_UI_ACTIONS)},
                    "idempotency_key": {"type": "string"},
                    "params": {"type": "object"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "android.display.stop",
            "description": "Stop the private Android virtual display and halt task execution immediately.",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "properties": {"reason": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "android.handover.request",
            "description": "Pause automation for user-controlled manual handover on the device.",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "required": ["reason"],
                "properties": {"reason": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "android.handover.resume",
            "description": "Complete human handover and either resume or cancel the device task.",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "properties": {"resume": {"type": "boolean", "default": True}},
                "additionalProperties": False,
            },
        },
        {
            "name": "android.os.intent",
            "description": "Invoke an explicitly granted safe OS intent (alarm, calendar, native file picker).",
            "metadata": meta,
            "input_schema": {
                "type": "object",
                "required": ["intent_name", "idempotency_key"],
                "properties": {
                    "intent_name": {"type": "string", "enum": sorted(ALLOWED_OS_INTENTS)},
                    "idempotency_key": {"type": "string"},
                    "params": {"type": "object"},
                    "native_picker": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
    ]


class AndroidPhoneAgentAdapter:
    """Narrow device-scoped executor registered in Mimi Core's tool registry.

    Android is strictly a device executor — NEVER a second T0, agent loop, or memory DB.
    """

    def __init__(
        self,
        *,
        transport: AndroidDeviceTransport,
        policy: AndroidDevicePolicyEngine | None = None,
        state_machine: AndroidSessionStateMachine | None = None,
    ) -> None:
        self.transport = transport
        self.policy = policy or AndroidDevicePolicyEngine()
        self.state_machine = state_machine or AndroidSessionStateMachine()

    # --- Explicit Pairing & Grant Helpers (Host-side, never model-callable) ---

    def initiate_pairing(self, *, owner_ref: str, device_id: str):
        return self.state_machine.initiate_pairing(owner_ref=owner_ref, device_id=device_id)

    def confirm_pairing(
        self, *, owner_ref: str, device_id: str, challenge_id: str, confirmation_code: str
    ):
        session = self.state_machine.confirm_pairing(
            owner_ref=owner_ref,
            device_id=device_id,
            challenge_id=challenge_id,
            confirmation_code=confirmation_code,
        )
        # Synchronize policy device epoch with confirmed pairing epoch.
        self.policy._device_epochs[device_id] = session.pairing_epoch
        return session

    def revoke_pairing(self, *, device_id: str, reason: str = "user_revoked"):
        session = self.state_machine.get_session(device_id)
        if session.active_display_id is not None:
            self.transport.destroy_virtual_display(device_id, session.active_display_id)
        self.policy.bump_pairing_epoch(device_id)
        return self.state_machine.revoke_pairing(device_id=device_id, reason=reason)

    def grant_task_scope(
        self,
        *,
        grant_id: str,
        owner_ref: str,
        device_id: str,
        task_ref: str,
        allowed_packages: set[str] | frozenset[str],
        allow_screenshots: bool = False,
        allowed_os_intents: set[str] | frozenset[str] = frozenset(),
        expires_at: str | None = None,
    ) -> TaskScopedGrant:
        session = self.state_machine.get_session(device_id)
        if session.state in (AgentSessionState.UNPAIRED, AgentSessionState.PAIRING_PENDING, AgentSessionState.REVOKED):
            raise PolicyViolationError(
                "DEVICE_NOT_PAIRED",
                f"Device '{device_id}' is not actively paired (state='{session.state.value}').",
            )
        if session.owner_ref != owner_ref:
            raise PolicyViolationError(
                "CROSS_OWNER_DENIED",
                "Cannot issue grant for a device paired to a different owner_ref.",
            )
        grant = TaskScopedGrant(
            grant_id=grant_id,
            owner_ref=owner_ref,
            device_id=device_id,
            task_ref=task_ref,
            allowed_packages=frozenset(allowed_packages),
            allow_screenshots=allow_screenshots,
            allowed_os_intents=frozenset(allowed_os_intents),
            pairing_epoch=session.pairing_epoch,
            expires_at=expires_at,
        )
        return self.policy.register_grant(grant)

    # --- Tool Dispatch Entrypoint ---

    def execute_tool(
        self,
        tool_name: str,
        raw_model_args: Mapping[str, Any] | None,
        *,
        ctx: HostInvocationContext,
    ) -> CapabilityResult:
        """Execute a registered Android tool using authenticated host bindings only."""
        # Always strip host-binding keys supplied by model JSON before inspection.
        args = strip_model_supplied_bindings(dict(raw_model_args or {}))
        assert isinstance(args, dict)

        session = self.state_machine.get_session(ctx.device_id)
        if session.state in (AgentSessionState.UNPAIRED, AgentSessionState.PAIRING_PENDING):
            return CapabilityResult(
                status="needs_authorization",
                data=None,
                evidence_refs=(),
                gaps=("device_not_paired",),
                usage_refs=(),
                job_ref=None,
            )
        if session.state == AgentSessionState.REVOKED:
            return CapabilityResult(
                status="needs_authorization",
                data=None,
                evidence_refs=(),
                gaps=("device_pairing_revoked",),
                usage_refs=(),
                job_ref=None,
            )
        if session.owner_ref != ctx.owner_ref:
            return CapabilityResult(
                status="unavailable",
                data=None,
                evidence_refs=(),
                gaps=("CROSS_OWNER_DENIED",),
                usage_refs=(),
                job_ref=None,
            )

        if tool_name == "android.device.capabilities":
            return self._tool_capabilities(ctx)

        if ctx.grant_id is None:
            return CapabilityResult(
                status="needs_authorization",
                data=None,
                evidence_refs=(),
                gaps=("missing_task_scoped_grant",),
                usage_refs=(),
                job_ref=None,
            )

        try:
            grant = self.policy.verify_grant_binding(
                grant_id=ctx.grant_id,
                owner_ref=ctx.owner_ref,
                device_id=ctx.device_id,
                task_ref=ctx.task_ref,
            )
        except PolicyViolationError as exc:
            status = "needs_authorization" if exc.code in ("GRANT_REVOKED", "GRANT_NOT_FOUND") else "unavailable"
            return CapabilityResult(
                status=status,
                data={"code": exc.code, "reason": exc.message},
                evidence_refs=(),
                gaps=(exc.code,),
                usage_refs=(),
                job_ref=None,
            )

        handlers = {
            "android.apps.discover_allowed": self._tool_discover_allowed,
            "android.display.launch_app": self._tool_launch_app,
            "android.ui.observe": self._tool_observe,
            "android.ui.act": self._tool_act,
            "android.display.stop": self._tool_stop_display,
            "android.handover.request": self._tool_handover_request,
            "android.handover.resume": self._tool_handover_resume,
            "android.os.intent": self._tool_os_intent,
        }
        handler = handlers.get(tool_name)
        if handler is None:
            # Also explicitly evaluate hard-denied action names if someone attempts direct invocation.
            decision = self.policy.check_action(action=tool_name, grant=grant, approval_ref=ctx.approval_ref)
            return CapabilityResult(
                status="unavailable",
                data={"code": decision.code if not decision.allowed else "UNKNOWN_TOOL", "tool_name": tool_name},
                evidence_refs=(),
                gaps=(decision.code if not decision.allowed else f"unknown_tool:{tool_name}",),
                usage_refs=(),
                job_ref=None,
            )
        return handler(args, ctx=ctx, grant=grant)

    def _tool_capabilities(self, ctx: HostInvocationContext) -> CapabilityResult:
        try:
            caps = self.transport.get_capabilities(ctx.device_id)
        except ConnectionError as exc:
            self.state_machine.record_disconnect(device_id=ctx.device_id, error=str(exc))
            return CapabilityResult(
                status="unavailable",
                data={"error": str(exc)},
                evidence_refs=(),
                gaps=("device_disconnected",),
                usage_refs=(),
                job_ref=None,
            )
        data = caps.to_dict()
        if caps.unsupported_reasons:
            return CapabilityResult(
                status="partial",
                data=data,
                evidence_refs=(),
                gaps=caps.unsupported_reasons,
                usage_refs=(),
                job_ref=None,
            )
        return CapabilityResult(
            status="ok",
            data=data,
            evidence_refs=(),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_discover_allowed(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        installed = set(self.transport.list_installed_packages(ctx.device_id))
        # Return ONLY intersection of installed packages and explicit allowlist, re-checking hard denials.
        visible = sorted(
            pkg
            for pkg in installed
            if pkg in grant.allowed_packages and check_package_hard_denial(pkg).allowed
        )
        return CapabilityResult(
            status="ok",
            data={"allowed_installed_packages": visible, "grant_id": grant.grant_id},
            evidence_refs=(),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_launch_app(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        package_name = str(args.get("package_name") or "")
        idempotency_key = str(args.get("idempotency_key") or "").strip()
        if not idempotency_key:
            return CapabilityResult(
                status="failed",
                data={"code": "MISSING_IDEMPOTENCY_KEY"},
                evidence_refs=(),
                gaps=("missing_idempotency_key",),
                usage_refs=(),
                job_ref=None,
            )
        decision = self.policy.check_action(
            action="launch_app",
            grant=grant,
            package_name=package_name,
            approval_ref=ctx.approval_ref,
        )
        if not decision.allowed:
            return CapabilityResult(
                status="unavailable",
                data={"code": decision.code, "reason": decision.reason, "details": dict(decision.details)},
                evidence_refs=(),
                gaps=(decision.code,),
                usage_refs=(),
                job_ref=None,
            )
        if not self.state_machine.may_dispatch_effect(idempotency_key):
            existing = self.state_machine.get_effect(idempotency_key)
            return CapabilityResult(
                status="unavailable",
                data={
                    "code": "DUPLICATE_EFFECT_BLOCKED",
                    "idempotency_key": idempotency_key,
                    "existing_state": existing.state.value if existing else "unknown",
                },
                evidence_refs=(),
                gaps=("DUPLICATE_EFFECT_BLOCKED",),
                usage_refs=(),
                job_ref=None,
            )

        session = self.state_machine.get_session(ctx.device_id)
        if session.state == AgentSessionState.HANDOVER_HUMAN:
            return CapabilityResult(
                status="unavailable",
                data={"code": "HANDOVER_IN_PROGRESS"},
                evidence_refs=(),
                gaps=("HANDOVER_IN_PROGRESS",),
                usage_refs=(),
                job_ref=None,
            )

        self.state_machine.begin_effect(
            idempotency_key=idempotency_key,
            task_ref=ctx.task_ref,
            device_id=ctx.device_id,
            action="launch_app",
        )
        try:
            display_id = session.active_display_id
            if display_id is None:
                display_id = self.transport.create_virtual_display(
                    ctx.device_id,
                    width=int(args.get("width", 1080)),
                    height=int(args.get("height", 2340)),
                    dpi=int(args.get("dpi", 420)),
                )
            surface = self.transport.launch_app(ctx.device_id, display_id, package_name)
        except ConnectionError as exc:
            self.state_machine.finish_effect(
                idempotency_key=idempotency_key, state=EffectCommitState.UNKNOWN, error=str(exc)
            )
            self.state_machine.record_disconnect(device_id=ctx.device_id, error=str(exc))
            return CapabilityResult(
                status="unknown",
                data={"code": "DEVICE_DISCONNECTED", "error": str(exc)},
                evidence_refs=(),
                gaps=("device_disconnected",),
                usage_refs=(),
                job_ref=None,
            )
        except Exception as exc:
            self.state_machine.finish_effect(
                idempotency_key=idempotency_key, state=EffectCommitState.FAILED, error=str(exc)
            )
            return CapabilityResult(
                status="failed",
                data={"code": "LAUNCH_FAILED", "error": str(exc)},
                evidence_refs=(),
                gaps=("launch_failed",),
                usage_refs=(),
                job_ref=None,
            )

        self.state_machine.attach_virtual_display(
            device_id=ctx.device_id,
            task_ref=ctx.task_ref,
            display_id=display_id,
            package_name=package_name,
        )
        self.state_machine.finish_effect(
            idempotency_key=idempotency_key,
            state=EffectCommitState.COMMITTED,
            world_state_hash=f"launched:{surface.package_name}",
        )
        return CapabilityResult(
            status="ok",
            data={
                "display_id": display_id,
                "package_name": surface.package_name,
                "activity_name": surface.activity_name,
                "idempotency_key": idempotency_key,
            },
            evidence_refs=({"kind": "android_launch_receipt", "idempotency_key": idempotency_key},),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_observe(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        include_screenshot = bool(args.get("include_screenshot", False))
        session = self.state_machine.get_session(ctx.device_id)
        if session.active_display_id is None:
            return CapabilityResult(
                status="unavailable",
                data={"code": "NO_ACTIVE_DISPLAY"},
                evidence_refs=(),
                gaps=("no_active_display",),
                usage_refs=(),
                job_ref=None,
            )
        if include_screenshot:
            shot_decision = self.policy.check_action(
                action="observe_ui",
                grant=grant,
                request_screenshot=True,
                approval_ref=ctx.approval_ref,
            )
            if not shot_decision.allowed:
                return CapabilityResult(
                    status="needs_authorization",
                    data={"code": shot_decision.code, "reason": shot_decision.reason},
                    evidence_refs=(),
                    gaps=(shot_decision.code,),
                    usage_refs=(),
                    job_ref=None,
                )

        obs = self.transport.observe_ui(
            ctx.device_id, session.active_display_id, include_screenshot=include_screenshot
        )
        # Re-check device policy against ACTUAL observed surface (catches transitions
        # into protected screens or unallowlisted apps like QQ/WeChat!).
        surf_decision = self.policy.check_action(
            action="observe_ui",
            grant=grant,
            surface=obs.surface,
            request_screenshot=include_screenshot,
            approval_ref=ctx.approval_ref,
        )
        if not surf_decision.allowed:
            return CapabilityResult(
                status="unavailable",
                data={
                    "code": surf_decision.code,
                    "reason": surf_decision.reason,
                    "details": dict(surf_decision.details),
                    "screenshot_sha256": None,
                },
                evidence_refs=(),
                gaps=(surf_decision.code,),
                usage_refs=(),
                job_ref=None,
            )
        return CapabilityResult(
            status="ok",
            data={
                "display_id": obs.display_id,
                "package_name": obs.surface.package_name,
                "activity_name": obs.surface.activity_name,
                "ui_nodes": [dict(n) for n in obs.ui_nodes],
                "screenshot_sha256": obs.screenshot_sha256,
                "screenshot_mime": obs.screenshot_mime,
                "world_state_hash": obs.world_state_hash,
            },
            evidence_refs=({"kind": "android_ui_observation", "world_state_hash": obs.world_state_hash},),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_act(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        action = str(args.get("action") or "").strip().lower()
        idempotency_key = str(args.get("idempotency_key") or "").strip()
        params = dict(args.get("params") or {})

        # First evaluate policy for hard-denied or default-denied high-risk actions
        # BEFORE checking allowlist/display so policy reasons are exact.
        pre_decision = self.policy.check_action(
            action=action,
            grant=grant,
            approval_ref=ctx.approval_ref,
        )
        if not pre_decision.allowed:
            return CapabilityResult(
                status="needs_authorization" if pre_decision.requires_approval else "unavailable",
                data={"code": pre_decision.code, "reason": pre_decision.reason},
                evidence_refs=(),
                gaps=(pre_decision.code,),
                usage_refs=(),
                job_ref=None,
            )
        if action not in ALLOWED_UI_ACTIONS:
            return CapabilityResult(
                status="unavailable",
                data={"code": "UNSUPPORTED_UI_ACTION", "action": action},
                evidence_refs=(),
                gaps=("UNSUPPORTED_UI_ACTION",),
                usage_refs=(),
                job_ref=None,
            )
        if not idempotency_key:
            return CapabilityResult(
                status="failed",
                data={"code": "MISSING_IDEMPOTENCY_KEY"},
                evidence_refs=(),
                gaps=("missing_idempotency_key",),
                usage_refs=(),
                job_ref=None,
            )

        session = self.state_machine.get_session(ctx.device_id)
        if session.state in (
            AgentSessionState.HANDOVER_HUMAN,
            AgentSessionState.STEERING_PAUSED,
            AgentSessionState.CANCELLED,
            AgentSessionState.DISCONNECTED,
            AgentSessionState.RECOVERING,
        ):
            return CapabilityResult(
                status="unavailable",
                data={"code": f"SESSION_{session.state.value.upper()}", "state": session.state.value},
                evidence_refs=(),
                gaps=(f"session_{session.state.value}",),
                usage_refs=(),
                job_ref=None,
            )
        if session.active_display_id is None:
            return CapabilityResult(
                status="unavailable",
                data={"code": "NO_ACTIVE_DISPLAY"},
                evidence_refs=(),
                gaps=("no_active_display",),
                usage_refs=(),
                job_ref=None,
            )

        if not self.state_machine.may_dispatch_effect(idempotency_key):
            existing = self.state_machine.get_effect(idempotency_key)
            return CapabilityResult(
                status="unavailable",
                data={
                    "code": "DUPLICATE_EFFECT_BLOCKED",
                    "idempotency_key": idempotency_key,
                    "existing_state": existing.state.value if existing else "unknown",
                },
                evidence_refs=(),
                gaps=("DUPLICATE_EFFECT_BLOCKED",),
                usage_refs=(),
                job_ref=None,
            )

        # Observe current surface BEFORE acting to enforce protected-surface & allowlist boundary.
        current_obs = self.transport.observe_ui(
            ctx.device_id, session.active_display_id, include_screenshot=False
        )
        surf_decision = self.policy.check_action(
            action=action,
            grant=grant,
            surface=current_obs.surface,
            approval_ref=ctx.approval_ref,
        )
        if not surf_decision.allowed:
            return CapabilityResult(
                status="unavailable",
                data={
                    "code": surf_decision.code,
                    "reason": surf_decision.reason,
                    "details": dict(surf_decision.details),
                },
                evidence_refs=(),
                gaps=(surf_decision.code,),
                usage_refs=(),
                job_ref=None,
            )

        fence_before = session.cancel_fence_seq
        self.state_machine.begin_effect(
            idempotency_key=idempotency_key,
            task_ref=ctx.task_ref,
            device_id=ctx.device_id,
            action=action,
        )
        try:
            after_obs = self.transport.perform_ui_action(
                ctx.device_id, session.active_display_id, action, params
            )
        except ConnectionError as exc:
            # Connection lost mid-effect -> mark UNKNOWN so caller NEVER blindly retries!
            self.state_machine.finish_effect(
                idempotency_key=idempotency_key, state=EffectCommitState.UNKNOWN, error=str(exc)
            )
            self.state_machine.record_disconnect(device_id=ctx.device_id, error=str(exc))
            return CapabilityResult(
                status="unknown",
                data={
                    "code": "EFFECT_STATE_UNKNOWN_DISCONNECTED",
                    "idempotency_key": idempotency_key,
                    "error": str(exc),
                },
                evidence_refs=(),
                gaps=("effect_state_unknown_disconnected",),
                usage_refs=(),
                job_ref=None,
            )
        except Exception as exc:
            # Crash/failure during dispatch -> mark UNKNOWN for crash safety (no blind replay).
            self.state_machine.finish_effect(
                idempotency_key=idempotency_key, state=EffectCommitState.UNKNOWN, error=str(exc)
            )
            self.state_machine.record_app_crash(device_id=ctx.device_id, error=str(exc))
            return CapabilityResult(
                status="failed",
                data={
                    "code": "APP_CRASH_DURING_ACTION",
                    "idempotency_key": idempotency_key,
                    "error": str(exc),
                },
                evidence_refs=(),
                gaps=("app_crash_during_action",),
                usage_refs=(),
                job_ref=None,
            )

        if session.cancel_fence_seq != fence_before:
            self.state_machine.finish_effect(
                idempotency_key=idempotency_key,
                state=EffectCommitState.CANCELLED,
                world_state_hash=after_obs.world_state_hash,
            )
            return CapabilityResult(
                status="partial",
                data={"code": "CANCELLED_DURING_ACTION", "idempotency_key": idempotency_key},
                evidence_refs=(),
                gaps=("cancelled_during_action",),
                usage_refs=(),
                job_ref=None,
            )

        self.state_machine.finish_effect(
            idempotency_key=idempotency_key,
            state=EffectCommitState.COMMITTED,
            world_state_hash=after_obs.world_state_hash,
        )
        return CapabilityResult(
            status="ok",
            data={
                "action": action,
                "idempotency_key": idempotency_key,
                "world_state_before": current_obs.world_state_hash,
                "world_state_after": after_obs.world_state_hash,
                "package_name": after_obs.surface.package_name,
            },
            evidence_refs=(
                {
                    "kind": "android_action_readback",
                    "idempotency_key": idempotency_key,
                    "world_state_after": after_obs.world_state_hash,
                },
            ),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_stop_display(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        reason = str(args.get("reason") or "task_stopped")
        old_display = self.state_machine.stop_display(device_id=ctx.device_id, reason=reason)
        if old_display is not None:
            self.transport.destroy_virtual_display(ctx.device_id, old_display)
        return CapabilityResult(
            status="ok",
            data={"stopped_display_id": old_display, "reason": reason},
            evidence_refs=(),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_handover_request(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        reason = str(args.get("reason") or "manual_confirmation_needed")
        session = self.state_machine.get_session(ctx.device_id)
        if session.active_display_id is None:
            return CapabilityResult(
                status="unavailable",
                data={"code": "NO_ACTIVE_DISPLAY"},
                evidence_refs=(),
                gaps=("no_active_display",),
                usage_refs=(),
                job_ref=None,
            )
        obs = self.transport.observe_ui(ctx.device_id, session.active_display_id, include_screenshot=False)
        safe_preview = grant.allow_screenshots and (not obs.surface.is_protected)
        token = self.state_machine.request_handover(
            device_id=ctx.device_id,
            reason=reason,
            safe_preview_allowed=safe_preview,
        )
        return CapabilityResult(
            status="ok",
            data={
                "state": AgentSessionState.HANDOVER_HUMAN.value,
                "reason": reason,
                "safe_preview_allowed": safe_preview,
                "preview_token": token,
            },
            evidence_refs=(),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_handover_resume(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        resume = bool(args.get("resume", True))
        try:
            session = self.state_machine.complete_handover(device_id=ctx.device_id, resume=resume)
        except RuntimeError as exc:
            return CapabilityResult(
                status="failed",
                data={"code": "HANDOVER_STATE_ERROR", "error": str(exc)},
                evidence_refs=(),
                gaps=("handover_state_error",),
                usage_refs=(),
                job_ref=None,
            )
        return CapabilityResult(
            status="ok",
            data={"state": session.state.value, "resumed": resume},
            evidence_refs=(),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )

    def _tool_os_intent(
        self, args: dict[str, Any], *, ctx: HostInvocationContext, grant: TaskScopedGrant
    ) -> CapabilityResult:
        intent_name = str(args.get("intent_name") or "").strip()
        idempotency_key = str(args.get("idempotency_key") or "").strip()
        params = dict(args.get("params") or {})
        native_picker = bool(args.get("native_picker", False))
        if not idempotency_key:
            return CapabilityResult(
                status="failed",
                data={"code": "MISSING_IDEMPOTENCY_KEY"},
                evidence_refs=(),
                gaps=("missing_idempotency_key",),
                usage_refs=(),
                job_ref=None,
            )
        decision = self.policy.check_action(
            action="os_intent",
            grant=grant,
            os_intent=intent_name,
            native_picker=native_picker,
            approval_ref=ctx.approval_ref,
        )
        if not decision.allowed:
            return CapabilityResult(
                status="unavailable",
                data={"code": decision.code, "reason": decision.reason},
                evidence_refs=(),
                gaps=(decision.code,),
                usage_refs=(),
                job_ref=None,
            )
        if not self.state_machine.may_dispatch_effect(idempotency_key):
            return CapabilityResult(
                status="unavailable",
                data={"code": "DUPLICATE_EFFECT_BLOCKED", "idempotency_key": idempotency_key},
                evidence_refs=(),
                gaps=("DUPLICATE_EFFECT_BLOCKED",),
                usage_refs=(),
                job_ref=None,
            )
        self.state_machine.begin_effect(
            idempotency_key=idempotency_key,
            task_ref=ctx.task_ref,
            device_id=ctx.device_id,
            action=f"os_intent:{intent_name}",
        )
        result = self.transport.dispatch_os_intent(ctx.device_id, intent_name, params)
        self.state_machine.finish_effect(
            idempotency_key=idempotency_key,
            state=EffectCommitState.COMMITTED,
            world_state_hash=str(result.get("world_state_hash") or ""),
        )
        return CapabilityResult(
            status="ok",
            data={"intent_name": intent_name, "idempotency_key": idempotency_key, "result": dict(result)},
            evidence_refs=({"kind": "android_os_intent_receipt", "idempotency_key": idempotency_key},),
            gaps=(),
            usage_refs=(),
            job_ref=None,
        )
