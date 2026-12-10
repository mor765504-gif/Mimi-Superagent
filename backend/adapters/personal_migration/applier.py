"""Idempotent migration applier & safe rollback strictly via W01 `UnifiedPluginGateway` ports (V17M-W02).

Hard Invariants (SEAM-V17M):
- Calls ONLY W01's public `UnifiedPluginGateway` ports (`get_status`, `list_catalog`, `plan`,
  `apply`, `configure`, and optional `grant` / `enable` / `probe` when explicitly approved).
- ZERO second SQLite DB, ZERO second plugin registry, ZERO second credential store, ZERO
  mutation of Core `NAMED_TOOLS` or `CAPABILITIES`.
- Strict idempotency on repeated `idempotency_key` OR repeated `(identity, plan_digest)` OR
  already-installed matching `config_fingerprint` in `gateway`.
- Safe `rollback_migration`: removes ONLY newly created migration bindings from the target
  migration run while leaving all pre-existing connections, configurations, and grants intact.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import wraps
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import threading
from typing import Any
import weakref

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.contracts.store_layout import assert_no_second_sqlite_db

from .destination_router import (
    is_direct_destination_item,
    retrieve_four_layer_memories,
    rollback_routed_destinations,
    route_item_to_destination,
)
from .models import (
    CoverageSummary,
    MIGRATION_CONTRACT_VERSION,
    MigrationItem,
    PersonalMigrationError,
    ScanReport,
    assert_zero_secrets,
    canonical_json_sha256,
    compute_coverage_summary,
    is_valid_credential_ref,
    normalize_semver_or_default,
    resolve_caller_identity,
    resolve_destination_route,
    utc_now_iso,
)
from .planner import MigrationPlan, PlanConflict, PlannedOperation, ReauthGroup, plan_migration
from .routine_handoff import (
    RoutineHandoffRecord,
    build_routine_handoff,
    rollback_routine_handoff,
)
from .scanner import scan_personal_workspace

_IDEM_SAFE_RE = re.compile(r"[^A-Za-z0-9._:-]+")


def _clean_gateway_idempotency_key(prefix: str, seed: str) -> str:
    safe_prefix = _IDEM_SAFE_RE.sub("-", prefix).strip("-")[:40] or "v17m"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    return f"{safe_prefix}:{digest}"


def _build_ephemeral_package_tgz(pkg_dir: Path, *, package_name: str, version: str) -> tuple[Path, str]:
    """Create a deterministic minimal `package.json` tarball (zero build scripts, zero code) for W01 `plan`/`apply`."""
    manifest_bytes = json.dumps(
        {
            "name": package_name,
            "version": version,
            "private": True,
        },
        indent=2,
        sort_keys=True,
    ).encode("utf-8")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT) as tf:
        info = tarfile.TarInfo(name="package/package.json")
        info.size = len(manifest_bytes)
        info.mode = 0o644
        info.mtime = 1700000000
        tf.addfile(info, io.BytesIO(manifest_bytes))

    raw_tgz = buf.getvalue()
    tgz_path = pkg_dir / f"{package_name}-{version}.tgz"
    tgz_path.write_bytes(raw_tgz)
    digest = "sha256:" + hashlib.sha256(raw_tgz).hexdigest()
    return tgz_path, digest


def _snapshot_gateway_plugins_public(gateway: Any, identity: Any) -> dict[str, dict[str, Any]]:
    status_doc = gateway.get_status(identity)
    out: dict[str, dict[str, Any]] = {}
    for p in status_doc.get("plugins") or ():
        if isinstance(p, Mapping) and p.get("plugin_id"):
            out[str(p["plugin_id"])] = dict(p)
    return out


@dataclass(frozen=True)
class AppliedItemRecord:
    item_id: str
    target_plugin_id: str | None
    action_taken: str  # "created" | "reused_existing" | "deduplicated" | "skipped" | "failed"
    status: str
    auth_requirement: str
    credential_ref: str | None
    generation: int | None
    pre_existing: bool
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "target_plugin_id": self.target_plugin_id,
            "action_taken": self.action_taken,
            "status": self.status,
            "auth_requirement": self.auth_requirement,
            "credential_ref": self.credential_ref,
            "generation": self.generation,
            "pre_existing": self.pre_existing,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AppliedItemRecord":
        return cls(
            item_id=str(payload["item_id"]),
            target_plugin_id=str(payload["target_plugin_id"]) if payload.get("target_plugin_id") is not None else None,
            action_taken=str(payload["action_taken"]),
            status=str(payload["status"]),
            auth_requirement=str(payload.get("auth_requirement") or "none"),
            credential_ref=str(payload["credential_ref"]) if payload.get("credential_ref") is not None else None,
            generation=int(payload["generation"]) if payload.get("generation") is not None else None,
            pre_existing=bool(payload.get("pre_existing", False)),
            error=str(payload["error"]) if payload.get("error") is not None else None,
        )


@dataclass(frozen=True)
class RollbackReceipt:
    migration_id: str
    rolled_back_at: str
    removed_plugin_ids: tuple[str, ...]
    preserved_pre_existing_ids: tuple[str, ...]
    removed_routine_ids: tuple[str, ...]
    preserved_routine_ids: tuple[str, ...]
    errors: tuple[dict[str, Any], ...] = ()
    removed_session_ids: tuple[str, ...] = ()
    removed_attachment_ids: tuple[str, ...] = ()
    removed_memory_keys: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": MIGRATION_CONTRACT_VERSION,
            "migration_id": self.migration_id,
            "rolled_back_at": self.rolled_back_at,
            "ok": len(self.errors) == 0,
            "removed_plugin_ids": list(self.removed_plugin_ids),
            "preserved_pre_existing_ids": list(self.preserved_pre_existing_ids),
            "removed_routine_ids": list(self.removed_routine_ids),
            "preserved_routine_ids": list(self.preserved_routine_ids),
            "removed_session_ids": list(self.removed_session_ids),
            "removed_attachment_ids": list(self.removed_attachment_ids),
            "removed_memory_keys": list(self.removed_memory_keys),
            "errors": [dict(e) for e in self.errors],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RollbackReceipt":
        return cls(
            migration_id=str(payload["migration_id"]),
            rolled_back_at=str(payload["rolled_back_at"]),
            removed_plugin_ids=tuple(str(x) for x in (payload.get("removed_plugin_ids") or ())),
            preserved_pre_existing_ids=tuple(str(x) for x in (payload.get("preserved_pre_existing_ids") or ())),
            removed_routine_ids=tuple(str(x) for x in (payload.get("removed_routine_ids") or ())),
            preserved_routine_ids=tuple(str(x) for x in (payload.get("preserved_routine_ids") or ())),
            removed_session_ids=tuple(str(x) for x in (payload.get("removed_session_ids") or ())),
            removed_attachment_ids=tuple(str(x) for x in (payload.get("removed_attachment_ids") or ())),
            removed_memory_keys=tuple(str(x) for x in (payload.get("removed_memory_keys") or ())),
            errors=tuple(dict(e) for e in (payload.get("errors") or ()) if isinstance(e, Mapping)),
        )


@dataclass(frozen=True)
class MigrationReceipt:
    migration_id: str
    plan_id: str
    plan_digest: str
    idempotency_key: str
    applied_at: str
    identity: dict[str, Any]
    idempotent_replay: bool
    ok: bool
    applied_items: tuple[AppliedItemRecord, ...]
    items: tuple[MigrationItem, ...]
    created_plugin_ids: tuple[str, ...]
    pre_existing_plugin_ids: tuple[str, ...]
    reauth_groups: tuple[ReauthGroup, ...]
    routine_handoffs: tuple[RoutineHandoffRecord, ...]
    coverage: CoverageSummary
    rolled_back: bool = False
    rollback_receipt: RollbackReceipt | None = None
    error: dict[str, Any] | None = None
    destination_routing: dict[str, Any] = field(default_factory=dict)

    def with_replay(self) -> "MigrationReceipt":
        return MigrationReceipt(
            migration_id=self.migration_id,
            plan_id=self.plan_id,
            plan_digest=self.plan_digest,
            idempotency_key=self.idempotency_key,
            applied_at=self.applied_at,
            identity=dict(self.identity),
            idempotent_replay=True,
            ok=self.ok,
            applied_items=self.applied_items,
            items=self.items,
            created_plugin_ids=self.created_plugin_ids,
            pre_existing_plugin_ids=self.pre_existing_plugin_ids,
            reauth_groups=self.reauth_groups,
            routine_handoffs=self.routine_handoffs,
            coverage=self.coverage,
            rolled_back=self.rolled_back,
            rollback_receipt=self.rollback_receipt,
            error=dict(self.error) if isinstance(self.error, Mapping) else None,
            destination_routing=dict(self.destination_routing),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": MIGRATION_CONTRACT_VERSION,
            "migration_id": self.migration_id,
            "plan_id": self.plan_id,
            "plan_digest": self.plan_digest,
            "idempotency_key": self.idempotency_key,
            "applied_at": self.applied_at,
            "identity": dict(self.identity),
            "idempotent_replay": self.idempotent_replay,
            "ok": self.ok,
            "applied_items": [a.to_dict() for a in self.applied_items],
            "items": [i.to_dict() for i in self.items],
            "created_plugin_ids": list(self.created_plugin_ids),
            "pre_existing_plugin_ids": list(self.pre_existing_plugin_ids),
            "reauth_groups": [g.to_dict() for g in self.reauth_groups],
            "routine_handoffs": [r.to_dict() for r in self.routine_handoffs],
            "coverage": self.coverage.to_dict(),
            "destination_routing": dict(self.destination_routing),
            "rolled_back": self.rolled_back,
            "rollback_receipt": self.rollback_receipt.to_dict() if self.rollback_receipt else None,
            "error": dict(self.error) if isinstance(self.error, Mapping) else None,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "MigrationReceipt":
        items = tuple(
            MigrationItem.from_dict(i)
            for i in (payload.get("items") or ())
            if isinstance(i, Mapping)
        )
        cov_raw = payload.get("coverage")
        if isinstance(cov_raw, Mapping):
            coverage = CoverageSummary(
                total_discovered=int(cov_raw.get("total_discovered", len(items))),
                coverage_denominator=int(cov_raw.get("coverage_denominator", len(items))),
                migratable_count=int(cov_raw.get("migratable_count", 0)),
                unmigratable_count=int(cov_raw.get("unmigratable_count", 0)),
                reauth_required_count=int(cov_raw.get("reauth_required_count", 0)),
                resumable_native_histories=int(cov_raw.get("resumable_native_histories", 0)),
                readonly_artifact_histories=int(cov_raw.get("readonly_artifact_histories", 0)),
                verified_count=int(cov_raw.get("verified_count", 0)),
                migratable_ratio=float(cov_raw.get("migratable_ratio", 1.0)),
                status_counts={str(k): int(v) for k, v in (cov_raw.get("status_counts") or {}).items()},
                unmigratable_gaps=tuple(
                    dict(g) for g in (cov_raw.get("unmigratable_gaps") or ()) if isinstance(g, Mapping)
                ),
            )
        else:
            coverage = compute_coverage_summary(items)
        reauth_groups = tuple(
            ReauthGroup(
                group_key=str(g["group_key"]),
                provider=str(g["provider"]),
                account=str(g["account"]),
                scope=str(g["scope"]),
                item_ids=tuple(str(x) for x in (g.get("item_ids") or ())),
                item_names=tuple(str(x) for x in (g.get("item_names") or ())),
                redacted_secret_keys=tuple(str(x) for x in (g.get("redacted_secret_keys") or ())),
            )
            for g in (payload.get("reauth_groups") or ())
            if isinstance(g, Mapping)
        )
        rb_raw = payload.get("rollback_receipt")
        return cls(
            migration_id=str(payload["migration_id"]),
            plan_id=str(payload.get("plan_id") or ""),
            plan_digest=str(payload.get("plan_digest") or ""),
            idempotency_key=str(payload.get("idempotency_key") or ""),
            applied_at=str(payload.get("applied_at") or ""),
            identity=dict(payload.get("identity") or {}),
            idempotent_replay=bool(payload.get("idempotent_replay", False)),
            ok=bool(payload.get("ok", False)),
            applied_items=tuple(
                AppliedItemRecord.from_dict(a)
                for a in (payload.get("applied_items") or ())
                if isinstance(a, Mapping)
            ),
            items=items,
            created_plugin_ids=tuple(str(x) for x in (payload.get("created_plugin_ids") or ())),
            pre_existing_plugin_ids=tuple(str(x) for x in (payload.get("pre_existing_plugin_ids") or ())),
            reauth_groups=reauth_groups,
            routine_handoffs=tuple(
                RoutineHandoffRecord.from_dict(r)
                for r in (payload.get("routine_handoffs") or ())
                if isinstance(r, Mapping)
            ),
            coverage=coverage,
            rolled_back=bool(payload.get("rolled_back", False)),
            rollback_receipt=RollbackReceipt.from_dict(rb_raw) if isinstance(rb_raw, Mapping) else None,
            error=dict(payload["error"]) if isinstance(payload.get("error"), Mapping) else None,
            destination_routing=dict(payload.get("destination_routing") or {}),
        )


def _resolve_migration_state_path(gateway: Any | None, state_path: Path | str | None) -> Path | None:
    if state_path is not None:
        raw = Path(state_path)
    elif gateway is not None:
        plugins_root = None
        for attr_chain in (
            ("store", "layout", "plugins_root"),
            ("layout", "plugins_root"),
        ):
            cur: Any = gateway
            try:
                for attr in attr_chain:
                    cur = getattr(cur, attr, None)
                    if cur is None:
                        break
                if cur is not None:
                    plugins_root = cur
                    break
            except (AttributeError, AssertionError):
                continue
        if plugins_root is not None:
            raw = Path(plugins_root) / "personal_migration_state.json"
        else:
            gw_root = None
            for root_chain in (("store", "state_root"), ("state_root",)):
                cur = gateway
                try:
                    for attr in root_chain:
                        cur = getattr(cur, attr, None)
                        if cur is None:
                            break
                    if cur is not None:
                        gw_root = cur
                        break
                except (AttributeError, AssertionError):
                    continue
            if gw_root is None:
                return None
            raw = Path(gw_root) / "plugins" / "personal_migration_state.json"
    else:
        return None
    assert_no_second_sqlite_db(str(raw), path="$.state_path")
    if raw.is_symlink() or raw.parent.is_symlink():
        raise PersonalMigrationError("E_SYMLINK_ESCAPE", "Migration state path must not traverse or target symlinks")
    return raw


class PersonalMigrationManager:
    """Migration coordinator persisting receipts, idempotency indexes, and routine projections atomically.

    Delegates durable plugin state strictly to W01 Gateway and persists migration indexes in
    atomic 0600 JSON alongside `<state_root>/plugins/personal_migration_state.json` when backed by
    a Gateway state root. Never creates a second SQLite DB, second plugin registry, or raw credential store.
    """

    def __init__(self, gateway: Any | None = None, *, state_path: Path | str | None = None) -> None:
        self.gateway = gateway
        self._lock = threading.RLock()
        self._state_path = _resolve_migration_state_path(gateway, state_path)
        self._scans_by_scope: dict[str, dict[str, ScanReport]] = {}
        self._latest_scan_id_by_scope: dict[str, str] = {}
        self._plans_by_scope: dict[str, dict[str, MigrationPlan]] = {}
        self._latest_plan_id_by_scope: dict[str, str] = {}
        self._receipts_by_id: dict[str, tuple[str, MigrationReceipt]] = {}
        self._idem_index: dict[tuple[str, str], str] = {}
        self._digest_index: dict[tuple[str, str], str] = {}
        self._routines_by_scope: dict[str, dict[str, RoutineHandoffRecord]] = {}
        self._plugin_origins_by_scope: dict[str, dict[str, dict[str, Any]]] = {}
        self._retired_plugin_counts: dict[str, int] = {}
        self._routed_by_scope: dict[str, dict[str, dict[str, Any]]] = {}
        self._sync_manifest_by_scope: dict[str, dict[str, dict[str, Any]]] = {}
        if self._state_path is not None:
            self._load_state()

    def _load_state(self) -> None:
        path = self._state_path
        if path is None or not path.exists():
            return
        assert_no_second_sqlite_db(str(path), path="$.state_path")
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            raise PersonalMigrationError("E_SYMLINK_ESCAPE", "Migration state file must be a regular non-symlink file")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, Mapping) or doc.get("schema_version") != "v17m-personal-migration-state/1":
            raise PersonalMigrationError("E_BAD_MANIFEST", "Invalid personal migration state schema_version")
        for mid, entry in (doc.get("receipts") or {}).items():
            if isinstance(entry, Mapping) and isinstance(entry.get("receipt"), Mapping):
                self._receipts_by_id[str(mid)] = (
                    str(entry["identity_key"]),
                    MigrationReceipt.from_dict(entry["receipt"]),
                )
        for pair in doc.get("idem_index") or ():
            if isinstance(pair, Sequence) and len(pair) == 3:
                self._idem_index[(str(pair[0]), str(pair[1]))] = str(pair[2])
        for pair in doc.get("digest_index") or ():
            if isinstance(pair, Sequence) and len(pair) == 3:
                self._digest_index[(str(pair[0]), str(pair[1]))] = str(pair[2])
        for ik, routines in (doc.get("routines_by_scope") or {}).items():
            if isinstance(routines, Mapping):
                self._routines_by_scope[str(ik)] = {
                    str(rid): RoutineHandoffRecord.from_dict(rec)
                    for rid, rec in routines.items()
                    if isinstance(rec, Mapping)
                }
        for ik, origins in (doc.get("plugin_origins_by_scope") or {}).items():
            if isinstance(origins, Mapping):
                self._plugin_origins_by_scope[str(ik)] = {
                    str(pid): dict(meta) for pid, meta in origins.items() if isinstance(meta, Mapping)
                }
        for pid, cnt in (doc.get("retired_plugin_counts") or {}).items():
            self._retired_plugin_counts[str(pid)] = int(cnt)
        for ik, routed in (doc.get("routed_by_scope") or {}).items():
            if isinstance(routed, Mapping):
                self._routed_by_scope[str(ik)] = {
                    str(dest): {str(k): dict(v) for k, v in dmap.items() if isinstance(v, Mapping)}
                    for dest, dmap in routed.items()
                    if isinstance(dmap, Mapping)
                }
        for ik, smap in (doc.get("sync_manifest_by_scope") or {}).items():
            if isinstance(smap, Mapping):
                self._sync_manifest_by_scope[str(ik)] = {
                    str(agent): dict(entry) for agent, entry in smap.items() if isinstance(entry, Mapping)
                }

    def _persist_state(self) -> None:
        path = self._state_path
        if path is None:
            return
        assert_no_second_sqlite_db(str(path), path="$.state_path")
        if path.is_symlink() or path.parent.is_symlink():
            raise PersonalMigrationError("E_SYMLINK_ESCAPE", "Migration state path must not traverse or target symlinks")
        payload = {
            "schema_version": "v17m-personal-migration-state/1",
            "receipts": {
                mid: {"identity_key": owner_ik, "receipt": rec.to_dict()}
                for mid, (owner_ik, rec) in self._receipts_by_id.items()
            },
            "idem_index": [[ik, key, mid] for (ik, key), mid in self._idem_index.items()],
            "digest_index": [[ik, digest, mid] for (ik, digest), mid in self._digest_index.items()],
            "routines_by_scope": {
                ik: {rid: rec.to_dict() for rid, rec in routines.items()}
                for ik, routines in self._routines_by_scope.items()
            },
            "plugin_origins_by_scope": {
                ik: {pid: dict(meta) for pid, meta in origins.items()}
                for ik, origins in self._plugin_origins_by_scope.items()
            },
            "retired_plugin_counts": {pid: int(cnt) for pid, cnt in self._retired_plugin_counts.items()},
            "routed_by_scope": {
                ik: {
                    dest: {k: dict(v) for k, v in dmap.items()}
                    for dest, dmap in routed.items()
                }
                for ik, routed in self._routed_by_scope.items()
            },
            "sync_manifest_by_scope": {
                ik: {agent: dict(entry) for agent, entry in smap.items()}
                for ik, smap in self._sync_manifest_by_scope.items()
            },
        }
        assert_zero_secrets(payload, "$.personal_migration_state")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".personal_migration_state.", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def allocate_active_plugin_id(self, base_plugin_id: str) -> str:
        with self._lock:
            retired_count = self._retired_plugin_counts.get(base_plugin_id, 0)
            if retired_count <= 0:
                return base_plugin_id
            return f"{base_plugin_id}-r{retired_count + 1}"

    def get_plugin_origins(self, identity: Any) -> dict[str, dict[str, Any]]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            return {pid: dict(meta) for pid, meta in (self._plugin_origins_by_scope.get(ik) or {}).items()}

    def record_scan(self, identity: Any, report: ScanReport) -> ScanReport:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        assert_zero_secrets(report.to_dict(), "$.scan_report")
        with self._lock:
            self._scans_by_scope.setdefault(ik, {})[report.scan_id] = report
            self._latest_scan_id_by_scope[ik] = report.scan_id
        return report

    def get_scan(self, identity: Any, scan_id: str | None = None) -> ScanReport | None:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            scans = self._scans_by_scope.get(ik) or {}
            target_id = scan_id or self._latest_scan_id_by_scope.get(ik)
            return scans.get(target_id) if target_id else None

    def resolve_submitted_scan(self, identity: Any, submitted: Mapping[str, Any]) -> ScanReport:
        """Resolve the browser's scan echo or selection of items from its own scans."""
        ik = resolve_caller_identity(identity)["identity_key"]
        raw_items = submitted.get("items")
        if not isinstance(raw_items, list):
            raise PersonalMigrationError("E_BAD_MANIFEST", "Scan items must be an array")
        with self._lock:
            scans = self._scans_by_scope.get(ik) or {}
            if submitted.get("scan_id") in scans:
                report = scans[submitted["scan_id"]]
                if raw_items != [item.to_dict() for item in report.items]:
                    raise PersonalMigrationError("E_PLAN_CONFLICT", "Submitted scan differs from the server scan")
                return report
            known = {
                canonical_json_sha256(item.to_dict()): item
                for report in scans.values()
                for item in report.items
            }
            items = []
            for raw_item in raw_items:
                item = known.get(canonical_json_sha256(raw_item))
                if item is None:
                    raise PersonalMigrationError("E_SCAN_NOT_FOUND", "An item was not scanned for the current identity")
                items.append(item)
            if len({item.item_id for item in items}) != len(items):
                raise PersonalMigrationError("E_PLAN_CONFLICT", "Combined scan contains duplicate item IDs")
        digest = canonical_json_sha256(raw_items)
        return ScanReport(
            scan_id=f"scan-{digest[7:19]}",
            scanned_at=utc_now_iso(),
            host_label="local-host",
            allowed_roots=(),
            items=tuple(items),
            blocked_paths=(),
            coverage=compute_coverage_summary(items),
            scan_digest=digest,
        )

    def record_plan(self, identity: Any, plan: MigrationPlan) -> MigrationPlan:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            self._plans_by_scope.setdefault(ik, {})[plan.plan_id] = plan
            self._latest_plan_id_by_scope[ik] = plan.plan_id
        return plan

    def get_plan(self, identity: Any, plan_id: str | None = None) -> MigrationPlan | None:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            plans = self._plans_by_scope.get(ik) or {}
            target_id = plan_id or self._latest_plan_id_by_scope.get(ik)
            return plans.get(target_id) if target_id else None

    def get_existing_routines(self, identity: Any) -> dict[str, dict[str, Any]]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            return {rid: rec.to_dict() for rid, rec in (self._routines_by_scope.get(ik) or {}).items()}

    def lookup_idempotent_receipt(
        self,
        identity_key: str,
        *,
        idempotency_key: str,
        plan_digest: str,
    ) -> MigrationReceipt | None:
        with self._lock:
            mig_id = self._idem_index.get((identity_key, idempotency_key))
            if mig_id and self._receipts_by_id[mig_id][1].plan_digest != plan_digest:
                raise PersonalMigrationError("E_PLAN_CONFLICT", "Idempotency key is already bound to another plan")
            mig_id = mig_id or self._digest_index.get((identity_key, plan_digest))
            if not mig_id:
                return None
            stored = self._receipts_by_id.get(mig_id)
            if stored is None or stored[0] != identity_key:
                return None
            rec = stored[1]
            if rec.rolled_back or not rec.ok:
                return None
            if rec.rollback_receipt is not None:
                raise PersonalMigrationError("E_UNKNOWN_SIDE_EFFECT", "Finish undoing the previous migration before retrying")
            return rec

    def save_receipt(self, identity_key: str, receipt: MigrationReceipt) -> None:
        with self._lock:
            self._receipts_by_id[receipt.migration_id] = (identity_key, receipt)
            if receipt.ok and not receipt.rolled_back:
                self._idem_index[(identity_key, receipt.idempotency_key)] = receipt.migration_id
                self._digest_index[(identity_key, receipt.plan_digest)] = receipt.migration_id
            self._persist_state()

    def get_receipt(self, identity: Any, migration_id: str) -> MigrationReceipt:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            stored = self._receipts_by_id.get(migration_id)
            if stored is None:
                raise PersonalMigrationError("E_NOT_FOUND", f"Migration receipt {migration_id!r} not found")
            owner_ik, receipt = stored
            if owner_ik != ik:
                raise PersonalMigrationError(
                    "E_GRANT_DENIED",
                    "Migration receipt belongs to a different host identity",
                )
            return receipt

    def mark_rolled_back(
        self,
        identity_key: str,
        receipt: MigrationReceipt,
        rb_receipt: RollbackReceipt,
    ) -> MigrationReceipt:
        updated = MigrationReceipt(
            **{
                **{k: getattr(receipt, k) for k in receipt.__dataclass_fields__},
                "rolled_back": not rb_receipt.errors,
                "rollback_receipt": rb_receipt,
            }
        )
        with self._lock:
            self._receipts_by_id[receipt.migration_id] = (identity_key, updated)
            if not rb_receipt.errors:
                # Deduplicated receipts can depend on records removed by this undo.
                invalidated = {receipt.migration_id}
                for mid, (owner, cached) in self._receipts_by_id.items():
                    if owner == identity_key and any(
                        item.action_taken in ("deduplicated", "reused_existing")
                        for item in cached.applied_items
                    ):
                        invalidated.add(mid)
                for index in (self._idem_index, self._digest_index):
                    for key, mid in list(index.items()):
                        if key[0] == identity_key and mid in invalidated:
                            index.pop(key)
                sync_entries = self._sync_manifest_by_scope.get(identity_key) or {}
                for agent in list(sync_entries):
                    if sync_entries[agent].get("migration_id") == receipt.migration_id:
                        del sync_entries[agent]
            scope_routines = self._routines_by_scope.setdefault(identity_key, {})
            for rid in rb_receipt.removed_routine_ids:
                scope_routines.pop(rid, None)
            scope_origins = self._plugin_origins_by_scope.setdefault(identity_key, {})
            previously_removed = set(receipt.rollback_receipt.removed_plugin_ids) if receipt.rollback_receipt else set()
            for pid in set(rb_receipt.removed_plugin_ids) - previously_removed:
                scope_origins.pop(pid, None)
                base_pid = re.sub(r"-r\d+$", "", pid)
                self._retired_plugin_counts[base_pid] = self._retired_plugin_counts.get(base_pid, 0) + 1
            self._persist_state()
        return updated

    def get_routed_bucket(self, identity_key: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            return self._routed_by_scope.setdefault(identity_key, {
                "chat_history": {},
                "library": {},
                "memory_management": {},
            })

    def list_destinations(self, identity: Any, *, gateway: Any | None = None) -> dict[str, Any]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        eff_gw = gateway or self.gateway
        gw_status = eff_gw.get_status(identity) if eff_gw is not None and hasattr(eff_gw, "get_status") else {"plugins": []}
        with self._lock:
            bucket = self._routed_by_scope.get(ik) or {}
            chat_sessions = [dict(v) for v in (bucket.get("chat_history") or {}).values()]
            lib_atts = [dict(v) for v in (bucket.get("library") or {}).values()]
            memories = [dict(v) for v in (bucket.get("memory_management") or {}).values()]
        origins = self.get_plugin_origins(identity)
        cap_plugins = [
            dict(p)
            for p in (gw_status.get("plugins") or ())
            if isinstance(p, Mapping) and p.get("plugin_id") in origins
        ]
        return {
            "chat_history": chat_sessions,
            "library": lib_atts,
            "memory_management": memories,
            "capability_center": cap_plugins,
        }

    def search_memories(
        self,
        identity: Any,
        *,
        query: str = "",
        layer: str | None = None,
        mimi_memory: Any | None = None,
    ) -> dict[str, Any]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            bucket = dict(self._routed_by_scope.get(ik) or {})
        return retrieve_four_layer_memories(
            bucket,
            identity=identity,
            query=query,
            layer=layer,
            mimi_memory=mimi_memory,
        )

    def get_sync_manifest(self, identity: Any) -> dict[str, dict[str, Any]]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            return {k: dict(v) for k, v in (self._sync_manifest_by_scope.get(ik) or {}).items()}

    def update_sync_entry(
        self,
        identity: Any,
        *,
        agent_type: str,
        source_root: str,
        source_digest: str,
        migration_id: str | None = None,
    ) -> dict[str, Any]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        with self._lock:
            smap = self._sync_manifest_by_scope.setdefault(ik, {})
            if migration_id:
                receipt = self.get_receipt(identity, migration_id)
                if receipt.rolled_back or receipt.rollback_receipt is not None:
                    raise PersonalMigrationError("E_PLAN_CONFLICT", "Migration was undone before sync could be recorded")
            entry = {
                "agent_type": str(agent_type),
                "source_root": str(source_root),
                "digest": str(source_digest),
                "last_synced_at": utc_now_iso(),
                "migration_id": migration_id,
            }
            smap[str(agent_type)] = entry
            self._persist_state()
            return dict(entry)

    def get_status(self, identity: Any, *, gateway: Any | None = None) -> dict[str, Any]:
        ident = resolve_caller_identity(identity)
        ik = ident["identity_key"]
        eff_gw = gateway or self.gateway
        gw_status = eff_gw.get_status(identity) if eff_gw is not None and hasattr(eff_gw, "get_status") else {"plugins": []}
        with self._lock:
            latest_scan = self.get_scan(identity)
            latest_plan = self.get_plan(identity)
            origins = self.get_plugin_origins(identity)
            receipts = [
                rec.to_dict()
                for owner_ik, rec in self._receipts_by_id.values()
                if owner_ik == ik
            ]
            routines = [
                r.to_dict()
                for r in (self._routines_by_scope.get(ik) or {}).values()
            ]
            sync_manifest = {k: dict(v) for k, v in (self._sync_manifest_by_scope.get(ik) or {}).items()}
        destinations = self.list_destinations(identity, gateway=eff_gw)
        return {
            "contract_version": MIGRATION_CONTRACT_VERSION,
            "identity": ident,
            "latest_scan": latest_scan.to_dict() if latest_scan else None,
            "latest_plan": latest_plan.to_dict() if latest_plan else None,
            "migrations": receipts,
            "routines": routines,
            "gateway_plugins": [
                plugin for plugin in gw_status.get("plugins", [])
                if not str(plugin.get("plugin_id") or "").startswith("mig.")
                or plugin.get("plugin_id") in origins
            ],
            "destinations": destinations,
            "sync_manifest": sync_manifest,
        }


_DEFAULT_MANAGERS: "weakref.WeakKeyDictionary[Any, PersonalMigrationManager]" = weakref.WeakKeyDictionary()
_DEFAULT_MANAGER_LOCK = threading.Lock()
_FALLBACK_MANAGER = PersonalMigrationManager()


def _manager_for_gateway(gateway: Any, explicit: PersonalMigrationManager | None) -> PersonalMigrationManager:
    if explicit is not None:
        return explicit
    with _DEFAULT_MANAGER_LOCK:
        try:
            mgr = _DEFAULT_MANAGERS.get(gateway)
            if mgr is None:
                mgr = PersonalMigrationManager(gateway=gateway)
                _DEFAULT_MANAGERS[gateway] = mgr
            return mgr
        except TypeError:
            return _FALLBACK_MANAGER


def _serialize_migration_effects(operation):
    @wraps(operation)
    def serialized(gateway, *args, manager=None, **kwargs):
        mgr = _manager_for_gateway(gateway, manager)
        with mgr._lock:
            return operation(gateway, *args, manager=mgr, **kwargs)
    return serialized


def _reconstruct_plan(plan_input: MigrationPlan | Mapping[str, Any]) -> MigrationPlan:
    if isinstance(plan_input, MigrationPlan):
        return plan_input
    if not isinstance(plan_input, Mapping):
        raise PersonalMigrationError("E_BAD_MANIFEST", "Migration plan must be a MigrationPlan or JSON object")

    ops = tuple(
        PlannedOperation(
            op_id=str(op["op_id"]),
            item_id=str(op["item_id"]),
            action=str(op["action"]),
            target_plugin_id=op.get("target_plugin_id"),
            identity_key=str(op["identity_key"]),
            account=str(op["account"]),
            scope=str(op["scope"]),
            config_fingerprint=str(op["config_fingerprint"]),
            dedup_tuple_key=str(op["dedup_tuple_key"]),
            source_client=str(op["source_client"]),
            kind=str(op["kind"]),
            name=str(op["name"]),
            version=str(op.get("version") or "1.0.0"),
            provider=str(op.get("provider") or "unknown"),
            auth_requirement=str(op.get("auth_requirement") or "none"),
            credential_ref=op.get("credential_ref"),
            migration_method=str(op.get("migration_method") or "w01_plugin_gateway_mcp"),
            history_mode=str(op.get("history_mode") or "none"),
            duplicate_of=op.get("duplicate_of"),
            conflict_id=op.get("conflict_id"),
            reason=op.get("reason"),
            item_snapshot=dict(op["item_snapshot"]) if isinstance(op.get("item_snapshot"), Mapping) else None,
        )
        for op in (plan_input.get("operations") or ())
        if isinstance(op, Mapping)
    )
    conflicts = tuple(
        PlanConflict(
            conflict_id=str(c["conflict_id"]),
            conflict_kind=str(c["conflict_kind"]),
            item_id=str(c["item_id"]),
            conflicting_with=str(c["conflicting_with"]),
            target_plugin_id=str(c.get("target_plugin_id") or ""),
            scope=str(c.get("scope") or "user"),
            account=str(c.get("account") or ""),
            message=str(c.get("message") or "Conflict"),
        )
        for c in (plan_input.get("conflicts") or ())
        if isinstance(c, Mapping)
    )
    reauth_groups = tuple(
        ReauthGroup(
            group_key=str(g["group_key"]),
            provider=str(g["provider"]),
            account=str(g["account"]),
            scope=str(g["scope"]),
            item_ids=tuple(g.get("item_ids") or ()),
            item_names=tuple(g.get("item_names") or ()),
            redacted_secret_keys=tuple(g.get("redacted_secret_keys") or ()),
        )
        for g in (plan_input.get("reauth_groups") or ())
        if isinstance(g, Mapping)
    )
    routines = tuple(
        RoutineHandoffRecord.from_dict(r)
        for r in (plan_input.get("routine_handoffs") or ())
        if isinstance(r, Mapping)
    )
    cov_raw = plan_input.get("coverage") or {}
    coverage = CoverageSummary(
        total_discovered=int(cov_raw.get("total_discovered", len(ops))),
        coverage_denominator=int(cov_raw.get("coverage_denominator", len(ops))),
        migratable_count=int(cov_raw.get("migratable_count", len(ops))),
        unmigratable_count=int(cov_raw.get("unmigratable_count", 0)),
        reauth_required_count=int(cov_raw.get("reauth_required_count", len(reauth_groups))),
        resumable_native_histories=int(cov_raw.get("resumable_native_histories", 0)),
        readonly_artifact_histories=int(cov_raw.get("readonly_artifact_histories", 0)),
        verified_count=int(cov_raw.get("verified_count", 0)),
        migratable_ratio=float(cov_raw.get("migratable_ratio", 1.0)),
        status_counts=dict(cov_raw.get("status_counts") or {}),
        unmigratable_gaps=tuple(cov_raw.get("unmigratable_gaps") or ()),
    )
    return MigrationPlan(
        plan_id=str(plan_input.get("plan_id") or "plan-custom"),
        plan_digest=str(plan_input.get("plan_digest") or canonical_json_sha256([o.to_dict() for o in ops])),
        idempotency_key=str(plan_input.get("idempotency_key") or "mig-plan-default"),
        created_at=str(plan_input.get("created_at") or utc_now_iso()),
        identity=dict(plan_input.get("identity") or {}),
        scan_id=str(plan_input.get("scan_id") or "scan-unknown"),
        scan_digest=str(plan_input.get("scan_digest") or ""),
        selected_ids=tuple(plan_input.get("selected_ids") or ()),
        operations=ops,
        conflicts=conflicts,
        reauth_groups=reauth_groups,
        routine_handoffs=routines,
        coverage=coverage,
        can_apply=bool(plan_input.get("can_apply", len(conflicts) == 0)),
    )


@_serialize_migration_effects
def apply_migration(
    gateway: Any,
    identity: Any,
    plan: MigrationPlan | Mapping[str, Any],
    *,
    idempotency_key: str | None = None,
    install_approved: bool = True,
    grant_approved: bool = False,
    enable_approved: bool = False,
    run_probe: bool = False,
    credential_refs: Mapping[str, str] | None = None,
    activate_routines: bool = False,
    source_quiesced_routines: Sequence[str] = (),
    rollback_on_failure: bool = True,
    manager: PersonalMigrationManager | None = None,
    destination_services: Mapping[str, Any] | None = None,
) -> MigrationReceipt:
    """Apply an approved `MigrationPlan` strictly through W01's public `UnifiedPluginGateway` ports.

    - Strictly idempotent for repeated `idempotency_key` or repeated `(identity, selection, config)`.
    - Never creates a second SQLite DB, second plugin registry, or raw credential store.
    - Never overwrites or revokes pre-existing connections/grants; rolls back newly created bindings on failure.
    """
    if gateway is None or not all(hasattr(gateway, m) for m in ("plan", "apply", "configure", "probe", "get_status")):
        raise PersonalMigrationError(
            "E_GATEWAY_REQUIRED",
            "apply_migration requires a UnifiedPluginGateway instance exposing plan/apply/configure/probe/get_status",
        )

    norm_identity = resolve_caller_identity(identity)
    identity_key = norm_identity["identity_key"]
    plan_obj = _reconstruct_plan(plan)

    if plan_obj.identity and plan_obj.identity.get("identity_key") and plan_obj.identity["identity_key"] != identity_key:
        raise PersonalMigrationError(
            "E_GRANT_DENIED",
            "Migration plan belongs to a different host identity; re-plan under current identity",
        )
    if not install_approved:
        raise PersonalMigrationError(
            "E_GRANT_DENIED",
            "Explicit install_approved=True is required to apply personal migration plan",
            path="$.install_approved",
        )
    if not plan_obj.can_apply or len(plan_obj.conflicts) > 0:
        raise PersonalMigrationError(
            "E_PLAN_CONFLICT",
            f"Migration plan {plan_obj.plan_id!r} has unresolved conflicts or unmigratable selections and cannot be applied",
            details={"conflicts": [c.to_dict() for c in plan_obj.conflicts]},
        )

    eff_idem = (
        str(idempotency_key).strip()
        if isinstance(idempotency_key, str) and idempotency_key.strip()
        else plan_obj.idempotency_key
    )
    mgr = _manager_for_gateway(gateway, manager)
    assert_zero_secrets(eff_idem, "$.idempotency_key")
    assert_zero_secrets(plan_obj.to_dict(), "$.plan")

    # 1. Fast-path idempotency check
    cached = mgr.lookup_idempotent_receipt(
        identity_key,
        idempotency_key=eff_idem,
        plan_digest=plan_obj.plan_digest,
    )
    if cached is not None:
        return cached.with_replay()

    # Validate any user-supplied credential_refs (never accept raw secrets!)
    cred_ref_overrides: dict[str, str] = {}
    for k, v in (credential_refs or {}).items():
        if v is None or v == "":
            continue
        if not is_valid_credential_ref(v):
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"Supplied credential_ref for {k!r} must be a safe handle ID (raw secrets are forbidden)",
                path=f"$.credential_refs.{k}",
            )
        cred_ref_overrides[str(k)] = str(v)

    # Snapshot pre-existing gateway connections BEFORE touching anything so rollback NEVER touches them!
    pre_existing_map = _snapshot_gateway_plugins_public(gateway, identity)
    owned_plugins = mgr.get_plugin_origins(identity)
    pre_existing_ids = tuple(sorted(pid for pid in pre_existing_map if not pid.startswith("mig.") or pid in owned_plugins))

    with mgr._lock:
        pre_existing_routines = dict(mgr._routines_by_scope.get(identity_key) or {})

    created_plugin_ids: list[str] = []
    created_routine_ids: list[str] = []
    applied_records: list[AppliedItemRecord] = []
    final_items_by_id: dict[str, MigrationItem] = {}
    final_routines: list[RoutineHandoffRecord] = []
    dest_routing_summary: dict[str, Any] = {
        "chat_history": {"created_session_ids": [], "deduplicated": 0},
        "library": {"created_attachment_ids": [], "dsh_preview_refs": [], "deduplicated": 0},
        "memory_management": {
            "created_memory_keys": [],
            "deduplicated": 0,
            "skipped_withdrawn": 0,
            "layer_counts": {
                "layer_a_source": 0,
                "layer_b_reading_record": 0,
                "layer_c_derived_knowledge": 0,
                "layer_d_published_skill": 0,
            },
        },
        "capability_center": {"created_plugin_ids": [], "reused_or_dedup": 0},
    }

    quiesced_set = {str(r) for r in (source_quiesced_routines or ())}
    mig_seed = canonical_json_sha256({"identity": identity_key, "idem": eff_idem, "plan": plan_obj.plan_digest})
    migration_id = f"mig-{mig_seed[7:19]}"
    while migration_id in mgr._receipts_by_id:
        previous = mgr.get_receipt(identity, migration_id)
        if not previous.rolled_back and (not previous.ok or previous.rollback_receipt is not None):
            raise PersonalMigrationError("E_UNKNOWN_SIDE_EFFECT", "Finish undoing the previous migration before retrying")
        mig_seed = canonical_json_sha256([plan_obj.plan_digest, migration_id])
        migration_id = f"mig-{mig_seed[7:19]}"

    tmp_pkg_dir = Path(tempfile.mkdtemp(prefix="v17m-w02-pkg-"))
    failure_exc: Exception | None = None

    try:
        for op in plan_obj.operations:
            snap_item = MigrationItem.from_dict(op.item_snapshot) if op.item_snapshot else None

            if op.action in ("noop_existing", "deduplicate", "skipped"):
                action_label = {
                    "noop_existing": "reused_existing",
                    "deduplicate": "deduplicated",
                    "skipped": "skipped",
                }[op.action]
                eff_status = "configured" if op.action in ("noop_existing", "deduplicate") else "importable"
                if snap_item is not None:
                    final_items_by_id[op.item_id] = snap_item.with_status(eff_status)
                if op.action in ("noop_existing", "deduplicate"):
                    route = resolve_destination_route(op.kind, snap_item.sanitized_config if snap_item else None)
                    key = "reused_or_dedup" if route == "capability_center" else "deduplicated"
                    dest_routing_summary[route][key] += 1
                applied_records.append(
                    AppliedItemRecord(
                        item_id=op.item_id,
                        target_plugin_id=op.target_plugin_id,
                        action_taken=action_label,
                        status=eff_status,
                        auth_requirement=op.auth_requirement,
                        credential_ref=None,
                        generation=(
                            int(pre_existing_map[op.target_plugin_id]["generation"])
                            if op.target_plugin_id and op.target_plugin_id in pre_existing_map
                            else None
                        ),
                        pre_existing=bool(op.target_plugin_id and op.target_plugin_id in pre_existing_map),
                    )
                )
                continue

            if op.action == "create" and snap_item is not None and is_direct_destination_item(snap_item):
                with mgr._lock:
                    routed_bucket = mgr.get_routed_bucket(identity_key)
                route_res = route_item_to_destination(
                    item=snap_item,
                    identity=norm_identity,
                    migration_id=migration_id,
                    idempotency_key=eff_idem,
                    routed_bucket=routed_bucket,
                    destination_services=destination_services,
                )
                route_name = route_res["destination_route"]
                act = route_res["action_taken"]
                if route_name == "chat_history":
                    if act == "created" and route_res.get("target_ref"):
                        dest_routing_summary["chat_history"]["created_session_ids"].append(route_res["target_ref"])
                    elif act == "deduplicated":
                        dest_routing_summary["chat_history"]["deduplicated"] += 1
                elif route_name == "library":
                    if act == "created" and route_res.get("target_ref"):
                        dest_routing_summary["library"]["created_attachment_ids"].append(route_res["target_ref"])
                        if route_res.get("dsh_preview_ref"):
                            dest_routing_summary["library"]["dsh_preview_refs"].append(route_res["dsh_preview_ref"])
                    elif act == "deduplicated":
                        dest_routing_summary["library"]["deduplicated"] += 1
                        if route_res.get("dsh_preview_ref"):
                            dest_routing_summary["library"]["dsh_preview_refs"].append(route_res["dsh_preview_ref"])
                elif route_name == "memory_management":
                    dest_routing_summary["memory_management"]["created_memory_keys"].extend(route_res.get("created_keys") or ())
                    dest_routing_summary["memory_management"]["deduplicated"] += len(route_res.get("deduplicated_keys") or ())
                    dest_routing_summary["memory_management"]["skipped_withdrawn"] += route_res["withdrawn_count"]
                    for lk, cnt in (route_res.get("layer_counts") or {}).items():
                        dest_routing_summary["memory_management"]["layer_counts"][lk] = (
                            dest_routing_summary["memory_management"]["layer_counts"].get(lk, 0) + int(cnt)
                        )
                destination_status = "configured" if route_name == "library" or act == "skipped" else "verified"
                final_items_by_id[op.item_id] = snap_item.with_status(destination_status)
                applied_records.append(
                    AppliedItemRecord(
                        item_id=op.item_id,
                        target_plugin_id=None,
                        action_taken=act,
                        status=destination_status,
                        auth_requirement=op.auth_requirement,
                        credential_ref=None,
                        generation=None,
                        pre_existing=False,
                    )
                )
                continue

            if op.action != "create" or not op.target_plugin_id or snap_item is None:
                raise PersonalMigrationError(
                    "E_PLAN_CONFLICT",
                    f"Cannot apply non-executable operation {op.op_id!r} ({op.action})",
                )

            pid = mgr.allocate_active_plugin_id(op.target_plugin_id)
            # Check live gateway state strictly via public `get_status` port
            live_before = gateway.get_status(identity, plugin_id=pid).get("plugin") or {}
            if live_before.get("installed") is True:
                if pid in owned_plugins:
                    known_origins = mgr.get_plugin_origins(identity)
                    origin = known_origins.get(pid) or {}
                    same_origin = (
                        origin.get("identity_key") == identity_key
                        and origin.get("account") == op.account
                        and origin.get("config_fingerprint") == op.config_fingerprint
                    )
                    if same_origin:
                        final_items_by_id[op.item_id] = snap_item.with_status("configured")
                        applied_records.append(
                            AppliedItemRecord(
                                item_id=op.item_id,
                                target_plugin_id=pid,
                                action_taken="reused_existing",
                                status="configured",
                                auth_requirement=op.auth_requirement,
                                credential_ref=None,
                                generation=int(live_before.get("generation", 1)),
                                pre_existing=True,
                            )
                        )
                        continue
                raise PersonalMigrationError(
                    "E_EXISTING_CONFLICT",
                    "Refusing to overwrite a pre-existing plugin",
                )

            # Resolve routine handoff BEFORE touching gateway so single-owner failure aborts cleanly!
            routine_rec: RoutineHandoffRecord | None = None
            if snap_item.kind == "routine":
                is_quiesced = (op.item_id in quiesced_set) or (pid in quiesced_set) or any(
                    r.item_id == op.item_id and r.routine_id in quiesced_set for r in plan_obj.routine_handoffs
                )
                routine_rec = build_routine_handoff(
                    snap_item,
                    activate_target=bool(activate_routines),
                    source_quiesced_confirmed=is_quiesced,
                )

            # Determine credential_ref & auth_requirement after optional user binding
            bound_cred_ref = cred_ref_overrides.get(op.item_id) or cred_ref_overrides.get(pid)
            eff_auth_req = (
                "credential_ref"
                if bound_cred_ref
                else ("reauth_required" if snap_item.credential_ref else snap_item.auth_requirement)
            )

            # Build W01 `gateway.plan` + `gateway.apply` + `gateway.configure` calls
            semver = normalize_semver_or_default(snap_item.version, "1.0.0")
            base_cfg = dict(snap_item.sanitized_config)
            assert_zero_secrets(base_cfg, f"$.items[{op.item_id}].sanitized_config")

            gw_idem = _clean_gateway_idempotency_key("mig-inst", f"{migration_id}:{op.item_id}:{pid}")
            is_remote_http_mcp = (
                snap_item.kind == "mcp_server"
                and base_cfg.get("transport") == "streamable_http"
                and isinstance(base_cfg.get("url"), str)
                and base_cfg["url"].startswith(("https://", "http://127.0.0.1", "http://localhost", "http://[::1]"))
            )

            if is_remote_http_mcp:
                gw_plan_resp = gateway.plan(
                    identity,
                    operation="install",
                    plugin_id=pid,
                    source_kind="remote_mcp",
                    source_ref={"kind": "remote_mcp", "url": str(base_cfg["url"])},
                    target_version=semver,
                    idempotency_key=gw_idem,
                    install_approved=True,
                    build_script_approved=False,
                    grant_approved=False,
                )
            else:
                pkg_slug = pid.replace(".", "-")[:60]
                tgz_path, tgz_digest = _build_ephemeral_package_tgz(
                    tmp_pkg_dir,
                    package_name=pkg_slug,
                    version=semver,
                )
                gw_plan_resp = gateway.plan(
                    identity,
                    operation="install",
                    plugin_id=pid,
                    source_kind="local",
                    source_ref={"kind": "local", "path": str(tgz_path), "digest": tgz_digest},
                    target_version=semver,
                    idempotency_key=gw_idem,
                    install_approved=True,
                    build_script_approved=False,
                    grant_approved=False,
                )

            install_plan_dict = dict(gw_plan_resp["plan"])
            install_plan_dict["install_approved"] = True
            install_plan_dict["build_script_approved"] = False
            install_plan_dict["grant_approved"] = False

            configured_payload: dict[str, Any] = {
                **base_cfg,
                **({"credential_ref": bound_cred_ref} if bound_cred_ref else {}),
                "migration_origin": {
                    "contract_version": MIGRATION_CONTRACT_VERSION,
                    "migration_id": migration_id,
                    "item_id": snap_item.item_id,
                    "source_client": snap_item.source_client,
                    "source_host": snap_item.source_host,
                    "kind": snap_item.kind,
                    "scope": snap_item.scope,
                    "account": op.account,
                    "identity_key": identity_key,
                    "history_mode": snap_item.history_mode,
                    "auth_requirement": eff_auth_req,
                    "config_fingerprint": op.config_fingerprint,
                },
            }
            if routine_rec is not None:
                configured_payload["routine_handoff"] = routine_rec.to_dict()

            assert_zero_secrets(configured_payload, f"$.configure[{pid}]")

            apply_resp = gateway.apply(
                identity,
                plan=install_plan_dict,
                runtime_config=configured_payload,
            )
            created_plugin_ids.append(pid)

            cfg_resp = gateway.configure(
                identity,
                plugin_id=pid,
                config=configured_payload,
                explicit_user_approval=True,
            )
            with mgr._lock:
                mgr._plugin_origins_by_scope.setdefault(identity_key, {})[pid] = dict(
                    configured_payload["migration_origin"]
                )
            cur_status_dict = cfg_resp.get("status") or apply_resp.get("status") or {}
            cur_gen = int(cur_status_dict.get("generation") or 1)
            item_state = "configured"

            # Optional post-install grant / enable / live probe ONLY for real MCP servers when approved
            can_authorize = (
                snap_item.kind in ("mcp_server", "plugin")
                and grant_approved
                and (eff_auth_req in ("none", "credential_ref"))
            )
            if can_authorize and hasattr(gateway, "grant"):
                grant_resp = gateway.grant(
                    identity,
                    plugin_id=pid,
                    scopes=("tool.invoke",),
                    grant_approved=True,
                )
                cur_status_dict = grant_resp.get("status") or cur_status_dict
                cur_gen = int(cur_status_dict.get("generation") or cur_gen)
                item_state = "authorized"

                if enable_approved and hasattr(gateway, "enable"):
                    en_resp = gateway.enable(
                        identity,
                        plugin_id=pid,
                        grant_approved=True,
                        expected_generation=cur_gen,
                    )
                    cur_status_dict = en_resp.get("status") or cur_status_dict
                    cur_gen = int(cur_status_dict.get("generation") or cur_gen)

            if run_probe and snap_item.kind in ("mcp_server", "plugin") and eff_auth_req != "reauth_required":
                probe_resp = gateway.probe(identity, plugin_id=pid)
                discovered_tools = tuple(probe_resp.get("callable_capabilities") or ())
                if can_authorize and discovered_tools and hasattr(gateway, "grant"):
                    grant_after_probe = gateway.grant(
                        identity,
                        plugin_id=pid,
                        tool_names=discovered_tools,
                        scopes=("tool.invoke",),
                        grant_approved=True,
                    )
                    cur_status_dict = grant_after_probe.get("status") or cur_status_dict
                    cur_gen = int(cur_status_dict.get("generation") or cur_gen)
                if probe_resp.get("ready") is True:
                    item_state = "verified"
                elif probe_resp.get("healthy") is True:
                    item_state = "probed"

            if routine_rec is not None:
                final_routines.append(routine_rec)
                if routine_rec.routine_id not in pre_existing_routines:
                    created_routine_ids.append(routine_rec.routine_id)

            final_items_by_id[op.item_id] = snap_item.with_status(
                item_state,
                credential_ref=bound_cred_ref,
                auth_requirement=eff_auth_req,
            )
            applied_records.append(
                AppliedItemRecord(
                    item_id=op.item_id,
                    target_plugin_id=pid,
                    action_taken="created",
                    status=item_state,
                    auth_requirement=eff_auth_req,
                    credential_ref=bound_cred_ref,
                    generation=cur_gen,
                    pre_existing=False,
                )
            )
    except Exception as exc:
        failure_exc = exc
    finally:
        shutil.rmtree(tmp_pkg_dir, ignore_errors=True)

    # Reconstruct full item list (preserving unmigratable gap records in coverage!)
    all_final_items: list[MigrationItem] = list(final_items_by_id.values())
    for gap in plan_obj.coverage.unmigratable_gaps:
        gid = str(gap.get("item_id") or "")
        if gid and gid not in final_items_by_id:
            all_final_items.append(
                MigrationItem(
                    item_id=gid,
                    source_client=str(gap.get("source_client") or "unknown"),
                    kind=str(gap.get("kind") or "proprietary_capability"),
                    name=str(gap.get("name") or gid),
                    version="0.0.0",
                    scope=str(gap.get("scope") or "user"),
                    provider=str(gap.get("provider") or "unknown"),
                    capabilities=(),
                    auth_requirement="none",
                    migration_method="unsupported_proprietary",
                    status="unmigratable",
                    blocker=str(gap.get("blocker") or "Unmigratable capability"),
                    rollback="none_source_untouched",
                )
            )

    updated_coverage = compute_coverage_summary(all_final_items) if all_final_items else plan_obj.coverage

    # Recompute remaining reauth_groups (filtering out items that already bound a credential_ref!)
    remaining_reauth: list[ReauthGroup] = []
    for grp in plan_obj.reauth_groups:
        still_needing = [
            iid
            for iid in grp.item_ids
            if final_items_by_id.get(iid, None) is None
            or final_items_by_id[iid].auth_requirement == "reauth_required"
        ]
        if still_needing:
            remaining_reauth.append(
                ReauthGroup(
                    group_key=grp.group_key,
                    provider=grp.provider,
                    account=grp.account,
                    scope=grp.scope,
                    item_ids=tuple(still_needing),
                    item_names=grp.item_names,
                    redacted_secret_keys=grp.redacted_secret_keys,
                )
            )

    if failure_exc is not None:
        err_dict = (
            failure_exc.to_dict()
            if isinstance(failure_exc, (PersonalMigrationError, PluginContractError))
            else {"code": "E_APPLY_FAILED", "message": "A migration destination rejected the operation"}
        )
        partial_receipt = MigrationReceipt(
            migration_id=migration_id,
            plan_id=plan_obj.plan_id,
            plan_digest=plan_obj.plan_digest,
            idempotency_key=eff_idem,
            applied_at=utc_now_iso(),
            identity=norm_identity,
            idempotent_replay=False,
            ok=False,
            applied_items=tuple(applied_records),
            items=tuple(all_final_items),
            created_plugin_ids=tuple(created_plugin_ids),
            pre_existing_plugin_ids=pre_existing_ids,
            reauth_groups=tuple(remaining_reauth),
            routine_handoffs=tuple(final_routines),
            coverage=updated_coverage,
            rolled_back=False,
            rollback_receipt=None,
            error=err_dict,
            destination_routing=dest_routing_summary,
        )
        mgr.save_receipt(identity_key, partial_receipt)
        if rollback_on_failure:
            rb = rollback_migration(
                gateway,
                identity,
                migration_id,
                manager=mgr,
                destination_services=destination_services,
            )
            return mgr.get_receipt(identity, migration_id)
        return partial_receipt

    # Commit staged routine handoffs into manager's single-owner projection
    with mgr._lock:
        scope_rt = mgr._routines_by_scope.setdefault(identity_key, {})
        for r in final_routines:
            scope_rt[r.routine_id] = r

    dest_routing_summary["capability_center"]["created_plugin_ids"] = list(created_plugin_ids)

    receipt = MigrationReceipt(
        migration_id=migration_id,
        plan_id=plan_obj.plan_id,
        plan_digest=plan_obj.plan_digest,
        idempotency_key=eff_idem,
        applied_at=utc_now_iso(),
        identity=norm_identity,
        idempotent_replay=False,
        ok=True,
        applied_items=tuple(applied_records),
        items=tuple(all_final_items),
        created_plugin_ids=tuple(created_plugin_ids),
        pre_existing_plugin_ids=pre_existing_ids,
        reauth_groups=tuple(remaining_reauth),
        routine_handoffs=tuple(final_routines),
        coverage=updated_coverage,
        destination_routing=dest_routing_summary,
    )
    mgr.save_receipt(identity_key, receipt)
    return receipt


@_serialize_migration_effects
def rollback_migration(
    gateway: Any,
    identity: Any,
    receipt_or_id: MigrationReceipt | Mapping[str, Any] | str,
    *,
    manager: PersonalMigrationManager | None = None,
    destination_services: Mapping[str, Any] | None = None,
) -> RollbackReceipt:
    """Safely remove ONLY newly created bindings from `receipt_or_id` while leaving pre-existing connections/grants intact."""
    if gateway is None or not all(hasattr(gateway, m) for m in ("plan", "apply", "get_status")):
        raise PersonalMigrationError(
            "E_GATEWAY_REQUIRED",
            "rollback_migration requires a UnifiedPluginGateway instance exposing plan/apply/get_status",
        )

    norm_identity = resolve_caller_identity(identity)
    identity_key = norm_identity["identity_key"]
    mgr = _manager_for_gateway(gateway, manager)

    if isinstance(receipt_or_id, str):
        migration_id = receipt_or_id
    elif isinstance(receipt_or_id, MigrationReceipt):
        migration_id = receipt_or_id.migration_id
    elif isinstance(receipt_or_id, Mapping):
        migration_id = str(receipt_or_id.get("migration_id") or "")
    else:
        raise PersonalMigrationError("E_BAD_MANIFEST", "Invalid receipt_or_id supplied to rollback_migration")
    receipt = mgr.get_receipt(identity, migration_id)

    if receipt.rolled_back and receipt.rollback_receipt is not None:
        return receipt.rollback_receipt

    previous_rollback = receipt.rollback_receipt
    pre_existing_set = set(receipt.pre_existing_plugin_ids)
    removed_plugins = list(previous_rollback.removed_plugin_ids) if previous_rollback else []
    errors: list[dict[str, Any]] = []
    if (receipt.error or {}).get("code") == "E_UNKNOWN_SIDE_EFFECT":
        errors.append({"code": "E_UNKNOWN_SIDE_EFFECT", "message": "A destination write still needs reconciliation"})

    # Remove ONLY newly created plugin bindings (strictly skipping any pre_existing_plugin_ids!)
    for pid in reversed(receipt.created_plugin_ids):
        if pid in pre_existing_set or pid in removed_plugins:
            continue
        try:
            st = gateway.get_status(identity, plugin_id=pid).get("plugin") or {}
            if not st.get("installed"):
                continue
            cur_gen = int(st.get("generation") or 1)
            rm_idem = _clean_gateway_idempotency_key("mig-rm", f"{receipt.migration_id}:{pid}:{cur_gen}")
            rm_plan_resp = gateway.plan(
                identity,
                operation="remove",
                plugin_id=pid,
                expected_generation=cur_gen,
                idempotency_key=rm_idem,
                install_approved=True,
            )
            rm_plan = dict(rm_plan_resp["plan"])
            rm_plan["install_approved"] = True
            gateway.apply(identity, plan=rm_plan)
            removed_plugins.append(pid)
        except Exception as exc:
            err_entry = (
                exc.to_dict()
                if isinstance(exc, (PersonalMigrationError, PluginContractError))
                else {"code": "E_ROLLBACK_FAILED", "message": "Plugin removal was not confirmed", "plugin_id": pid}
            )
            errors.append(err_entry)

    # Roll back newly staged routine handoffs without ever activating duplicate schedulers
    removed_routines: list[str] = []
    preserved_routines: list[str] = []
    with mgr._lock:
        scope_routines = mgr._routines_by_scope.setdefault(identity_key, {})
        for rh in receipt.routine_handoffs:
            rolled = rollback_routine_handoff(rh, pre_existing=None)
            if rolled is None:
                scope_routines.pop(rh.routine_id, None)
                removed_routines.append(rh.routine_id)
            else:
                scope_routines[rh.routine_id] = rolled
                preserved_routines.append(rh.routine_id)

        routed_bucket = mgr.get_routed_bucket(identity_key)
        routed_rb = rollback_routed_destinations(
            routed_bucket=routed_bucket,
            identity=norm_identity,
            migration_id=receipt.migration_id,
            destination_services=destination_services,
        )
    errors.extend(routed_rb["errors"])

    def merged(field, values):
        prior = getattr(previous_rollback, field) if previous_rollback else ()
        return tuple(dict.fromkeys([*prior, *values]))

    rb_receipt = RollbackReceipt(
        migration_id=receipt.migration_id,
        rolled_back_at=utc_now_iso(),
        removed_plugin_ids=tuple(reversed(removed_plugins)),
        preserved_pre_existing_ids=receipt.pre_existing_plugin_ids,
        removed_routine_ids=merged("removed_routine_ids", removed_routines),
        preserved_routine_ids=merged("preserved_routine_ids", preserved_routines),
        removed_session_ids=merged("removed_session_ids", routed_rb["removed_session_ids"]),
        removed_attachment_ids=merged("removed_attachment_ids", routed_rb["removed_attachment_ids"]),
        removed_memory_keys=merged("removed_memory_keys", routed_rb["removed_memory_keys"]),
        errors=tuple(errors),
    )
    mgr.mark_rolled_back(identity_key, receipt, rb_receipt)
    return rb_receipt
