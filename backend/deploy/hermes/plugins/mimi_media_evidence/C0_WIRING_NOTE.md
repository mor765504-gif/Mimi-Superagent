# C0 Wiring Note · `mimi_media_evidence` & Search Evidence Media Tools (W06)

This document records the exact current Hermes/ProductRuntime tool registration paths observed in the repository and the minimal C0-only integration steps required to wire W06 (`mimi_media_evidence` + `image_search` / `resolve_media_ref`) without breaking Parallel web defaults, existing schemas, or Core SQLite schema.

## 1. Observed Current Paths (Goal #1 Inspection)

1. **Default Hermes Web Backend (Preserved)**
   - Native Hermes sessions expose `web_search(query, limit)` and `web_extract(urls, char_limit)` backed by `parallel` (`web.search_backend=parallel`, `web.extract_backend=parallel`; documented in `deploy/hermes/plugins/mimi_search_strategy/README.md` & `policy.md`).
   - `mimi_search_strategy` (`deploy/hermes/plugins/mimi_search_strategy/__init__.py`) is strictly a `pre_llm_call` context hook with zero network I/O and zero provider switching.
2. **Owned Plugin Installation & Enablement (`deploy/mimi_cli/mimi_context_features.py` & `mimi_product_runtime.py`)**
   - `mimi_context_features.py` defines `PLUGINS = ('mimi_memory', 'mimi_tavern', 'mimi_capabilities', 'mimi_search_strategy', 'mimi_orchestration')` and copies/enables them into `hermes-home/plugins/` and `config.yaml` (`plugins.enabled`).
   - `mimi_product_runtime.py` copies `mimi_search_strategy` and `mimi_orchestration` during startup and mounts `assisthub-core` as an owned MCP server.
3. **Search Evidence MCP Server (`adapters/search_evidence/mcp_server.py`)**
   - Configured optionally (e.g. `deploy/hermes/secretary-school/config.sample.yaml` under `mcp_servers.search-evidence`), not unconditionally enabled in `mimi_product_runtime.py`.
   - `tools_list()` defaults to the 3 legacy tools (`search_sources`, `read_source`, `build_evidence`) to preserve `test_mcp_server.py::test_schemas`; setting `ASSISTHUB_SEARCH_MEDIA_TOOLS=1` (or calling `tools_list(include_media=True)` / `all_tools_list()`) advertises `image_search` and `resolve_media_ref`. `call_tool(...)` always accepts all 5 tools.
4. **Native Turn Scope & Existing Message Metadata (`deploy/hermes/ui26_native_turn.py` & `ui26_message_identity.py`)**
   - Signed turns run inside `ui26_native_turn.conversation(binding, turn, agent)` using `ContextVar` scoping (`operation_scope` + `memory_evidence_scope`).
   - Persistent per-message metadata is already stored in native `SessionDB` `messages.display_metadata` JSON (e.g. `ui26_chat_identity_v1`, `ui26_signed_user_source_v1`), requiring **zero second SQLite DB** and **zero Core schema migration**.

---

## 2. Minimal C0 Integration Checklist (C0-Owned Files Only)

### A. Enable the `mimi_media_evidence` plugin (`deploy/mimi_cli/mimi_context_features.py` & `mimi_product_runtime.py`)
1. Add `'mimi_media_evidence'` to `PLUGINS` in `deploy/mimi_cli/mimi_context_features.py` (line 14) so `install_plugins(...)` and `prepare_profiles(...)` copy `deploy/hermes/plugins/mimi_media_evidence/` into `hermes-home/plugins/` and append `'mimi_media_evidence'` to `plugins.enabled`.
2. In `deploy/mimi_cli/mimi_product_runtime.py` (line 117), include `'mimi_media_evidence'` alongside `'mimi_search_strategy'` and `'mimi_orchestration'` when bootstrapping `hermes-home/plugins`.
3. Do **not** alter `web.search_backend` or `web.extract_backend`; `parallel` remains the default web backend.
4. Optional SearXNG image discovery: pass `SEARXNG_BASE_URL` (or `host_ctx['searxng_url']`) only when the host explicitly configures a SearXNG instance. When unset, `SearXNGImageProvider` returns `unavailable` with zero network I/O and page image extraction + Parallel web search continue unaffected.

### B. Bind Turn Scope & Persist/Restore Message Metadata (`deploy/hermes/ui26_native_turn.py` / API turn lifecycle)
1. Instantiate one host-owned `MediaEvidenceProjector(hmac_key=...)` per `ProductRuntime` (deriving `hmac_key` from existing host authority key material, never from browser input).
2. Inside the native turn lifecycle (alongside `ui26_native_turn.conversation(...)`), wrap agent execution with:
   ```python
   from mimi_media_evidence import bind_turn_scope
   from adapters.search_evidence.ref_binding import RefScope

   scope = RefScope(
       owner_ref=binding.owner,
       profile_id=profile,
       session_id=effective_native_sid,
       run_id=run_id,
       message_id=stream_message_id,
   )
   with bind_turn_scope(scope, projector=media_projector, host_ctx=host_web_ctx, event_sink=emit_sse_event):
       ...
   ```
3. Before starting a turn on an existing session, restore prior bindings from existing native `SessionDB` (zero re-search):
   ```python
   media_projector.load_from_session_db(session_db, session_id=effective_native_sid, scope=scope)
   ```
4. On assistant message finalization (alongside `ui26_message_identity.saved_identity(...)`), run:
   ```python
   finalized = media_projector.finalize_message_evidence(final_response, scope=scope)
   media_projector.persist_to_session_db(
       session_db,
       session_id=effective_native_sid,
       message_id=assistant_row_id,
       metadata_payload=finalized['metadata'],
   )
   emit_sse_event(finalized['event'])
   ```
   This writes strictly under `messages.display_metadata['mimi_media_evidence_v1']` while preserving `ui26_chat_identity_v1` and all other metadata domains.

### C. Optional MCP Server Exposure (`search-evidence`)
- If exposing `adapters.search_evidence.mcp_server` as a standalone MCP server in `config.yaml`, set `ASSISTHUB_SEARCH_MEDIA_TOOLS=1` in its `env` and include `image_search` and `resolve_media_ref` in `tools.include`.

### D. Frontend Wiring (`frontend/web/shared/chat/{session.js,mimi-ui-events.js}`)
1. When processing `mimi-ui/1` `tool.status` (`search.bindings`) and `genui.state` (`state_key === 'mimi_media_evidence_v1'`) events — and when loading history messages containing `display_metadata.mimi_media_evidence_v1` — populate the active session's local read-only ref map keyed by `(session_id, ref)`.
2. Pass `resolveRef: (ref, scope) => ...` in `renderContext` (`X.resolveRef`) to W07/W08/W11 leaves, enforcing active `(owner_ref, profile_id, session_id)` match and passing through `status: 'remote_unavailable'` and `unverified` states verbatim.

---

## 3. Rollback

- Remove `'mimi_media_evidence'` from `PLUGINS` / `plugins.enabled` (or set `MIMI_MEDIA_EVIDENCE_DISABLED=1`).
- Existing `messages.display_metadata['mimi_media_evidence_v1']` entries are inert JSON keys on existing `SessionDB` rows and require no schema rollback.
