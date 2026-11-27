"""Continuous delegation & scheduled routine handoff with SINGLE scheduler ownership (V17M-W02).

Invariants (SEAM-V17M / Acceptance A08):
- Preserves original triggers, cron/interval schedules, timezones, conditions, deadlines
  (never extending an expired deadline!), and last execution receipts (`run_id`, `status`,
  `terminal_at`, `receipt_ref`).
- SINGLE scheduler ownership: `source_scheduler_active` and `target_scheduler_enabled` MUST
  NEVER both be `True` simultaneously (`E_DUPLICATE_SCHEDULER_OWNER`).
- Migration `plan` and `apply` stage imported routines in paused/handoff-pending mode by default
  (`target_scheduler_enabled=False`) so importing NEVER causes duplicate cron runs on old + new hosts.
- Unknown in-flight effects (`status == "unknown"` or `in_flight == True`) block automatic
  target activation (`E_UNKNOWN_SIDE_EFFECT`) until explicitly reconciled.
- Rollback disables/removes only newly staged target routines and NEVER activates both hosts.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .models import (
    MigrationItem,
    PersonalMigrationError,
    assert_zero_secrets,
    scrub_config_object,
    slugify_plugin_segment,
    utc_now_iso,
)

ALLOWED_ROUTINE_OWNERS = frozenset(("source", "target_mimi", "paused_none"))
ALLOWED_HANDOFF_STATES = frozenset((
    "staged_source_active",
    "staged_paused",
    "active_on_mimi",
    "blocked_unknown_effect",
    "expired_deadline",
    "conflict_duplicate_owner",
))


def assert_single_scheduler_owner(
    source_scheduler_active: bool,
    target_scheduler_enabled: bool,
    *,
    path: str = "$.routine",
) -> None:
    """Enforce the hard invariant that old and new schedulers are NEVER enabled simultaneously."""
    if bool(source_scheduler_active) and bool(target_scheduler_enabled):
        raise PersonalMigrationError(
            "E_DUPLICATE_SCHEDULER_OWNER",
            "Single scheduler ownership violation: target Mimi scheduler cannot be enabled while source host scheduler is still active",
            path=path,
        )


def _is_deadline_expired(deadline_iso: str | None, now_iso: str) -> bool:
    if not deadline_iso or not isinstance(deadline_iso, str):
        return False
    try:
        dl = datetime.fromisoformat(deadline_iso.replace("Z", "+00:00"))
        now = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
        if dl.tzinfo is None:
            dl = dl.replace(tzinfo=timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now >= dl
    except ValueError:
        return False


@dataclass(frozen=True)
class RoutineHandoffRecord:
    routine_id: str
    item_id: str
    source_client: str
    name: str
    scope: str
    account: str | None
    schedule: str
    timezone: str
    trigger: dict[str, Any]
    conditions: tuple[Any, ...] = ()
    deadline: str | None = None
    last_receipt: dict[str, Any] | None = None
    source_scheduler_active: bool = True
    target_scheduler_enabled: bool = False
    active_owner: str = "source"
    handoff_state: str = "staged_source_active"
    has_unknown_effect: bool = False
    reconcile_required: bool = False
    target_plugin_id: str | None = None
    blocker: str | None = None
    rollback: str = "disable_and_remove_target_routine_preserve_single_owner"
    updated_at: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        if isinstance(self.conditions, list):
            object.__setattr__(self, "conditions", tuple(self.conditions))
        assert_single_scheduler_owner(
            self.source_scheduler_active,
            self.target_scheduler_enabled,
            path=f"$.routines[{self.routine_id}]",
        )
        if self.active_owner not in ALLOWED_ROUTINE_OWNERS:
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"Invalid routine active_owner {self.active_owner!r}",
                path=f"$.routines[{self.routine_id}].active_owner",
            )
        if self.target_scheduler_enabled and self.active_owner != "target_mimi":
            raise PersonalMigrationError(
                "E_DUPLICATE_SCHEDULER_OWNER",
                "target_scheduler_enabled=True requires active_owner=='target_mimi'",
                path=f"$.routines[{self.routine_id}]",
            )
        if self.source_scheduler_active and self.active_owner != "source":
            raise PersonalMigrationError(
                "E_DUPLICATE_SCHEDULER_OWNER",
                "source_scheduler_active=True requires active_owner=='source'",
                path=f"$.routines[{self.routine_id}]",
            )
        if self.handoff_state not in ALLOWED_HANDOFF_STATES:
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"Invalid routine handoff_state {self.handoff_state!r}",
                path=f"$.routines[{self.routine_id}].handoff_state",
            )
        assert_zero_secrets(self.trigger, f"$.routines[{self.routine_id}].trigger")
        if self.last_receipt is not None:
            assert_zero_secrets(self.last_receipt, f"$.routines[{self.routine_id}].last_receipt")

    def to_dict(self) -> dict[str, Any]:
        return {
            "routine_id": self.routine_id,
            "item_id": self.item_id,
            "source_client": self.source_client,
            "name": self.name,
            "scope": self.scope,
            "account": self.account,
            "schedule": self.schedule,
            "timezone": self.timezone,
            "trigger": dict(self.trigger),
            "conditions": list(self.conditions),
            "deadline": self.deadline,
            "last_receipt": dict(self.last_receipt) if isinstance(self.last_receipt, Mapping) else None,
            "source_scheduler_active": self.source_scheduler_active,
            "target_scheduler_enabled": self.target_scheduler_enabled,
            "active_owner": self.active_owner,
            "handoff_state": self.handoff_state,
            "has_unknown_effect": self.has_unknown_effect,
            "reconcile_required": self.reconcile_required,
            "target_plugin_id": self.target_plugin_id,
            "blocker": self.blocker,
            "rollback": self.rollback,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RoutineHandoffRecord":
        if not isinstance(payload, Mapping):
            raise PersonalMigrationError("E_BAD_MANIFEST", "RoutineHandoffRecord must be an object")
        return cls(
            routine_id=str(payload["routine_id"]),
            item_id=str(payload["item_id"]),
            source_client=str(payload["source_client"]),
            name=str(payload["name"]),
            scope=str(payload.get("scope") or "user"),
            account=payload.get("account"),
            schedule=str(payload.get("schedule") or ""),
            timezone=str(payload.get("timezone") or "UTC"),
            trigger=dict(payload.get("trigger") or {}),
            conditions=tuple(payload.get("conditions") or ()),
            deadline=payload.get("deadline"),
            last_receipt=dict(payload["last_receipt"]) if isinstance(payload.get("last_receipt"), Mapping) else None,
            source_scheduler_active=bool(payload.get("source_scheduler_active", False)),
            target_scheduler_enabled=bool(payload.get("target_scheduler_enabled", False)),
            active_owner=str(payload.get("active_owner") or "paused_none"),
            handoff_state=str(payload.get("handoff_state") or "staged_paused"),
            has_unknown_effect=bool(payload.get("has_unknown_effect", False)),
            reconcile_required=bool(payload.get("reconcile_required", False)),
            target_plugin_id=payload.get("target_plugin_id"),
            blocker=payload.get("blocker"),
            rollback=str(payload.get("rollback") or "disable_and_remove_target_routine_preserve_single_owner"),
            updated_at=str(payload.get("updated_at") or utc_now_iso()),
        )


def build_routine_handoff(
    item: MigrationItem | Mapping[str, Any],
    *,
    activate_target: bool = False,
    source_quiesced_confirmed: bool = False,
    now_iso: str | None = None,
) -> RoutineHandoffRecord:
    """Map a discovered routine `MigrationItem` into a single-owner `RoutineHandoffRecord`.

    NEVER auto-enables duplicate scheduled execution!
    """
    mig_item = item if isinstance(item, MigrationItem) else MigrationItem.from_dict(item)
    now = now_iso or utc_now_iso()
    cfg, _, _ = scrub_config_object(mig_item.sanitized_config, path="$.routine_config")
    job_slug = slugify_plugin_segment(str(cfg.get("job_id") or mig_item.name), fallback="routine", max_len=44)
    routine_id = f"routine:{mig_item.source_client}:{mig_item.scope}:{job_slug}"

    schedule = str(cfg.get("schedule") or "").strip()
    tz_name = str(cfg.get("timezone") or "UTC").strip() or "UTC"
    raw_trigger = cfg.get("trigger")
    trigger = dict(raw_trigger) if isinstance(raw_trigger, Mapping) else {"kind": "cron", "expression": schedule}
    conditions = tuple(cfg.get("conditions") or ())
    deadline = str(cfg["deadline"]) if cfg.get("deadline") else None

    raw_receipt = cfg.get("last_receipt")
    last_receipt: dict[str, Any] | None = None
    has_unknown = False
    if isinstance(raw_receipt, Mapping):
        last_receipt = {
            "run_id": raw_receipt.get("run_id"),
            "status": str(raw_receipt.get("status") or "unknown"),
            "terminal_at": raw_receipt.get("terminal_at"),
            "receipt_ref": raw_receipt.get("receipt_ref"),
        }
        if last_receipt["status"].lower() in ("unknown", "in_flight", "running"):
            has_unknown = True
    if bool(cfg.get("in_flight")) or bool(cfg.get("has_unknown_effect")):
        has_unknown = True

    observed_source_active = bool(cfg.get("source_scheduler_active", True))
    eff_source_active = False if source_quiesced_confirmed else observed_source_active
    deadline_expired = _is_deadline_expired(deadline, now)

    if activate_target:
        if eff_source_active:
            raise PersonalMigrationError(
                "E_DUPLICATE_SCHEDULER_OWNER",
                f"Cannot enable migrated routine {routine_id!r} on Mimi while source scheduler ({mig_item.source_client}) is still active; quiesce source host first",
                path=f"$.routines[{routine_id}]",
            )
        if has_unknown:
            raise PersonalMigrationError(
                "E_UNKNOWN_SIDE_EFFECT",
                f"Cannot enable migrated routine {routine_id!r} while last execution outcome is UNKNOWN/in-flight; reconcile receipt first",
                path=f"$.routines[{routine_id}]",
            )
        if deadline_expired:
            raise PersonalMigrationError(
                "E_DEADLINE",
                f"Cannot enable migrated routine {routine_id!r}: original deadline {deadline} has already expired (deadlines are never auto-extended)",
                path=f"$.routines[{routine_id}]",
            )
        target_enabled = True
        active_owner = "target_mimi"
        handoff_state = "active_on_mimi"
        blocker = None
    else:
        target_enabled = False
        active_owner = "source" if eff_source_active else "paused_none"
        if has_unknown:
            handoff_state = "blocked_unknown_effect"
            blocker = "Last execution receipt is UNKNOWN/in-flight; automatic re-trigger blocked until reconciled"
        elif deadline_expired:
            handoff_state = "expired_deadline"
            blocker = f"Original routine deadline ({deadline}) expired; preserved read-only without extension"
        elif eff_source_active:
            handoff_state = "staged_source_active"
            blocker = f"Source scheduler ({mig_item.source_client}) remains sole active owner until explicitly paused and handed over"
        else:
            handoff_state = "staged_paused"
            blocker = None

    return RoutineHandoffRecord(
        routine_id=routine_id,
        item_id=mig_item.item_id,
        source_client=mig_item.source_client,
        name=mig_item.name,
        scope=mig_item.scope,
        account=mig_item.account,
        schedule=schedule,
        timezone=tz_name,
        trigger=trigger,
        conditions=conditions,
        deadline=deadline,
        last_receipt=last_receipt,
        source_scheduler_active=eff_source_active,
        target_scheduler_enabled=target_enabled,
        active_owner=active_owner,
        handoff_state=handoff_state,
        has_unknown_effect=has_unknown,
        reconcile_required=has_unknown,
        target_plugin_id=mig_item.target_plugin_id,
        blocker=blocker,
        updated_at=now,
    )


def plan_routine_handoffs(
    items: Sequence[MigrationItem],
    *,
    existing_routines: Mapping[str, Mapping[str, Any]] | None = None,
    now_iso: str | None = None,
) -> list[RoutineHandoffRecord]:
    """Build deterministic dry-run routine handoff previews (always `target_scheduler_enabled=False`)."""
    existing_map = dict(existing_routines or {})
    records: list[RoutineHandoffRecord] = []
    for item in items:
        if item.kind != "routine" or item.status == "unmigratable":
            continue
        rec = build_routine_handoff(item, activate_target=False, source_quiesced_confirmed=False, now_iso=now_iso)
        existing = existing_map.get(rec.routine_id)
        if isinstance(existing, Mapping) and existing.get("target_scheduler_enabled") and rec.source_scheduler_active:
            rec = RoutineHandoffRecord(
                **{
                    **rec.to_dict(),
                    "target_scheduler_enabled": False,
                    "handoff_state": "conflict_duplicate_owner",
                    "blocker": "Existing target routine is already active while source scheduler is also active; resolve duplicate owner before handoff",
                }
            )
        records.append(rec)
    return records


def transition_routine_owner(
    record: RoutineHandoffRecord,
    *,
    target_enabled: bool,
    source_quiesced_confirmed: bool = False,
    reconciled_receipt: Mapping[str, Any] | None = None,
    now_iso: str | None = None,
) -> RoutineHandoffRecord:
    """Explicitly transfer or pause scheduler ownership with strict single-owner & unknown-effect fencing."""
    now = now_iso or utc_now_iso()
    eff_receipt = dict(reconciled_receipt) if isinstance(reconciled_receipt, Mapping) else record.last_receipt
    eff_unknown = record.has_unknown_effect
    if isinstance(reconciled_receipt, Mapping) and str(reconciled_receipt.get("status") or "").lower() in (
        "succeeded",
        "failed",
        "cancelled",
    ):
        eff_unknown = False

    eff_source_active = False if source_quiesced_confirmed else record.source_scheduler_active
    if target_enabled:
        assert_single_scheduler_owner(eff_source_active, True, path=f"$.routines[{record.routine_id}]")
        if eff_unknown:
            raise PersonalMigrationError(
                "E_UNKNOWN_SIDE_EFFECT",
                f"Routine {record.routine_id!r} has unresolved UNKNOWN effect; reconcile before enabling target scheduler",
                path=f"$.routines[{record.routine_id}]",
            )
        if _is_deadline_expired(record.deadline, now):
            raise PersonalMigrationError(
                "E_DEADLINE",
                f"Routine {record.routine_id!r} deadline ({record.deadline}) has expired and cannot be extended",
                path=f"$.routines[{record.routine_id}]",
            )
        return RoutineHandoffRecord(
            **{
                **record.to_dict(),
                "last_receipt": eff_receipt,
                "source_scheduler_active": False,
                "target_scheduler_enabled": True,
                "active_owner": "target_mimi",
                "handoff_state": "active_on_mimi",
                "has_unknown_effect": False,
                "reconcile_required": False,
                "blocker": None,
                "updated_at": now,
            }
        )

    return RoutineHandoffRecord(
        **{
            **record.to_dict(),
            "last_receipt": eff_receipt,
            "source_scheduler_active": eff_source_active,
            "target_scheduler_enabled": False,
            "active_owner": "source" if eff_source_active else "paused_none",
            "handoff_state": "staged_source_active" if eff_source_active else "staged_paused",
            "has_unknown_effect": eff_unknown,
            "reconcile_required": eff_unknown,
            "updated_at": now,
        }
    )


def rollback_routine_handoff(
    record: RoutineHandoffRecord,
    *,
    pre_existing: RoutineHandoffRecord | Mapping[str, Any] | None = None,
) -> RoutineHandoffRecord | None:
    """Safely roll back a newly created routine handoff without ever enabling both schedulers."""
    if pre_existing is not None:
        restored = pre_existing if isinstance(pre_existing, RoutineHandoffRecord) else RoutineHandoffRecord.from_dict(pre_existing)
        assert_single_scheduler_owner(restored.source_scheduler_active, restored.target_scheduler_enabled)
        return restored
    # Newly created staged routine is removed cleanly (returns None; never activates duplicate schedulers)
    return None
