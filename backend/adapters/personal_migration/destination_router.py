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
    PersonalMigrationError,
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
        ext_id = str(cfg.get("external_id") or cfg.get("session_ref") or item.item_id)
        prefix = f"mig-chat-{item.source_client}-"
        if len(prefix + ext_id) > 96:
            ext_id = "sha256-" + hashlib.sha256(ext_id.encode("utf-8")).hexdigest()
        dedup_key = f"{item.source_client}:{ext_id}"
        session_id = prefix + ext_id
        conv_payload = {
            "source_client": item.source_client,
            "external_id": ext_id,
            "title": str(cfg.get("title") or item.name),
            "created_at": cfg.get("created_at"),
            "messages": [
                {**{key: msg[key] for key in ("message_id", "text", "created_at", "model") if key in msg},
                 "role": msg["role"]}
                for msg in cfg.get("messages") or ()
                if isinstance(msg, Mapping) and msg.get("role") in ("user", "assistant")
            ],
        }
        existing = sessions_map.get(session_id)
        if existing is not None:
            if any(existing.get(key) != value for key, value in conv_payload.items()):
                raise PersonalMigrationError("E_EXISTING_CONFLICT", "A different version of this conversation is already imported")
            return {"destination_route": "chat_history", "action_taken": "deduplicated", "target_ref": session_id}
        assert_zero_secrets(conv_payload)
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
            "history_mode": "readonly_artifact_summary",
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
        existing = lib_map.get(att_id)
        dsh_file_ref = (
            existing["dsh_preview_ref"] if existing else build_dsh_resource_ref("file", att_digest, fname)
        )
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
        if existing is not None:
            if any(existing.get(key) != att_payload[key] for key in ("mime_type", "size_bytes", "extracted_preview")):
                raise PersonalMigrationError("E_EXISTING_CONFLICT", "A different version of this attachment is already imported")
            return {
                "destination_route": "library",
                "action_taken": "deduplicated",
                "target_ref": att_id,
                "dsh_preview_ref": dsh_file_ref,
            }
        assert_zero_secrets(att_payload)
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
            "original_available": False,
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
        prepared_norms: set[str] = set()
        created_keys: list[str] = []
        dedup_keys: list[str] = []
        withdrawn_count = 0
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
            raw_sum = raw_sum[:500].strip()
            norm = _normalize_text(raw_sum)
            digest = hashlib.sha256(f"{item.source_client}:{layer}:{norm}".encode("utf-8")).hexdigest()[:16]
            skey = f"mig:{item.source_client}:{layer}:{digest}"
            if norm in prepared_norms or (
                services.get("mimi_memory") is None
                and any(_normalize_text(v.get("raw_summary", "")) == norm for v in mem_map.values())
            ):
                dedup_keys.append(skey)
                continue
            prepared_norms.add(norm)
            prepared_entries.append({
                "subject_key": skey,
                "summary": raw_sum,
                "layer": layer,
                "source_client": item.source_client,
            })

        mimi_mem = services.get("mimi_memory")
        if mimi_mem is None and services.get("app_services") is not None:
            raise PersonalMigrationError("E_DESTINATION_UNAVAILABLE", "Memory Management is unavailable")

        for prep in prepared_entries:
            skey = prep["subject_key"]
            layer = prep["layer"]
            core_rec: Mapping[str, Any] = {}
            if mimi_mem is not None:
                mem_res = mimi_mem.import_four_layer_memories(
                    svc_identity,
                    [prep],
                    migration_id=migration_id,
                    idempotency_key=migration_id,
                )
                imported = mem_res.get("imported") or ()
                if mem_res.get("deduplicated") and not imported:
                    dedup_keys.append(skey)
                    continue
                if len(imported) != 1 or not imported[0].get("context_id"):
                    skipped = mem_res.get("skipped") or ()
                    reason = skipped[0].get("reason") if skipped else None
                    if reason == "withdrawn":
                        withdrawn_count += 1
                        continue
                    if reason in ("version_conflict", "scope_revision_conflict"):
                        raise PersonalMigrationError("E_EXISTING_CONFLICT", "Memory changed during import")
                    raise PersonalMigrationError("E_UNKNOWN_SIDE_EFFECT", "Memory destination did not confirm the write")
                core_rec = imported[0]
                skey = core_rec["subject_key"]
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
            "withdrawn_count": withdrawn_count,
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
    if mimi_memory is None and isinstance(mem_map, Mapping):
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
    errors: list[dict[str, Any]] = []
    if isinstance(mem_map, dict):
        to_rm_mem = [
            dict(rec)
            for rec in mem_map.values()
            if isinstance(rec, Mapping) and rec.get("migration_id") == migration_id
        ]
        for rec in to_rm_mem:
            skey = str(rec.get("subject_key") or "")
            if not skey:
                continue
            try:
                if mimi_mem is None and app_services is not None:
                    raise PersonalMigrationError("E_DESTINATION_UNAVAILABLE", "Memory Management is unavailable")
                removed = _withdraw_memory(mimi_mem, svc_identity, rec, migration_id)
            except Exception:
                errors.append({"code": "E_ROLLBACK_FAILED", "message": "Memory withdrawal was not confirmed", "subject_key": skey})
                continue
            mem_map.pop(skey, None)
            if removed:
                removed_memories.append(skey)

    return {
        "removed_session_ids": removed_sessions,
        "removed_attachment_ids": removed_attachments,
        "removed_memory_keys": removed_memories,
        "errors": errors,
    }


def _withdraw_memory(memory, identity, record, migration_id):
    if memory is None:
        return True  # Adapter-only projection.
    scope = record["scope"]
    key = record["subject_key"]
    snapshot = memory.snapshot(identity, scope)
    fact = next((row for row in snapshot["facts"] if row["subject_key"] == key), None)
    if fact is None:
        return True
    if fact["context_id"] != record["context_id"] or fact["version"] != record["version"]:
        return False  # A later correction or replacement belongs to the user.
    result = memory.mutate(identity, "forget", {
        "scope": scope,
        "subject_key": key,
        "request_key": "migration-undo:" + canonical_json_sha256([migration_id, key])[7:],
        "expected_version": record["version"],
        "expected_scope_revision": snapshot["scope_revision"],
    })
    if result["receipt"]["applied"] is not True:
        raise PersonalMigrationError("E_ROLLBACK_FAILED", "Memory destination did not confirm withdrawal")
    return True
