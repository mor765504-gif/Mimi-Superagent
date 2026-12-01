"""4-way destination router for VNext18 Import and Migration (single DB, zero second store).

Routes imported artifacts strictly to their canonical VNext18 destinations:
1. `chat_history` -> `target_role` / session history projection
2. `library` -> `attachments` + canonical DSH `mimi-resource://` preview refs (`ui-sidebar-documentpreview`)
3. `memory_management` -> `mimi_memory` 4-layer memory (`layer_a_source`, `layer_b_reading_record`,
   `layer_c_derived_knowledge`, `layer_d_published_skill`)
4. `capability_center` -> `plugins` / `UnifiedPluginGateway` (Skills & MCP tools ready to use)
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
from typing import Any

from .hermes_importers import classify_memory_layer
from .models import (
    MEMORY_LAYERS,
    MigrationItem,
    assert_zero_secrets,
    build_dsh_resource_ref,
    canonical_json_sha256,
    resolve_destination_route,
    scrub_inline_secrets,
)


def _normalize_text(text: str) -> str:
    return " ".join(str(text or "").split()).strip().lower()


def _service_identity(identity: Mapping[str, Any]) -> dict[str, Any]:
    """Ensure verified normalized caller identities keep `authenticated=True` for host services."""
    out = dict(identity)
    if out.get("principal") and out.get("profile") and "authenticated" not in out:
        out["authenticated"] = True
    return out


def is_direct_destination_item(item: MigrationItem) -> bool:
    """Return True when `item` routes to `chat_history`, `library`, or `memory_management`."""
    route = resolve_destination_route(item.kind, item.sanitized_config)
    return route in ("chat_history", "library", "memory_management")


def route_item_to_destination(
    *,
    item: MigrationItem,
    identity: Mapping[str, Any],
    migration_id: str,
    idempotency_key: str,
    routed_bucket: dict[str, Any],
    destination_services: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Route a single non-plugin item to its canonical VNext18 destination (idempotent & deduplicated)."""
    route = resolve_destination_route(item.kind, item.sanitized_config)
    services = destination_services or {}
    svc_identity = _service_identity(identity)
    cfg = dict(item.sanitized_config or {})

    if route == "chat_history":
        sessions_map = routed_bucket.setdefault("chat_history", {})
        ext_id = str(cfg.get("external_id") or item.item_id)
        dedup_key = f"{item.source_client}:{ext_id}"
        for existing in sessions_map.values():
            if existing.get("dedup_key") == dedup_key:
                return {
                    "destination_route": "chat_history",
                    "action_taken": "deduplicated",
                    "target_ref": existing["session_id"],
                }
        session_id = f"mig-chat-{item.source_client}-{ext_id}"[:96]
        conv_payload = {
            "source_client": item.source_client,
            "external_id": ext_id,
            "title": str(cfg.get("title") or item.name),
            "created_at": cfg.get("created_at"),
            "messages": list(cfg.get("messages") or ()),
        }
        app_services = services.get("app_services")
        if app_services is not None:
            try:
                from server.features.target_role.feature import import_chat_history
            except ImportError:
                from frontend.server.features.target_role.feature import import_chat_history
            import_chat_history(app_services, svc_identity, [conv_payload], migration_id=migration_id)

        record = {
            "session_id": session_id,
            "dedup_key": dedup_key,
            "source_client": item.source_client,
            "external_id": ext_id,
            "title": conv_payload["title"],
            "created_at": conv_payload["created_at"],
            "messages": conv_payload["messages"],
            "message_count": len(conv_payload["messages"]),
            "history_mode": item.history_mode,
            "migration_id": migration_id,
        }
        assert_zero_secrets(record, f"$.routed.chat_history[{session_id}]")
        sessions_map[session_id] = record
        return {
            "destination_route": "chat_history",
            "action_taken": "created",
            "target_ref": session_id,
            "record": record,
        }

    if route == "library":
        lib_map = routed_bucket.setdefault("library", {})
        fname = str(cfg.get("filename") or item.name)
        src_ref = str(cfg.get("source_ref") or fname)
        att_digest = hashlib.sha256(f"{item.source_client}:{src_ref}:{fname}".encode("utf-8")).hexdigest()[:16]
        att_id = f"lib-att-{att_digest}"
        if att_id in lib_map:
            return {
                "destination_route": "library",
                "action_taken": "deduplicated",
                "target_ref": att_id,
                "dsh_preview_ref": lib_map[att_id].get("dsh_preview_ref"),
            }
        dsh_file_ref = str(cfg.get("dsh_preview_ref") or build_dsh_resource_ref("file", att_digest, fname))
        dsh_art_ref = build_dsh_resource_ref("artifact", migration_id, fname)
        att_payload = {
            "filename": fname,
            "mime_type": str(cfg.get("mime_type") or "application/octet-stream"),
            "size_bytes": int(cfg.get("size_bytes") or 0),
            "source_client": item.source_client,
            "source_ref": src_ref,
            "dsh_preview_ref": dsh_file_ref,
            "dsh_artifact_ref": dsh_art_ref,
            "extracted_preview": scrub_inline_secrets(str(cfg.get("extracted_preview") or ""))[:400],
        }
        app_services = services.get("app_services")
        if app_services is not None:
            try:
                from server.features.attachments.feature import register_library_attachments
            except ImportError:
                from frontend.server.features.attachments.feature import register_library_attachments
            register_library_attachments(app_services, svc_identity, [att_payload], migration_id=migration_id)

        record = {
            "attachment_id": att_id,
            **att_payload,
            "preview_component": "ui-sidebar-documentpreview",
            "destination_route": "library",
            "migration_id": migration_id,
        }
        assert_zero_secrets(record, f"$.routed.library[{att_id}]")
        lib_map[att_id] = record
        return {
            "destination_route": "library",
            "action_taken": "created",
            "target_ref": att_id,
            "dsh_preview_ref": dsh_file_ref,
            "dsh_artifact_ref": dsh_art_ref,
            "record": record,
        }

    if route == "memory_management":
        mem_map = routed_bucket.setdefault("memory_management", {})
        raw_entries = cfg.get("memory_entries")
        if not isinstance(raw_entries, list) or not raw_entries:
            # Fallback if an instruction item carries raw text
            summary = scrub_inline_secrets(str(cfg.get("text") or cfg.get("summary") or item.name)).strip()
            raw_entries = [{"summary": summary, "layer": classify_memory_layer(summary), "source_kind": "instruction"}] if summary else []

        prepared_entries: list[dict[str, Any]] = []
        created_keys: list[str] = []
        dedup_keys: list[str] = []
        layer_counts = {layer: 0 for layer in sorted(MEMORY_LAYERS)}

        for entry in raw_entries:
            if isinstance(entry, Mapping):
                raw_sum = scrub_inline_secrets(str(entry.get("summary") or "")).strip()
                layer = str(entry.get("layer") or classify_memory_layer(raw_sum))
            else:
                raw_sum = scrub_inline_secrets(str(entry or "")).strip()
                layer = classify_memory_layer(raw_sum)
            if layer not in MEMORY_LAYERS:
                layer = "layer_c_derived_knowledge"
            if not raw_sum:
                continue
            norm = _normalize_text(raw_sum)
            digest = hashlib.sha256(f"{item.source_client}:{layer}:{norm}".encode("utf-8")).hexdigest()[:16]
            skey = f"mig:{item.source_client}:{layer}:{digest}"
            if skey in mem_map or any(_normalize_text(v.get("raw_summary", "")) == norm for v in mem_map.values()):
                dedup_keys.append(skey)
                continue
            prepared_entries.append({
                "subject_key": skey,
                "summary": raw_sum[:500],
                "layer": layer,
                "source_client": item.source_client,
            })

        mimi_mem = services.get("mimi_memory")
        core_imported_by_key: dict[str, dict[str, Any]] = {}
        if mimi_mem is not None and prepared_entries and hasattr(mimi_mem, "import_four_layer_memories"):
            mem_res = mimi_mem.import_four_layer_memories(
                svc_identity,
                prepared_entries,
                migration_id=migration_id,
                idempotency_key=idempotency_key,
            )
            for rec in mem_res.get("imported") or ():
                if isinstance(rec, Mapping) and rec.get("subject_key"):
                    core_imported_by_key[str(rec["subject_key"])] = dict(rec)

        for prep in prepared_entries:
            skey = prep["subject_key"]
            layer = prep["layer"]
            core_rec = core_imported_by_key.get(skey) or {}
            record = {
                "subject_key": skey,
                "context_id": core_rec.get("context_id") or skey,
                "scope": core_rec.get("scope") or item.scope,
                "version": core_rec.get("version") or 1,
                "layer": layer,
                "raw_summary": prep["summary"],
                "summary": core_rec.get("summary") or prep["summary"],
                "source_client": item.source_client,
                "migration_id": migration_id,
            }
            assert_zero_secrets(record, f"$.routed.memory_management[{skey}]")
            mem_map[skey] = record
            created_keys.append(skey)
            layer_counts[layer] += 1

        action_taken = "created" if created_keys else ("deduplicated" if dedup_keys else "skipped")
        return {
            "destination_route": "memory_management",
            "action_taken": action_taken,
            "created_keys": created_keys,
            "deduplicated_keys": dedup_keys,
            "layer_counts": layer_counts,
        }

    return {"destination_route": "capability_center", "action_taken": "skipped"}


def retrieve_four_layer_memories(
    routed_bucket: Mapping[str, Any],
    *,
    identity: Mapping[str, Any] | None = None,
    query: str = "",
    layer: str | None = None,
    mimi_memory: Any | None = None,
) -> dict[str, Any]:
    """Retrieve migrated 4-layer memories via `mimi_memory` (if wired) and unified workspace index."""
    if layer is not None and layer not in MEMORY_LAYERS:
        raise ValueError(f"Invalid memory layer {layer!r}")

    items_by_key: dict[str, dict[str, Any]] = {}
    if mimi_memory is not None and identity is not None and hasattr(mimi_memory, "retrieve_memories"):
        core_res = mimi_memory.retrieve_memories(_service_identity(identity), query=query, layer=layer)
        for row in core_res.get("items") or ():
            skey = str(row.get("subject_key") or row.get("context_id") or "")
            if skey:
                items_by_key[skey] = dict(row)

    q = _normalize_text(query)
    mem_map = routed_bucket.get("memory_management") if isinstance(routed_bucket, Mapping) else {}
    if isinstance(mem_map, Mapping):
        for skey, rec in mem_map.items():
            if not isinstance(rec, Mapping):
                continue
            if layer and rec.get("layer") != layer:
                continue
            text = str(rec.get("summary") or rec.get("raw_summary") or "")
            if q and q not in _normalize_text(text) and q not in str(skey).lower():
                continue
            items_by_key.setdefault(str(skey), dict(rec))

    layer_summary = {lk: 0 for lk in sorted(MEMORY_LAYERS)}
    for rec in items_by_key.values():
        lk = str(rec.get("layer") or "layer_c_derived_knowledge")
        if lk in layer_summary:
            layer_summary[lk] += 1

    ordered = sorted(items_by_key.values(), key=lambda r: (str(r.get("layer") or ""), str(r.get("subject_key") or "")))
    return {
        "query": query,
        "layer": layer,
        "count": len(ordered),
        "layer_counts": layer_summary,
        "items": ordered,
    }


def rollback_routed_destinations(
    *,
    routed_bucket: dict[str, Any],
    identity: Mapping[str, Any],
    migration_id: str,
    destination_services: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Remove ONLY records created by `migration_id` across Chat History, Library, and 4-layer Memory."""
    services = destination_services or {}
    svc_identity = _service_identity(identity)
    app_services = services.get("app_services")
    mimi_mem = services.get("mimi_memory")

    # 1. Chat History
    sessions_map = routed_bucket.get("chat_history")
    removed_sessions: list[str] = []
    if isinstance(sessions_map, dict):
        to_rm = [sid for sid, rec in sessions_map.items() if isinstance(rec, Mapping) and rec.get("migration_id") == migration_id]
        if to_rm and app_services is not None:
            try:
                from server.features.target_role.feature import rollback_imported_chat_history
            except ImportError:
                from frontend.server.features.target_role.feature import rollback_imported_chat_history
            rollback_imported_chat_history(app_services, svc_identity, to_rm, migration_id=migration_id)
        for sid in to_rm:
            sessions_map.pop(sid, None)
            removed_sessions.append(sid)

    # 2. Library Attachments
    lib_map = routed_bucket.get("library")
    removed_attachments: list[str] = []
    if isinstance(lib_map, dict):
        to_rm_att = [aid for aid, rec in lib_map.items() if isinstance(rec, Mapping) and rec.get("migration_id") == migration_id]
        if to_rm_att and app_services is not None:
            try:
                from server.features.attachments.feature import rollback_library_attachments
            except ImportError:
                from frontend.server.features.attachments.feature import rollback_library_attachments
            rollback_library_attachments(app_services, svc_identity, to_rm_att, migration_id=migration_id)
        for aid in to_rm_att:
            lib_map.pop(aid, None)
            removed_attachments.append(aid)

    # 3. Memory Management (4-layer)
    mem_map = routed_bucket.get("memory_management")
    removed_memories: list[str] = []
    if isinstance(mem_map, dict):
        to_rm_mem = [
            dict(rec)
            for rec in mem_map.values()
            if isinstance(rec, Mapping) and rec.get("migration_id") == migration_id
        ]
        if to_rm_mem and mimi_mem is not None and hasattr(mimi_mem, "rollback_imported_memories"):
            mimi_mem.rollback_imported_memories(svc_identity, to_rm_mem, migration_id=migration_id)
        for rec in to_rm_mem:
            skey = str(rec.get("subject_key") or "")
            if skey:
                mem_map.pop(skey, None)
                removed_memories.append(skey)

    return {
        "removed_session_ids": removed_sessions,
        "removed_attachment_ids": removed_attachments,
        "removed_memory_keys": removed_memories,
    }
