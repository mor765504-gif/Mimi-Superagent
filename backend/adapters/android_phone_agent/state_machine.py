"""Virtual display, explicit pairing, handover, cancel/steering & cold recovery state machine."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import secrets
from typing import Any, Mapping


class AgentSessionState(str, Enum):
    UNPAIRED = "unpaired"
    PAIRING_PENDING = "pairing_pending"
    PAIRED_IDLE = "paired_idle"
    DISPLAY_READY = "display_ready"
    RUNNING = "running"
    HANDOVER_HUMAN = "handover_human"
    STEERING_PAUSED = "steering_paused"
    CANCELLED = "cancelled"
    DISCONNECTED = "disconnected"
    RECOVERING = "recovering"
    REVOKED = "revoked"


class EffectCommitState(str, Enum):
    PENDING = "pending"
    COMMITTED = "committed"
    UNKNOWN = "unknown"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class PairingChallenge:
    challenge_id: str
    owner_ref: str
    device_id: str
    confirmation_code: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass(frozen=True)
class ActionEffectRecord:
    idempotency_key: str
    task_ref: str
    device_id: str
    action: str
    state: EffectCommitState
    world_state_hash: str | None = None
    error: str | None = None
    recorded_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class DeviceSession:
    device_id: str
    owner_ref: str | None = None
    state: AgentSessionState = AgentSessionState.UNPAIRED
    pairing_epoch: int = 0
    pending_challenge: PairingChallenge | None = None
    active_task_ref: str | None = None
    active_display_id: int | None = None
    active_package: str | None = None
    handover_reason: str | None = None
    handover_preview_token: str | None = None
    cancel_fence_seq: int = 0
    steering_note: str | None = None
    last_error: str | None = None


class AndroidSessionStateMachine:
    """Manages explicit pairing, virtual display lifecycle, handover, steering, and cold recovery.

    Guarantees:
    - Pairing is always explicit two-step user confirmation (never silent).
    - Revocation immediately clears display/task state and increments pairing_epoch.
    - Every mutating action is keyed by idempotency_key; duplicate or unknown-state
      actions are NEVER blindly re-executed after cancel, crash, disconnect, or cold recovery.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, DeviceSession] = {}
        self._effects: dict[str, ActionEffectRecord] = {}
        self._events: list[dict[str, Any]] = []

    def get_session(self, device_id: str) -> DeviceSession:
        if device_id not in self._sessions:
            self._sessions[device_id] = DeviceSession(device_id=device_id)
        return self._sessions[device_id]

    @property
    def events(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._events)

    def _emit(self, event_type: str, device_id: str, **payload: Any) -> dict[str, Any]:
        evt = {
            "event_id": f"evt_{len(self._events) + 1:06d}",
            "event_type": event_type,
            "device_id": device_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        self._events.append(evt)
        return evt

    # --- Explicit Pairing & Revocation (A02) ---

    def initiate_pairing(self, *, owner_ref: str, device_id: str) -> PairingChallenge:
        if not owner_ref.strip() or not device_id.strip():
            raise ValueError("owner_ref and device_id are required")
        session = self.get_session(device_id)
        code = f"{secrets.randbelow(900000) + 100000}"
        challenge = PairingChallenge(
            challenge_id=f"pair_{secrets.token_hex(8)}",
            owner_ref=owner_ref,
            device_id=device_id,
            confirmation_code=code,
        )
        session.pending_challenge = challenge
        session.state = AgentSessionState.PAIRING_PENDING
        self._emit("pairing.initiated", device_id, owner_ref=owner_ref, challenge_id=challenge.challenge_id)
        return challenge

    def confirm_pairing(
        self,
        *,
        owner_ref: str,
        device_id: str,
        challenge_id: str,
        confirmation_code: str,
    ) -> DeviceSession:
        session = self.get_session(device_id)
        challenge = session.pending_challenge
        if (
            session.state != AgentSessionState.PAIRING_PENDING
            or challenge is None
            or challenge.challenge_id != challenge_id
            or challenge.owner_ref != owner_ref
            or not secrets.compare_digest(challenge.confirmation_code, confirmation_code)
        ):
            raise PermissionError("Explicit pairing confirmation failed: invalid challenge or code")
        session.pending_challenge = None
        session.owner_ref = owner_ref
        session.pairing_epoch += 1
        session.state = AgentSessionState.PAIRED_IDLE
        session.last_error = None
        self._emit(
            "pairing.confirmed",
            device_id,
            owner_ref=owner_ref,
            pairing_epoch=session.pairing_epoch,
        )
        return session

    def revoke_pairing(self, *, device_id: str, reason: str = "user_revoked") -> DeviceSession:
        session = self.get_session(device_id)
        session.pending_challenge = None
        session.active_task_ref = None
        session.active_display_id = None
        session.active_package = None
        session.handover_reason = None
        session.handover_preview_token = None
        session.cancel_fence_seq += 1
        session.pairing_epoch += 1
        session.state = AgentSessionState.REVOKED
        self._emit("pairing.revoked", device_id, reason=reason, pairing_epoch=session.pairing_epoch)
        return session

    # --- Virtual Display Lifecycle (A04) ---

    def attach_virtual_display(
        self, *, device_id: str, task_ref: str, display_id: int, package_name: str
    ) -> DeviceSession:
        session = self.get_session(device_id)
        if session.state not in (
            AgentSessionState.PAIRED_IDLE,
            AgentSessionState.DISPLAY_READY,
            AgentSessionState.RECOVERING,
            AgentSessionState.CANCELLED,
        ):
            raise RuntimeError(f"Cannot attach virtual display from state '{session.state.value}'")
        session.active_task_ref = task_ref
        session.active_display_id = display_id
        session.active_package = package_name
        session.state = AgentSessionState.RUNNING
        self._emit(
            "display.attached",
            device_id,
            task_ref=task_ref,
            display_id=display_id,
            package_name=package_name,
        )
        return session

    def stop_display(self, *, device_id: str, reason: str = "task_stopped") -> int | None:
        session = self.get_session(device_id)
        old_display = session.active_display_id
        session.active_display_id = None
        session.active_package = None
        session.handover_reason = None
        session.handover_preview_token = None
        if session.state not in (AgentSessionState.UNPAIRED, AgentSessionState.REVOKED):
            session.state = AgentSessionState.PAIRED_IDLE
        self._emit("display.stopped", device_id, display_id=old_display, reason=reason)
        return old_display

    # --- Human Handover (A05) ---

    def request_handover(
        self,
        *,
        device_id: str,
        reason: str,
        safe_preview_allowed: bool,
    ) -> str | None:
        session = self.get_session(device_id)
        if session.state != AgentSessionState.RUNNING:
            raise RuntimeError(f"Cannot enter handover from state '{session.state.value}'")
        token = f"preview_{secrets.token_hex(8)}" if safe_preview_allowed else None
        session.handover_reason = reason
        session.handover_preview_token = token
        session.state = AgentSessionState.HANDOVER_HUMAN
        self._emit(
            "handover.requested",
            device_id,
            task_ref=session.active_task_ref,
            reason=reason,
            safe_preview_allowed=safe_preview_allowed,
        )
        return token

    def complete_handover(self, *, device_id: str, resume: bool = True) -> DeviceSession:
        session = self.get_session(device_id)
        if session.state != AgentSessionState.HANDOVER_HUMAN:
            raise RuntimeError(f"Session is not in handover state (current: '{session.state.value}')")
        session.handover_reason = None
        session.handover_preview_token = None
        session.state = AgentSessionState.RUNNING if resume else AgentSessionState.CANCELLED
        if not resume:
            session.cancel_fence_seq += 1
        self._emit("handover.completed", device_id, resume=resume, state=session.state.value)
        return session

    # --- Cancel, Steering, Disconnect, Crash & Cold Recovery (A06) ---

    def cancel_task(self, *, device_id: str, reason: str = "user_cancelled") -> int:
        session = self.get_session(device_id)
        session.cancel_fence_seq += 1
        if session.state not in (AgentSessionState.UNPAIRED, AgentSessionState.REVOKED):
            session.state = AgentSessionState.CANCELLED
        self._emit(
            "task.cancelled",
            device_id,
            task_ref=session.active_task_ref,
            reason=reason,
            cancel_fence_seq=session.cancel_fence_seq,
        )
        return session.cancel_fence_seq

    def steer_task(self, *, device_id: str, instruction: str) -> DeviceSession:
        session = self.get_session(device_id)
        if session.state not in (AgentSessionState.RUNNING, AgentSessionState.STEERING_PAUSED):
            raise RuntimeError(f"Cannot steer from state '{session.state.value}'")
        session.steering_note = instruction
        session.state = AgentSessionState.STEERING_PAUSED
        self._emit("task.steered", device_id, task_ref=session.active_task_ref, instruction=instruction)
        return session

    def resume_from_steering(self, *, device_id: str) -> DeviceSession:
        session = self.get_session(device_id)
        if session.state != AgentSessionState.STEERING_PAUSED:
            raise RuntimeError(f"Cannot resume steering from state '{session.state.value}'")
        session.state = AgentSessionState.RUNNING
        self._emit("task.resumed", device_id, task_ref=session.active_task_ref)
        return session

    def record_disconnect(self, *, device_id: str, error: str) -> DeviceSession:
        session = self.get_session(device_id)
        session.last_error = error
        if session.state not in (AgentSessionState.UNPAIRED, AgentSessionState.REVOKED):
            session.state = AgentSessionState.DISCONNECTED
        self._emit("device.disconnected", device_id, error=error)
        return session

    def record_app_crash(self, *, device_id: str, error: str) -> DeviceSession:
        session = self.get_session(device_id)
        session.last_error = error
        if session.state not in (AgentSessionState.UNPAIRED, AgentSessionState.REVOKED):
            session.state = AgentSessionState.RECOVERING
        self._emit("app.crashed", device_id, package_name=session.active_package, error=error)
        return session

    def cold_recover(self, *, device_id: str, expected_owner_ref: str) -> DeviceSession:
        """Recover cleanly after disconnect or app crash without replaying prior effects."""
        session = self.get_session(device_id)
        if session.state == AgentSessionState.REVOKED:
            raise PermissionError("Cannot cold-recover a revoked device pairing")
        if session.owner_ref != expected_owner_ref:
            raise PermissionError("Cross-owner cold recovery denied")
        if session.state not in (AgentSessionState.DISCONNECTED, AgentSessionState.RECOVERING):
            raise RuntimeError(f"Cold recovery not applicable in state '{session.state.value}'")
        session.active_display_id = None
        session.active_package = None
        session.handover_reason = None
        session.handover_preview_token = None
        session.state = AgentSessionState.RECOVERING
        self._emit("session.cold_recovered", device_id, owner_ref=expected_owner_ref)
        return session

    # --- Idempotent Effect Ledger (No-Duplicate-Effect Fence) ---

    def get_effect(self, idempotency_key: str) -> ActionEffectRecord | None:
        return self._effects.get(idempotency_key)

    def may_dispatch_effect(self, idempotency_key: str) -> bool:
        """Follow capability/v1 may_resubmit discipline: only absent or confirmed-failed may run."""
        existing = self._effects.get(idempotency_key)
        if existing is None:
            return True
        return existing.state == EffectCommitState.FAILED

    def begin_effect(
        self, *, idempotency_key: str, task_ref: str, device_id: str, action: str
    ) -> ActionEffectRecord:
        if not self.may_dispatch_effect(idempotency_key):
            existing = self._effects[idempotency_key]
            raise RuntimeError(
                f"Duplicate effect blocked for idempotency_key '{idempotency_key}' "
                f"(existing state='{existing.state.value}')"
            )
        rec = ActionEffectRecord(
            idempotency_key=idempotency_key,
            task_ref=task_ref,
            device_id=device_id,
            action=action,
            state=EffectCommitState.PENDING,
        )
        self._effects[idempotency_key] = rec
        return rec

    def finish_effect(
        self,
        *,
        idempotency_key: str,
        state: EffectCommitState,
        world_state_hash: str | None = None,
        error: str | None = None,
    ) -> ActionEffectRecord:
        prev = self._effects[idempotency_key]
        rec = ActionEffectRecord(
            idempotency_key=prev.idempotency_key,
            task_ref=prev.task_ref,
            device_id=prev.device_id,
            action=prev.action,
            state=state,
            world_state_hash=world_state_hash,
            error=error,
        )
        self._effects[idempotency_key] = rec
        return rec
