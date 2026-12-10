"""Deterministic dry-run migration planner with `(identity, account, scope, config)` diffing (V17M-W02).

Guarantees:
- Zero side effects / zero writes during `plan_migration`.
- Deterministic `plan_digest` (`sha256:...`) and stable operation ordering.
- Duplicate & conflict detection keyed by `(identity, account, scope, config)`:
  - Exact compatible match (within selection or against already-installed gateway plugin) ->
    `deduplicate` / `noop_existing` (idempotent, never creates duplicates).
  - Conflicting `(account, config)` on the same target name/plugin within `(identity, scope)` or
    against a pre-existing connection -> `conflict_blocked` with explicit `PlanConflict` (never
    overwrites pre-existing connections unless explicitly resolved via `skip` / `keep_existing` / `alias`).
- Groups `reauth_required` items cleanly by `(provider, account, scope)` (`reauth_groups`).
- Retains all `unmigratable` proprietary capabilities and unknown configs in `coverage.coverage_denominator`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .models import (
    CoverageSummary,
    MIGRATION_CONTRACT_VERSION,
    MigrationItem,
    PersonalMigrationError,
    ScanReport,
    build_migrated_plugin_id,
    canonical_json_sha256,
    compute_coverage_summary,
    resolve_caller_identity,
    resolve_destination_route,
    utc_now_iso,
)
from .routine_handoff import RoutineHandoffRecord, plan_routine_handoffs


def _inspect_existing_gateway_plugins(gateway: Any, identity: Any) -> dict[str, dict[str, Any]]:
    """Read existing gateway installations strictly through W01 public `get_status` / `list_catalog` ports."""
    if gateway is None:
        return {}
    by_pid: dict[str, dict[str, Any]] = {}
    if hasattr(gateway, "get_status"):
        st = gateway.get_status(identity)
        for p in st.get("plugins") or ():
            if isinstance(p, Mapping) and p.get("plugin_id"):
                by_pid[str(p["plugin_id"])] = dict(p)
    if hasattr(gateway, "list_catalog"):
        cat = gateway.list_catalog(identity, include_capabilities=True)
        for p in cat.get("plugins") or ():
            if isinstance(p, Mapping) and p.get("plugin_id"):
                pid = str(p["plugin_id"])
                by_pid[pid] = {**p, **by_pid.get(pid, {})}
    return by_pid


@dataclass(frozen=True)
class PlanConflict:
    conflict_id: str
    conflict_kind: str
    item_id: str
    conflicting_with: str
    target_plugin_id: str
    scope: str
    account: str
    message: str
    resolution_options: tuple[str, ...] = ("keep_existing", "alias", "skip")

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "conflict_kind": self.conflict_kind,
            "item_id": self.item_id,
            "conflicting_with": self.conflicting_with,
            "target_plugin_id": self.target_plugin_id,
            "scope": self.scope,
            "account": self.account,
            "message": self.message,
            "resolution_options": list(self.resolution_options),
        }


@dataclass(frozen=True)
class ReauthGroup:
    group_key: str
    provider: str
    account: str
    scope: str
    item_ids: tuple[str, ...]
    item_names: tuple[str, ...]
    redacted_secret_keys: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_key": self.group_key,
            "provider": self.provider,
            "account": self.account,
            "scope": self.scope,
            "item_ids": list(self.item_ids),
            "item_names": list(self.item_names),
            "redacted_secret_keys": list(self.redacted_secret_keys),
        }


@dataclass(frozen=True)
class PlannedOperation:
    op_id: str
    item_id: str
    action: str  # "create" | "noop_existing" | "deduplicate" | "conflict_blocked" | "blocked_unmigratable" | "skipped"
    target_plugin_id: str | None
    identity_key: str
    account: str
    scope: str
    config_fingerprint: str
    dedup_tuple_key: str
    source_client: str
    kind: str
    name: str
    version: str
    provider: str
    auth_requirement: str
    credential_ref: str | None
    migration_method: str
    history_mode: str
    duplicate_of: str | None = None
    conflict_id: str | None = None
    reason: str | None = None
    item_snapshot: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "op_id": self.op_id,
            "item_id": self.item_id,
            "action": self.action,
            "target_plugin_id": self.target_plugin_id,
            "identity_key": self.identity_key,
            "account": self.account,
            "scope": self.scope,
            "config_fingerprint": self.config_fingerprint,
            "dedup_tuple_key": self.dedup_tuple_key,
            "source_client": self.source_client,
            "kind": self.kind,
            "name": self.name,
            "version": self.version,
            "provider": self.provider,
            "auth_requirement": self.auth_requirement,
            "credential_ref": self.credential_ref,
            "migration_method": self.migration_method,
            "history_mode": self.history_mode,
            "duplicate_of": self.duplicate_of,
            "conflict_id": self.conflict_id,
            "reason": self.reason,
            "item_snapshot": dict(self.item_snapshot) if isinstance(self.item_snapshot, Mapping) else None,
        }


@dataclass(frozen=True)
class MigrationPlan:
    plan_id: str
    plan_digest: str
    idempotency_key: str
    created_at: str
    identity: dict[str, Any]
    scan_id: str
    scan_digest: str
    selected_ids: tuple[str, ...]
    operations: tuple[PlannedOperation, ...]
    conflicts: tuple[PlanConflict, ...]
    reauth_groups: tuple[ReauthGroup, ...]
    routine_handoffs: tuple[RoutineHandoffRecord, ...]
    coverage: CoverageSummary
    can_apply: bool

    def to_dict(self) -> dict[str, Any]:
        action_counts: dict[str, int] = {}
        destination_counts: dict[str, int] = {
            "chat_history": 0,
            "library": 0,
            "memory_management": 0,
            "capability_center": 0,
        }
        for op in self.operations:
            action_counts[op.action] = action_counts.get(op.action, 0) + 1
            if op.action in ("create", "noop_existing", "deduplicate"):
                route = resolve_destination_route(op.kind, op.item_snapshot.get("sanitized_config") if op.item_snapshot else None)
                destination_counts[route] = destination_counts.get(route, 0) + 1
        return {
            "contract_version": MIGRATION_CONTRACT_VERSION,
            "plan_id": self.plan_id,
            "plan_digest": self.plan_digest,
            "idempotency_key": self.idempotency_key,
            "created_at": self.created_at,
            "identity": dict(self.identity),
            "scan_id": self.scan_id,
            "scan_digest": self.scan_digest,
            "selected_ids": list(self.selected_ids),
            "operations": [op.to_dict() for op in self.operations],
            "diff_summary": {
                "selected_count": len(self.selected_ids),
                "create_count": action_counts.get("create", 0),
                "noop_existing_count": action_counts.get("noop_existing", 0),
                "deduplicate_count": action_counts.get("deduplicate", 0),
                "conflict_count": len(self.conflicts),
                "blocked_unmigratable_count": action_counts.get("blocked_unmigratable", 0),
                "reauth_group_count": len(self.reauth_groups),
                "routine_handoff_count": len(self.routine_handoffs),
                "action_counts": action_counts,
                "destination_counts": destination_counts,
            },
            "conflicts": [c.to_dict() for c in self.conflicts],
            "reauth_groups": [g.to_dict() for g in self.reauth_groups],
            "routine_handoffs": [r.to_dict() for r in self.routine_handoffs],
            "coverage": self.coverage.to_dict(),
            "can_apply": self.can_apply,
        }


def _canonical_logical_slot(item: MigrationItem) -> str:
    """Slot key within `(identity, scope)` where two items compete for the same logical capability/name."""
    if item.kind in ("attachment", "agent_history", "memory_entry"):
        ext = ""
        if isinstance(item.sanitized_config, Mapping):
            ext = str(item.sanitized_config.get("external_id") or item.sanitized_config.get("source_ref") or "")
        return f"{item.kind}:{item.source_client}:{ext or item.item_id}"
    return f"{item.kind}:{item.name.strip().lower()}"


def plan_migration(
    identity: Any,
    scan_report: ScanReport | Mapping[str, Any],
    selected_ids: Sequence[str] | None = None,
    *,
    gateway: Any | None = None,
    existing_routines: Mapping[str, Mapping[str, Any]] | None = None,
    known_plugin_origins: Mapping[str, Mapping[str, Any]] | None = None,
    resolutions: Mapping[str, str] | None = None,
    idempotency_key: str | None = None,
) -> MigrationPlan:
    """Generate a deterministic dry-run migration diff plan with conflict/duplicate & re-auth grouping."""
    norm_identity = resolve_caller_identity(identity)
    identity_key = norm_identity["identity_key"]
    default_account = norm_identity["account"]

    report = scan_report if isinstance(scan_report, ScanReport) else ScanReport.from_dict(scan_report)
    items_by_id = {it.item_id: it for it in report.items}

    if selected_ids is None:
        # Default selection: all importable items (unmigratable stay visible in coverage.unmigratable_gaps)
        chosen_ids = tuple(it.item_id for it in report.items if it.status != "unmigratable")
    else:
        seen_sel: set[str] = set()
        ordered_sel: list[str] = []
        for raw_id in selected_ids:
            sid = str(raw_id or "").strip()
            if not sid:
                continue
            if sid not in items_by_id:
                raise PersonalMigrationError(
                    "E_ITEM_NOT_FOUND",
                    f"Selected migration item_id {sid!r} does not exist in scan report",
                    path="$.selected_ids",
                )
            if sid not in seen_sel:
                seen_sel.add(sid)
                ordered_sel.append(sid)
        chosen_ids = tuple(ordered_sel)

    resolutions_map = {str(k): str(v) for k, v in (resolutions or {}).items()}
    if known_plugin_origins is None and gateway is not None:
        from .applier import _manager_for_gateway

        known_plugin_origins = _manager_for_gateway(gateway, None).get_plugin_origins(identity)
    origins_lookup = dict(known_plugin_origins or {})
    existing_plugins = _inspect_existing_gateway_plugins(gateway, identity)
    existing_plugins = {
        pid: info for pid, info in existing_plugins.items()
        if not pid.startswith("mig.") or pid in origins_lookup
    }
    owner_segment = canonical_json_sha256(identity_key)[7:23]

    # Index existing gateway plugins by plugin_id and by logical `(identity_key, scope, kind:name)` if tagged
    existing_by_slot: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for pid, pinfo in existing_plugins.items():
        # Check if an existing connection/plugin matches raw_server_id or plugin_id
        raw_srv = str(pinfo.get("raw_server_id") or "").strip().lower()
        if raw_srv:
            existing_by_slot.setdefault(("user", f"mcp_server:{raw_srv}"), (pid, pinfo))
            existing_by_slot.setdefault(("project", f"mcp_server:{raw_srv}"), (pid, pinfo))
            existing_by_slot.setdefault(("profile", f"mcp_server:{raw_srv}"), (pid, pinfo))

    operations: list[PlannedOperation] = []
    conflicts: list[PlanConflict] = []
    selected_routine_items: list[MigrationItem] = []

    # Track planned slots within this selection: `(identity_key, scope, logical_slot)` -> primary item info
    planned_slots: dict[tuple[str, str, str], tuple[MigrationItem, str, str | None]] = {}

    for item_id in chosen_ids:
        item = items_by_id[item_id]
        eff_account = str(item.account or default_account)
        dedup_tuple_key = f"{identity_key}|{eff_account}|{item.scope}|{item.config_fingerprint}"
        op_hash = canonical_json_sha256({"item_id": item.item_id, "dedup": dedup_tuple_key})[7:19]
        op_id = f"op-{op_hash}"

        resolution = resolutions_map.get(item.item_id)
        if resolution == "skip":
            operations.append(
                PlannedOperation(
                    op_id=op_id,
                    item_id=item.item_id,
                    action="skipped",
                    target_plugin_id=item.target_plugin_id,
                    identity_key=identity_key,
                    account=eff_account,
                    scope=item.scope,
                    config_fingerprint=item.config_fingerprint,
                    dedup_tuple_key=dedup_tuple_key,
                    source_client=item.source_client,
                    kind=item.kind,
                    name=item.name,
                    version=item.version,
                    provider=item.provider,
                    auth_requirement=item.auth_requirement,
                    credential_ref=item.credential_ref,
                    migration_method=item.migration_method,
                    history_mode=item.history_mode,
                    reason="Explicitly skipped by user resolution",
                    item_snapshot=item.to_dict(),
                )
            )
            continue

        if item.status == "unmigratable":
            operations.append(
                PlannedOperation(
                    op_id=op_id,
                    item_id=item.item_id,
                    action="blocked_unmigratable",
                    target_plugin_id=None,
                    identity_key=identity_key,
                    account=eff_account,
                    scope=item.scope,
                    config_fingerprint=item.config_fingerprint,
                    dedup_tuple_key=dedup_tuple_key,
                    source_client=item.source_client,
                    kind=item.kind,
                    name=item.name,
                    version=item.version,
                    provider=item.provider,
                    auth_requirement=item.auth_requirement,
                    credential_ref=item.credential_ref,
                    migration_method=item.migration_method,
                    history_mode=item.history_mode,
                    reason=item.blocker or "Capability is unmigratable",
                    item_snapshot=item.to_dict(),
                )
            )
            continue

        target_pid = item.target_plugin_id or build_migrated_plugin_id(
            item.source_client, item.scope, item.kind, item.name
        )
        if resolution == "alias":
            target_pid = build_migrated_plugin_id(
                item.source_client,
                item.scope,
                item.kind,
                f"{item.name}-{item.source_client}-{eff_account}",
            )
        route = resolve_destination_route(item.kind, item.sanitized_config)
        if route != "capability_center":
            target_pid = None
        elif target_pid.startswith("mig."):
            target_pid = f"mig.{owner_segment}.{target_pid[4:]}"

        # 1. Check against already-installed plugins in W01 UnifiedPluginGateway
        matched_origin_pid = None
        if target_pid in existing_plugins and target_pid in origins_lookup:
            matched_origin_pid = target_pid
        else:
            for cand_pid, cand_origin in origins_lookup.items():
                if cand_pid in existing_plugins and isinstance(cand_origin, Mapping) and cand_origin.get("item_id") == item.item_id:
                    matched_origin_pid = cand_pid
                    break

        if matched_origin_pid is not None:
            origin = origins_lookup.get(matched_origin_pid) or {}
            if (
                origin.get("identity_key") == identity_key
                and origin.get("account") == eff_account
                and origin.get("config_fingerprint") == item.config_fingerprint
            ):
                operations.append(
                    PlannedOperation(
                        op_id=op_id,
                        item_id=item.item_id,
                        action="noop_existing",
                        target_plugin_id=matched_origin_pid,
                        identity_key=identity_key,
                        account=eff_account,
                        scope=item.scope,
                        config_fingerprint=item.config_fingerprint,
                        dedup_tuple_key=dedup_tuple_key,
                        source_client=item.source_client,
                        kind=item.kind,
                        name=item.name,
                        version=item.version,
                        provider=item.provider,
                        auth_requirement=item.auth_requirement,
                        credential_ref=item.credential_ref,
                        migration_method=item.migration_method,
                        history_mode=item.history_mode,
                        duplicate_of=f"gateway:{matched_origin_pid}",
                        reason="Identical (identity, account, scope, config) already configured in gateway",
                        item_snapshot=item.to_dict(),
                    )
                )
                continue

        existing_exact = existing_plugins.get(target_pid)
        slot_key = _canonical_logical_slot(item)
        existing_slot_match = existing_by_slot.get((item.scope, slot_key))

        if existing_exact is not None:
            existing_ver = str(existing_exact.get("version") or existing_exact.get("active_version") or "")

            if resolution == "keep_existing":
                operations.append(
                    PlannedOperation(
                        op_id=op_id,
                        item_id=item.item_id,
                        action="noop_existing",
                        target_plugin_id=target_pid,
                        identity_key=identity_key,
                        account=eff_account,
                        scope=item.scope,
                        config_fingerprint=item.config_fingerprint,
                        dedup_tuple_key=dedup_tuple_key,
                        source_client=item.source_client,
                        kind=item.kind,
                        name=item.name,
                        version=item.version,
                        provider=item.provider,
                        auth_requirement=item.auth_requirement,
                        credential_ref=item.credential_ref,
                        migration_method=item.migration_method,
                        history_mode=item.history_mode,
                        duplicate_of=f"gateway:{target_pid}",
                        reason="Preserving pre-existing gateway connection per resolution",
                        item_snapshot=item.to_dict(),
                    )
                )
                continue

            # Pre-existing plugin at same ID with different config/account/owner -> conflict!
            conflict_id = f"conflict-{op_hash}"
            conflicts.append(
                PlanConflict(
                    conflict_id=conflict_id,
                    conflict_kind="existing_connection_conflict",
                    item_id=item.item_id,
                    conflicting_with=f"gateway:{target_pid}",
                    target_plugin_id=target_pid or "",
                    scope=item.scope,
                    account=eff_account,
                    message=(
                        f"Target plugin {target_pid!r} (v{existing_ver}) already exists with a different "
                        f"(identity, account, scope, config) binding; pre-existing connections are never overwritten silently."
                    ),
                )
            )
            operations.append(
                PlannedOperation(
                    op_id=op_id,
                    item_id=item.item_id,
                    action="conflict_blocked",
                    target_plugin_id=target_pid,
                    identity_key=identity_key,
                    account=eff_account,
                    scope=item.scope,
                    config_fingerprint=item.config_fingerprint,
                    dedup_tuple_key=dedup_tuple_key,
                    source_client=item.source_client,
                    kind=item.kind,
                    name=item.name,
                    version=item.version,
                    provider=item.provider,
                    auth_requirement=item.auth_requirement,
                    credential_ref=item.credential_ref,
                    migration_method=item.migration_method,
                    history_mode=item.history_mode,
                    conflict_id=conflict_id,
                    reason="Conflicts with pre-existing gateway installation",
                    item_snapshot=item.to_dict(),
                )
            )
            continue

        # Also check if a pre-existing non-migrated MCP server shares the same logical slot (`mcp_server:<name>`)
        if existing_slot_match is not None and resolution != "alias":
            ex_pid, _ = existing_slot_match
            if resolution == "keep_existing":
                operations.append(
                    PlannedOperation(
                        op_id=op_id,
                        item_id=item.item_id,
                        action="noop_existing",
                        target_plugin_id=ex_pid,
                        identity_key=identity_key,
                        account=eff_account,
                        scope=item.scope,
                        config_fingerprint=item.config_fingerprint,
                        dedup_tuple_key=dedup_tuple_key,
                        source_client=item.source_client,
                        kind=item.kind,
                        name=item.name,
                        version=item.version,
                        provider=item.provider,
                        auth_requirement=item.auth_requirement,
                        credential_ref=item.credential_ref,
                        migration_method=item.migration_method,
                        history_mode=item.history_mode,
                        duplicate_of=f"gateway:{ex_pid}",
                        reason="Preserving pre-existing connection on same server slot",
                        item_snapshot=item.to_dict(),
                    )
                )
                continue
            conflict_id = f"conflict-{op_hash}"
            conflicts.append(
                PlanConflict(
                    conflict_id=conflict_id,
                    conflict_kind="existing_connection_conflict",
                    item_id=item.item_id,
                    conflicting_with=f"gateway:{ex_pid}",
                    target_plugin_id=target_pid,
                    scope=item.scope,
                    account=eff_account,
                    message=(
                        f"Pre-existing connection {ex_pid!r} already serves {item.name!r} in scope {item.scope!r}; "
                        f"choose 'keep_existing' or 'alias' to avoid duplicate/conflicting server bindings."
                    ),
                )
            )
            operations.append(
                PlannedOperation(
                    op_id=op_id,
                    item_id=item.item_id,
                    action="conflict_blocked",
                    target_plugin_id=target_pid,
                    identity_key=identity_key,
                    account=eff_account,
                    scope=item.scope,
                    config_fingerprint=item.config_fingerprint,
                    dedup_tuple_key=dedup_tuple_key,
                    source_client=item.source_client,
                    kind=item.kind,
                    name=item.name,
                    version=item.version,
                    provider=item.provider,
                    auth_requirement=item.auth_requirement,
                    credential_ref=item.credential_ref,
                    migration_method=item.migration_method,
                    history_mode=item.history_mode,
                    conflict_id=conflict_id,
                    reason=f"Conflicts with pre-existing connection {ex_pid!r}",
                    item_snapshot=item.to_dict(),
                )
            )
            continue

        # 2. Check cross-client duplicate/conflict within current selection by `(identity_key, scope, slot_key)`
        selection_slot = (identity_key, item.scope, slot_key)
        if selection_slot in planned_slots and resolution != "alias":
            primary_item, primary_acct, primary_pid = planned_slots[selection_slot]
            if primary_acct == eff_account and primary_item.config_fingerprint == item.config_fingerprint:
                # Exact `(identity, account, scope, config)` match -> clean deduplication!
                operations.append(
                    PlannedOperation(
                        op_id=op_id,
                        item_id=item.item_id,
                        action="deduplicate",
                        target_plugin_id=primary_pid,
                        identity_key=identity_key,
                        account=eff_account,
                        scope=item.scope,
                        config_fingerprint=item.config_fingerprint,
                        dedup_tuple_key=dedup_tuple_key,
                        source_client=item.source_client,
                        kind=item.kind,
                        name=item.name,
                        version=item.version,
                        provider=item.provider,
                        auth_requirement=item.auth_requirement,
                        credential_ref=item.credential_ref,
                        migration_method=item.migration_method,
                        history_mode=item.history_mode,
                        duplicate_of=primary_item.item_id,
                        reason=(
                            f"Exact match on (identity={identity_key}, account={eff_account}, "
                            f"scope={item.scope}, config) with {primary_item.source_client}:{primary_item.name}"
                        ),
                        item_snapshot=item.to_dict(),
                    )
                )
                continue

            # Same `(identity, scope, name)` across clients, but DIFFERENT `account` or `config` -> conflict!
            mismatch_kind = "account_mismatch" if primary_acct != eff_account else "config_mismatch"
            conflict_id = f"conflict-{op_hash}"
            conflicts.append(
                PlanConflict(
                    conflict_id=conflict_id,
                    conflict_kind=mismatch_kind,
                    item_id=item.item_id,
                    conflicting_with=primary_item.item_id,
                    target_plugin_id=target_pid,
                    scope=item.scope,
                    account=eff_account,
                    message=(
                        f"Selected item {item.source_client}:{item.name} collides with "
                        f"{primary_item.source_client}:{primary_item.name} in scope {item.scope!r} "
                        f"with incompatible {'account' if mismatch_kind == 'account_mismatch' else 'configuration'}."
                    ),
                )
            )
            operations.append(
                PlannedOperation(
                    op_id=op_id,
                    item_id=item.item_id,
                    action="conflict_blocked",
                    target_plugin_id=target_pid,
                    identity_key=identity_key,
                    account=eff_account,
                    scope=item.scope,
                    config_fingerprint=item.config_fingerprint,
                    dedup_tuple_key=dedup_tuple_key,
                    source_client=item.source_client,
                    kind=item.kind,
                    name=item.name,
                    version=item.version,
                    provider=item.provider,
                    auth_requirement=item.auth_requirement,
                    credential_ref=item.credential_ref,
                    migration_method=item.migration_method,
                    history_mode=item.history_mode,
                    conflict_id=conflict_id,
                    reason=f"Incompatible {mismatch_kind} with {primary_item.item_id}",
                    item_snapshot=item.to_dict(),
                )
            )
            continue

        planned_slots[selection_slot] = (item, eff_account, target_pid)
        if item.kind == "routine":
            selected_routine_items.append(item)

        operations.append(
            PlannedOperation(
                op_id=op_id,
                item_id=item.item_id,
                action="create",
                target_plugin_id=target_pid,
                identity_key=identity_key,
                account=eff_account,
                scope=item.scope,
                config_fingerprint=item.config_fingerprint,
                dedup_tuple_key=dedup_tuple_key,
                source_client=item.source_client,
                kind=item.kind,
                name=item.name,
                version=item.version,
                provider=item.provider,
                auth_requirement=item.auth_requirement,
                credential_ref=item.credential_ref,
                migration_method=item.migration_method,
                history_mode=item.history_mode,
                reason="Ready to stage via W01 UnifiedPluginGateway",
                item_snapshot=item.to_dict(),
            )
        )

    # 3. Build grouped re-auth prompts (`reauth_groups`) for actionable operations needing re-auth
    reauth_buckets: dict[tuple[str, str, str], dict[str, list[str]]] = {}
    for op in operations:
        if op.action not in ("create", "noop_existing") or op.auth_requirement != "reauth_required":
            continue
        item = items_by_id[op.item_id]
        g_tuple = (item.provider, op.account, op.scope)
        bucket = reauth_buckets.setdefault(
            g_tuple,
            {"item_ids": [], "item_names": [], "redacted_keys": []},
        )
        bucket["item_ids"].append(item.item_id)
        bucket["item_names"].append(f"{item.source_client}:{item.name}")
        bucket["redacted_keys"].extend(item.redacted_secret_keys)

    reauth_groups = tuple(
        ReauthGroup(
            group_key=f"reauth:{prov}:{acct}:{scp}",
            provider=prov,
            account=acct,
            scope=scp,
            item_ids=tuple(b["item_ids"]),
            item_names=tuple(b["item_names"]),
            redacted_secret_keys=tuple(sorted(set(b["redacted_keys"]))),
        )
        for (prov, acct, scp), b in sorted(reauth_buckets.items())
    )

    # 4. Routine handoff previews (always single-owner, never auto-enables duplicate execution)
    routine_handoffs = tuple(
        plan_routine_handoffs(
            selected_routine_items,
            existing_routines=existing_routines,
        )
    )
    for rh in routine_handoffs:
        if rh.handoff_state == "conflict_duplicate_owner":
            conflicts.append(
                PlanConflict(
                    conflict_id=f"conflict-rt-{rh.routine_id}",
                    conflict_kind="duplicate_routine_owner",
                    item_id=rh.item_id,
                    conflicting_with=rh.routine_id,
                    target_plugin_id=rh.target_plugin_id or "",
                    scope=rh.scope,
                    account=rh.account or default_account,
                    message=rh.blocker or "Duplicate scheduler owner detected",
                )
            )

    # Coverage ALWAYS retains the full scan_report denominator (including unmigratable items!)
    coverage = compute_coverage_summary(report.items)

    has_blocking_conflict = len(conflicts) > 0 or any(op.action == "blocked_unmigratable" for op in operations)
    can_apply = not has_blocking_conflict

    plan_digest = canonical_json_sha256({
        "identity": {
            "principal": norm_identity["principal"],
            "profile": norm_identity["profile"],
            "account": norm_identity["account"],
        },
        "scan_digest": report.scan_digest,
        "selected_ids": list(chosen_ids),
        "operations": [
            {
                "item_id": op.item_id,
                "action": op.action,
                "target_plugin_id": op.target_plugin_id,
                "dedup_tuple_key": op.dedup_tuple_key,
            }
            for op in operations
        ],
        "conflicts": [c.to_dict() for c in conflicts],
    })
    eff_idem_key = (
        str(idempotency_key).strip()
        if isinstance(idempotency_key, str) and idempotency_key.strip()
        else f"mig-plan-{plan_digest[7:31]}"
    )

    created_at = utc_now_iso()
    plan_instance = canonical_json_sha256([plan_digest, eff_idem_key, created_at])
    return MigrationPlan(
        plan_id=f"plan-{plan_instance[7:19]}",
        plan_digest=plan_digest,
        idempotency_key=eff_idem_key,
        created_at=created_at,
        identity=norm_identity,
        scan_id=report.scan_id,
        scan_digest=report.scan_digest,
        selected_ids=chosen_ids,
        operations=tuple(operations),
        conflicts=tuple(conflicts),
        reauth_groups=reauth_groups,
        routine_handoffs=routine_handoffs,
        coverage=coverage,
        can_apply=can_apply,
    )
