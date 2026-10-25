# U09 exact shared-owner requests (not applied by this worker)

1. Core migration: integrate `ui26_schema_attachments.sql` through the existing
   `core/assisthub_core/store.py:MIGRATIONS` and
   `core/assisthub_core/contracts.py:SCHEMA_VERSION`, assigning the current next
   free version. Do not run feature DDL on mount or open a second Store writer.
2. In the existing trusted Core writer process construct:

   ```python
   from adapters.multimodal.ui26_materials import AttachmentMaterials, HermesMessageReader
   attachments = AttachmentMaterials(
       existing_core_host,
       registry_root=configured_private_root,
       allowed_mimes=configured_browser_material_mimes,
       message_reader=HermesMessageReader(existing_hermes_request),
   )
   ```

   `existing_hermes_request(method,path)` delegates to the actual authenticated
   native Hermes host transport. Its only read path here is
   GET `/api/sessions/{session_id}/messages?limit=500&order=oldest&offset=N`.
   `existing_core_host` is the current CoreServiceHost over its existing Store.
   The upload fixture composition in isolated_host.py actually exercises this
   in-process object and the real I0 HTTP host.
3. I0's normal app assembly injects `app.services['attachments']` with that
   object when co-hosted, or its owner-only trusted IPC client if separate.
   Required IPC signature is exactly `call(operation,payload,identity)` and must
   dispatch to this implemented object in Core's writer process, after binding
   trusted host identity. It is NOT a currently existing Core wire domain or
   model tool. If separate-process routing is selected, I0 exclusively owns
   registration in service_host.py/server.py; this worker has not invented a
   callable deployed Core endpoint or bypassed the single writer.
4. Normal U09 `register(app)` is auto-discovered. All adapter endpoints and
   JSON fields are enumerated in server/features/attachments/README.md.
   Host max must match the actual 32 MiB HTTP envelope including base64/JSON;
   the real isolated app used Core max 1 MiB. Use a configured 16 MiB browser
   Core policy, or change the shared body cap before advertising higher values.
5. For link reuse inject `ShareIntakeMaterials(existing_share_intake,
   bindings={(principal,profile,native_session_id):test_channel})` as
   `app.services['attachment_links']`. Existing class is
   `adapters.share_intake.service.ShareIntake`; its configured LinkHost remains
   authoritative. The unique channel mapping prevents cross-session snapshot
   reuse. Configure only isolated test senders for joint acceptance.
6. U01 imports `getAttachments` or dispatches its registered preparation,
   commit and history-render actions. Exact data and recovery behavior are in
   web/features/attachments/README.md. No duplicate chat transport is requested.
