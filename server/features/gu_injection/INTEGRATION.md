# U26 exact host/producer contract

Exports:

- Backend `deploy.hermes.ui26_gu_injection`: `load_catalog_export(path)`, `capability_context(host_capabilities, catalog_export)`, `build_capability_prompt(context, catalog_export, examples=None)`, `append_capability_prompt(existing, addition)`, `augment_run_kwargs(run_kwargs, context, catalog_export)`, `CapabilityInjector`.
- Lab `feature.py`: `register(app)`; installs `app.services['gu_injection']` as a `CapabilityInjector`. Server-only per mount-v1; no browser entry needed.
- Read-only diagnostic route: `GET /api/features/gu_injection/sessions/<session_id>/capabilities`. Returns normalized capabilities and artifact digests. Unauthorized identity/session rejects, including fixture mode; no prompt-write route.
- Node `exportCatalog(catalogPath?, actionsPath?)` returns `{bundle, markdown, serialized}`. Default inputs are the integrated U13 `web/shared/genui/catalog.js` and U14 `web/features/gu_actions/actions.js`. Imports `GU_CAT`/`CATALOG_VERSION`, actual U13 compiler and U14 `actionKind`; no second handwritten production catalog/parser.

## I0/U07 and U01 wiring (shared owners only)

1. Publish this line's backend module with the other AssistHub modules; add the deployed AssistHub repository root to Python's import path so `deploy.hermes.ui26_gu_injection` resolves. In this isolated checkout tests use `.local/backend`. Never point at a dirty shared checkout.
2. Regenerate artifacts from the integrated U13/U14 candidate before packaging. The checked-in generated JSON/Markdown are outputs; edit only the canonical U13 catalog, this line's rules/examples or exporter and regenerate. No root package/lock/CI change is required by U26.
3. U07/I0 supplies trusted `request.auth` using mount-v1 shape. A mapping profile may carry `profile.genui = {channel, locale, supports_ui, protocol_version, catalog_version, components, supports_app}`. A profile ID may instead be resolved by I0's optional `app.services['genui_capability_provider'](auth, session_id)` set **before** U26 registration. This is a server-owned callback; it must use verified identity/profile/channel, never browser body/headers/tool output. No policy means text-only. The profile/identity source itself is unchanged.
4. In U01's normal chat **and streaming chat** pre-send path, after trusted identity/session validation, call the real adapter, before invoking the existing Hermes transport:

```python
prepared_body = app.services['gu_injection'].prepare_session_chat(
    request.auth, session_id, validated_native_body,
    trusted_instructions=existing_host_owned_instructions,
)
# Pass prepared_body to U01's existing native
# /api/sessions/{session_id}/chat or /chat/stream sender.
```

`validated_native_body` is U01's existing native payload, not a new API. `trusted_instructions` is the existing **server-owned** per-turn policy (or None); never source it from browser `instructions`/`system_message`. The adapter removes both browser fields because Hermes gives `system_message` precedence, appends the UI block, and preserves content/model/runtime/native fields. Hermes's persona/tool policy stays in its existing agent construction. Resolve errors truthfully (PermissionError to 403, ValueError to 503), before any send. Do not capture the service at U01 registration time; U26 registers later in workline order.
5. The U14 trusted Core action sender must pass ordinary turn text through the **same U01 preparation hook** on the way to Hermes. This preserves current controls/native session and puts the same capabilities on the next round. U26 does not add a chat sender, endpoint, session/run or SSE implementation.
6. For a host already inside Hermes, call `augment_run_kwargs(run_kwargs, trusted_context, catalog_export)` immediately before its existing `_run_agent(**run_kwargs)`; it uses the existing `ephemeral_system_prompt` argument. Use either the pre-send or internal hook once per turn, not both. Native `_prepare_session_chat` honors `instructions` as demonstrated by the actual fixed method test.

## Artifacts and rollback

`prompts/genui/catalog.generated.json` carries version, generated schema/summary, filtered-example metadata, rules and deterministic digests. App examples are included only when App is explicitly enabled and in the allowed components; examples needing unavailable components are excluded. Text-only prompts contain no UI fences/markup examples. State is owned by U13/Core, execution and fallback by U14, transport by U01; U26 needs no SQL migration/domain persistence.

I0/C0 wiring is not present in this worker's allowed write set. A precise insertion request is also in `tests/features/gu_injection/producer-wiring-request.md`. Source/local checks do not assert that those hooks are integrated. C0 must run a real model turn on the same U13/U14/U01 candidate and observe render/control/next turn and actual text channel output. Independent Luna acceptance remains separate.

Rollback removes the U26 service registration and these two owner-added call sites via a scoped normal revert. Domain state/data are preserved; no store migration or deletion is involved.
