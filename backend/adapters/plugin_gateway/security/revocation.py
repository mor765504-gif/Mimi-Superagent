"""Revocation fencing and in-flight external call reconciliation for V17P-W07.

Guarantees:
- Tracks active in-flight calls keyed by (installation_id, grant_id, generation).
- On revoke(grant_id), disable(plugin_id), or generation fencing:
  1. Immediately fences future calls before transport with E_GRANT_REVOKED / E_STALE_GENERATION.
  2. Signals cancellation to active handles and notifies registered listeners (e.g., CredentialBroker).
  3. Prevents stale async/threaded responses from mutating trusted state.
  4. Marks already-dispatched remote mutations as UNKNOWN (E_UNKNOWN_SIDE_EFFECT) with an
     explicit ReconciliationRecord instead of falsely claiming rollback.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import threading
import uuid

from adapters.plugin_gateway.contracts import (
    PluginContractError,
    redact_secrets,
)


def _utc_now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ReconciliationRecord:
    """Immutable record for an external call whose remote outcome is UNKNOWN after revocation."""

    record_id: str
    call_id: str
    installation_id: str
    plugin_id: str
    grant_id: str
    generation: int
    raw_provider_id: str
    raw_server_id: str
    raw_tool_name: str
    reason: str
    status: str
    error_code: str
    mutating: bool
    dispatched: bool
    rollback_claimed: bool
    recorded_at: str

    def to_dict(self) -> dict:
        return redact_secrets({
            "record_id": self.record_id,
            "call_id": self.call_id,
            "installation_id": self.installation_id,
            "plugin_id": self.plugin_id,
            "grant_id": self.grant_id,
            "generation": self.generation,
            "raw_provider_id": self.raw_provider_id,
            "raw_server_id": self.raw_server_id,
            "raw_tool_name": self.raw_tool_name,
            "reason": self.reason,
            "status": self.status,
            "error_code": self.error_code,
            "mutating": self.mutating,
            "dispatched": self.dispatched,
            "rollback_claimed": self.rollback_claimed,
            "recorded_at": self.recorded_at,
        })


@dataclass(frozen=True)
class RevocationReport:
    """Outcome summary returned when revoking a grant, disabling a plugin, or fencing a generation."""

    action: str
    target: str
    reason: str
    revoked_at: str
    cancelled_call_ids: tuple[str, ...]
    unknown_records: tuple[ReconciliationRecord, ...]
    projection_flags: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "target": self.target,
            "reason": self.reason,
            "revoked_at": self.revoked_at,
            "cancelled_call_ids": list(self.cancelled_call_ids),
            "unknown_records": [rec.to_dict() for rec in self.unknown_records],
            "projection_flags": list(self.projection_flags),
        }


class InFlightCallHandle:
    """Tracked active call handle bound to a specific (installation_id, grant_id, generation)."""

    def __init__(
        self,
        *,
        call_id: str,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
        mutating: bool,
        started_at: str,
        cancel_callback: Callable[[], None] | None = None,
    ):
        self.call_id = call_id
        self.installation_id = installation_id
        self.plugin_id = plugin_id
        self.grant_id = grant_id
        self.generation = generation
        self.raw_provider_id = raw_provider_id
        self.raw_server_id = raw_server_id
        self.raw_tool_name = raw_tool_name
        self.mutating = bool(mutating)
        self.started_at = started_at
        self.cancel_event = threading.Event()
        self._cancel_callback = cancel_callback
        self.dispatched = False
        self.fenced = False
        self.fence_reason: str | None = None
        self.completed = False
        self.outcome = "running"
        self.reconciliation_record: ReconciliationRecord | None = None

    @property
    def scope_key(self) -> tuple[str, str, int]:
        return (self.installation_id, self.grant_id, self.generation)

    def trigger_cancel(self) -> None:
        self.cancel_event.set()
        if self._cancel_callback is not None:
            try:
                self._cancel_callback()
            except Exception:
                # Cancellation signal is best-effort; fencing state remains authoritative.
                pass


class RevocationFence:
    """Thread-safe revocation fence and in-flight external call reconciliation coordinator."""

    def __init__(self):
        self._lock = threading.RLock()
        self._revoked_grants: dict[str, str] = {}
        self._disabled_plugins: dict[str, str] = {}
        self._revoked_plugins: set[str] = set()
        self._fenced_generations: dict[str, int] = {}
        self._active_calls: dict[str, InFlightCallHandle] = {}
        self._reconciliation_records: list[ReconciliationRecord] = []
        self._listeners: list[Callable[[str, str, str], None]] = []

    def register_listener(self, listener: Callable[[str, str, str], None]) -> None:
        """Register callback(event_kind, target_id, reason) invoked on revoke/disable/fence."""
        if not callable(listener):
            raise PluginContractError("E_BAD_MANIFEST", "Revocation listener must be callable")
        with self._lock:
            self._listeners.append(listener)

    def is_grant_revoked(self, grant_id: str) -> bool:
        with self._lock:
            return grant_id in self._revoked_grants

    def is_plugin_disabled(self, plugin_id: str) -> bool:
        with self._lock:
            return plugin_id in self._disabled_plugins

    def min_allowed_generation(self, installation_id: str) -> int:
        with self._lock:
            fenced_max = self._fenced_generations.get(installation_id, 0)
            return fenced_max + 1

    def projection_flags_for(self, plugin_id: str, *, grant_id: str | None = None) -> tuple[str, ...]:
        """Return canonical W02 PROJECTION_FLAGS ('revoked',) when grant or plugin is revoked."""
        with self._lock:
            if plugin_id in self._revoked_plugins or plugin_id in self._disabled_plugins:
                return ("revoked",)
            if grant_id is not None and grant_id in self._revoked_grants:
                return ("revoked",)
            return ()

    def assert_not_revoked(
        self,
        *,
        grant_id: str | None = None,
        plugin_id: str | None = None,
        installation_id: str | None = None,
        generation: int | None = None,
    ) -> None:
        """Fail closed before transport if grant is revoked, plugin disabled, or generation fenced."""
        with self._lock:
            if grant_id is not None and grant_id in self._revoked_grants:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    f"Grant {grant_id!r} has been revoked",
                    details={"grant_id": grant_id, "reason": self._revoked_grants[grant_id]},
                )
            if plugin_id is not None and plugin_id in self._disabled_plugins:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    f"Plugin {plugin_id!r} is disabled and fenced",
                    details={"plugin_id": plugin_id, "reason": self._disabled_plugins[plugin_id]},
                )
            if installation_id is not None and generation is not None:
                fenced_max = self._fenced_generations.get(installation_id, 0)
                if generation <= fenced_max:
                    raise PluginContractError(
                        "E_STALE_GENERATION",
                        f"Generation {generation} for installation {installation_id!r} is fenced (<= {fenced_max})",
                        details={
                            "installation_id": installation_id,
                            "generation": generation,
                            "fenced_through": fenced_max,
                        },
                    )

    def begin_call(
        self,
        *,
        installation_id: str,
        plugin_id: str,
        grant_id: str,
        generation: int,
        raw_provider_id: str,
        raw_server_id: str,
        raw_tool_name: str,
        mutating: bool = False,
        cancel_callback: Callable[[], None] | None = None,
        call_id: str | None = None,
        now: datetime | None = None,
    ) -> InFlightCallHandle:
        """Register an in-flight call atomically after verifying revocation/generation fence."""
        with self._lock:
            self.assert_not_revoked(
                grant_id=grant_id,
                plugin_id=plugin_id,
                installation_id=installation_id,
                generation=generation,
            )
            cid = call_id or f"call-{uuid.uuid4().hex[:16]}"
            if cid in self._active_calls:
                raise PluginContractError("E_BAD_MANIFEST", f"Duplicate in-flight call_id {cid!r}")
            handle = InFlightCallHandle(
                call_id=cid,
                installation_id=installation_id,
                plugin_id=plugin_id,
                grant_id=grant_id,
                generation=generation,
                raw_provider_id=raw_provider_id,
                raw_server_id=raw_server_id,
                raw_tool_name=raw_tool_name,
                mutating=mutating,
                started_at=_utc_now_iso(now),
                cancel_callback=cancel_callback,
            )
            self._active_calls[cid] = handle
            return handle

    def mark_dispatched(self, call_id: str) -> None:
        """Mark call as dispatched to remote transport; rejects if fenced before dispatch."""
        with self._lock:
            handle = self._active_calls.get(call_id)
            if handle is None:
                raise PluginContractError("E_GRANT_REVOKED", f"In-flight call {call_id!r} is not active")
            if handle.fenced:
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    "Call fenced before remote transport dispatch",
                    details={"call_id": call_id, "reason": handle.fence_reason or "revoked"},
                )
            self.assert_not_revoked(
                grant_id=handle.grant_id,
                plugin_id=handle.plugin_id,
                installation_id=handle.installation_id,
                generation=handle.generation,
            )
            handle.dispatched = True

    def _fence_matching_calls_locked(
        self,
        predicate: Callable[[InFlightCallHandle], bool],
        *,
        reason: str,
        now_iso: str,
    ) -> tuple[list[InFlightCallHandle], list[str], list[ReconciliationRecord]]:
        to_cancel: list[InFlightCallHandle] = []
        cancelled_ids: list[str] = []
        unknown_recs: list[ReconciliationRecord] = []
        for handle in list(self._active_calls.values()):
            if handle.completed or not predicate(handle):
                continue
            handle.fenced = True
            handle.fence_reason = reason
            to_cancel.append(handle)
            cancelled_ids.append(handle.call_id)
            if handle.dispatched:
                # Already sent over transport: remote outcome cannot be assumed rolled back.
                handle.outcome = "unknown"
                if handle.reconciliation_record is None:
                    rec = ReconciliationRecord(
                        record_id=f"recon-{uuid.uuid4().hex[:16]}",
                        call_id=handle.call_id,
                        installation_id=handle.installation_id,
                        plugin_id=handle.plugin_id,
                        grant_id=handle.grant_id,
                        generation=handle.generation,
                        raw_provider_id=handle.raw_provider_id,
                        raw_server_id=handle.raw_server_id,
                        raw_tool_name=handle.raw_tool_name,
                        reason=reason,
                        status="unknown",
                        error_code="E_UNKNOWN_SIDE_EFFECT",
                        mutating=handle.mutating,
                        dispatched=True,
                        rollback_claimed=False,
                        recorded_at=now_iso,
                    )
                    handle.reconciliation_record = rec
                    self._reconciliation_records.append(rec)
                    unknown_recs.append(rec)
            else:
                handle.outcome = "cancelled"
        return to_cancel, cancelled_ids, unknown_recs

    def _notify_listeners(self, listeners: list[Callable[[str, str, str], None]], kind: str, target: str, reason: str) -> None:
        for cb in listeners:
            try:
                cb(kind, target, reason)
            except Exception:
                # Listener isolation: revocation state is already durable in memory.
                pass

    def revoke(
        self,
        grant_id: str,
        *,
        plugin_id: str | None = None,
        reason: str = "grant_revoked",
        now: datetime | None = None,
    ) -> RevocationReport:
        """Immediately revoke grant_id, signal active calls, and reconcile dispatched mutations as UNKNOWN."""
        now_iso = _utc_now_iso(now)
        with self._lock:
            self._revoked_grants[grant_id] = reason
            if plugin_id is not None:
                self._revoked_plugins.add(plugin_id)
            to_cancel, cancelled_ids, unknown_recs = self._fence_matching_calls_locked(
                lambda h: h.grant_id == grant_id,
                reason=reason,
                now_iso=now_iso,
            )
            listeners = list(self._listeners)
        for handle in to_cancel:
            handle.trigger_cancel()
        self._notify_listeners(listeners, "grant_revoked", grant_id, reason)
        return RevocationReport(
            action="revoke",
            target=grant_id,
            reason=reason,
            revoked_at=now_iso,
            cancelled_call_ids=tuple(cancelled_ids),
            unknown_records=tuple(unknown_recs),
            projection_flags=("revoked",),
        )

    def disable(
        self,
        plugin_id: str,
        *,
        reason: str = "plugin_disabled",
        now: datetime | None = None,
    ) -> RevocationReport:
        """Immediately disable plugin_id, fence future calls, and reconcile dispatched active calls."""
        now_iso = _utc_now_iso(now)
        with self._lock:
            self._disabled_plugins[plugin_id] = reason
            to_cancel, cancelled_ids, unknown_recs = self._fence_matching_calls_locked(
                lambda h: h.plugin_id == plugin_id,
                reason=reason,
                now_iso=now_iso,
            )
            listeners = list(self._listeners)
        for handle in to_cancel:
            handle.trigger_cancel()
        self._notify_listeners(listeners, "plugin_disabled", plugin_id, reason)
        return RevocationReport(
            action="disable",
            target=plugin_id,
            reason=reason,
            revoked_at=now_iso,
            cancelled_call_ids=tuple(cancelled_ids),
            unknown_records=tuple(unknown_recs),
            projection_flags=("revoked",),
        )

    def re_enable_plugin(self, plugin_id: str) -> None:
        """Re-enable plugin for NEW grants/generations only; revoked grants are NEVER resurrected."""
        with self._lock:
            self._disabled_plugins.pop(plugin_id, None)
            self._revoked_plugins.discard(plugin_id)

    def fence_generation(
        self,
        installation_id: str,
        fenced_through_generation: int,
        *,
        reason: str = "generation_fenced",
        now: datetime | None = None,
    ) -> RevocationReport:
        """Fence all generations <= fenced_through_generation for installation_id."""
        now_iso = _utc_now_iso(now)
        with self._lock:
            prev = self._fenced_generations.get(installation_id, 0)
            new_fence = max(prev, fenced_through_generation)
            self._fenced_generations[installation_id] = new_fence
            to_cancel, cancelled_ids, unknown_recs = self._fence_matching_calls_locked(
                lambda h: h.installation_id == installation_id and h.generation <= new_fence,
                reason=reason,
                now_iso=now_iso,
            )
            listeners = list(self._listeners)
        for handle in to_cancel:
            handle.trigger_cancel()
        self._notify_listeners(listeners, "generation_fenced", installation_id, reason)
        return RevocationReport(
            action="fence_generation",
            target=f"{installation_id}@{new_fence}",
            reason=reason,
            revoked_at=now_iso,
            cancelled_call_ids=tuple(cancelled_ids),
            unknown_records=tuple(unknown_recs),
            projection_flags=("revoked",),
        )

    def complete_call(self, call_id: str, *, apply_trusted_mutation: Callable[[], object] | None = None):
        """Finalize an in-flight call, blocking stale responses from mutating trusted state.

        - If the call was fenced after remote dispatch: raises E_UNKNOWN_SIDE_EFFECT with the
          reconciliation record (never falsely claiming rollback or committing stale state).
        - If the call was fenced before dispatch: raises E_GRANT_REVOKED and never calls
          apply_trusted_mutation.
        - Otherwise commits apply_trusted_mutation (if provided) and marks the call completed.
        """
        with self._lock:
            handle = self._active_calls.pop(call_id, None)
            if handle is None:
                raise PluginContractError("E_GRANT_REVOKED", f"Unknown or already finalized call {call_id!r}")
            handle.completed = True

            # Re-verify current revocation state at delivery/finalization boundary.
            fenced_now = handle.fenced
            reason = handle.fence_reason
            if not fenced_now:
                if handle.grant_id in self._revoked_grants:
                    fenced_now = True
                    reason = self._revoked_grants[handle.grant_id]
                elif handle.plugin_id in self._disabled_plugins:
                    fenced_now = True
                    reason = self._disabled_plugins[handle.plugin_id]
                elif handle.generation <= self._fenced_generations.get(handle.installation_id, 0):
                    fenced_now = True
                    reason = "generation_fenced"

            if fenced_now:
                if handle.dispatched:
                    rec = handle.reconciliation_record
                    if rec is None:
                        rec = ReconciliationRecord(
                            record_id=f"recon-{uuid.uuid4().hex[:16]}",
                            call_id=handle.call_id,
                            installation_id=handle.installation_id,
                            plugin_id=handle.plugin_id,
                            grant_id=handle.grant_id,
                            generation=handle.generation,
                            raw_provider_id=handle.raw_provider_id,
                            raw_server_id=handle.raw_server_id,
                            raw_tool_name=handle.raw_tool_name,
                            reason=reason or "grant_revoked",
                            status="unknown",
                            error_code="E_UNKNOWN_SIDE_EFFECT",
                            mutating=handle.mutating,
                            dispatched=True,
                            rollback_claimed=False,
                            recorded_at=_utc_now_iso(),
                        )
                        handle.reconciliation_record = rec
                        self._reconciliation_records.append(rec)
                    handle.outcome = "unknown"
                    raise PluginContractError(
                        "E_UNKNOWN_SIDE_EFFECT",
                        "Grant or plugin was revoked while remote call was in flight; outcome is UNKNOWN and requires reconciliation",
                        details={
                            "call_id": handle.call_id,
                            "reconciliation_id": rec.record_id,
                            "status": "unknown",
                            "rollback_claimed": False,
                            "mutating": handle.mutating,
                        },
                    )
                handle.outcome = "cancelled"
                raise PluginContractError(
                    "E_GRANT_REVOKED",
                    "Stale response discarded after revocation; trusted state was not mutated",
                    details={"call_id": handle.call_id, "reason": reason or "grant_revoked"},
                )

            handle.outcome = "completed"
            if apply_trusted_mutation is not None:
                return apply_trusted_mutation()
            return None

    def finalize_unknown(
        self,
        call_id: str,
        *,
        reason: str = "unknown_side_effect",
        now: datetime | None = None,
    ) -> ReconciliationRecord | None:
        """Remove an in-flight call and idempotently record ReconciliationRecord(status='unknown')."""
        now_iso = _utc_now_iso(now)
        with self._lock:
            handle = self._active_calls.pop(call_id, None)
            if handle is None:
                for rec in reversed(self._reconciliation_records):
                    if rec.call_id == call_id:
                        return rec
                return None
            handle.completed = True
            handle.outcome = "unknown"
            if handle.reconciliation_record is not None:
                return handle.reconciliation_record
            rec = ReconciliationRecord(
                record_id=f"recon-{uuid.uuid4().hex[:16]}",
                call_id=handle.call_id,
                installation_id=handle.installation_id,
                plugin_id=handle.plugin_id,
                grant_id=handle.grant_id,
                generation=handle.generation,
                raw_provider_id=handle.raw_provider_id,
                raw_server_id=handle.raw_server_id,
                raw_tool_name=handle.raw_tool_name,
                reason=handle.fence_reason or reason,
                status="unknown",
                error_code="E_UNKNOWN_SIDE_EFFECT",
                mutating=handle.mutating,
                dispatched=True,
                rollback_claimed=False,
                recorded_at=now_iso,
            )
            handle.reconciliation_record = rec
            self._reconciliation_records.append(rec)
            return rec

    def abort_call(self, call_id: str) -> None:
        """Remove an in-flight call on local transport/pre-dispatch error."""
        with self._lock:
            handle = self._active_calls.pop(call_id, None)
            if handle is not None:
                handle.completed = True
                if handle.outcome == "running":
                    handle.outcome = "cancelled"

    def active_calls(
        self,
        *,
        installation_id: str | None = None,
        grant_id: str | None = None,
        generation: int | None = None,
    ) -> tuple[InFlightCallHandle, ...]:
        with self._lock:
            out = []
            for handle in self._active_calls.values():
                if installation_id is not None and handle.installation_id != installation_id:
                    continue
                if grant_id is not None and handle.grant_id != grant_id:
                    continue
                if generation is not None and handle.generation != generation:
                    continue
                out.append(handle)
            return tuple(out)

    def reconciliation_records(
        self,
        *,
        plugin_id: str | None = None,
        grant_id: str | None = None,
        installation_id: str | None = None,
    ) -> tuple[ReconciliationRecord, ...]:
        with self._lock:
            out = []
            for rec in self._reconciliation_records:
                if plugin_id is not None and rec.plugin_id != plugin_id:
                    continue
                if grant_id is not None and rec.grant_id != grant_id:
                    continue
                if installation_id is not None and rec.installation_id != installation_id:
                    continue
                out.append(rec)
            return tuple(out)

    def export_fence_state(self) -> dict:
        """Export monotonic fence & revocation state for restart non-resurrection."""
        with self._lock:
            return {
                "revoked_grants": dict(self._revoked_grants),
                "disabled_plugins": dict(self._disabled_plugins),
                "fenced_generations": dict(self._fenced_generations),
            }

    def restore_fence_state(self, state: dict) -> None:
        """Restore persisted revocation & generation fence state across restarts."""
        with self._lock:
            for gid, reason in (state.get("revoked_grants") or {}).items():
                self._revoked_grants[gid] = str(reason)
            for pid, reason in (state.get("disabled_plugins") or {}).items():
                self._disabled_plugins[pid] = str(reason)
            for iid, gen in (state.get("fenced_generations") or {}).items():
                prev = self._fenced_generations.get(iid, 0)
                self._fenced_generations[iid] = max(prev, int(gen))
