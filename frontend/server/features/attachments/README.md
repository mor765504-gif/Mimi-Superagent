# Host assembly (I0)

The feature exports synchronous `register(app)` under mount-v1. All routes are
new U09 adapter routes under `/api/features/attachments`, not existing Core or
Hermes endpoints. Payloads reject extra fields, including owner/path/scope.

Inject `app.services['attachments'] = AttachmentMaterials(core_host,
registry_root=<private isolated root>, allowed_mimes=<actual host policy>,
message_reader=HermesMessageReader(<trusted host request(method,path)>))` from
`adapters.multimodal.ui26_materials`. `core_host` is the existing privileged
CoreServiceHost with ASSISTHUB_MATERIAL_STAGING_DIR and
ASSISTHUB_MATERIAL_MAX_BYTES configured. Its same Core Store owns persistence.
Do not open another writer in the lab. For out-of-process Core, I0 must expose
this service's call at the trusted host boundary and inject its client here.

I0 alone registers `core/assisthub_core/ui26_schema_attachments.sql` as the next
migration using the current Core mechanism. No version is reserved here; feature
mount never runs DDL. The SQL and implementation are in `.local/backend` for C0's
companion collection, not in shared main. No root registry was edited.

GET routes: policy(session_id), lookup/original(session_id,request_key),
history(session_id,message_id). POST: upload(session_id,request_key,original_name,
declared_mime,content_base64), cancel(session_id,request_key),
bind(session_id,request_keys,message_id). JSON/base64 preserves real bytes under
mount-v1. I0's request-body cap must accommodate base64 plus JSON overhead for
its configured material max; this feature checks decoded size against that max.
All requests use trusted request.auth {authenticated,principal,profile,
allowed_sessions,allowed_seats}. Native message reader uses existing GET
/api/sessions/{session_id}/messages with oldest-first pagination.

Upload returns per-item stages (registered/failed/cancelled/bound), full immutable
MaterialRef and errors. request_key deduplicates THIS Core upload, not a Hermes
POST. Core adoption is real and its receipt hash is checked. Ref.blob_ref is a
source-scoped opaque registry identity (as in native school ingress), while
sha256 is Core's actual content key. This avoids identical bytes in two native
sessions overwriting source binding. Media uses existing MaterialRegistry;
documents extend its private layout in a separate document catalogue because
its public category list excludes documents. Original reads reuse registry owner/full-ref lookup and its controlled file opener,
with independent size/hash/stat checks (processing MIME gaps do not reject originals). Cancel marks unsent state and removes
transient staging/preview; adopted immutable originals/domain data are retained.
Sent material cancellation rejects; UI chip removal never deletes sent data.

## DSH preview boundary

Workspace routes accept session-relative paths under host-configured, symlink-free
roots. Each component is opened relative to a pinned directory descriptor.
The raw and metadata preview routes validate ZIP, TAR, EPUB, DOCX, PPTX and XLSX
snapshots before handing them to the browser. The preview budgets are 16 MiB
input, 32 MiB expanded, 8 MiB per archive member, and 4,096 members with at most
500 listed. ZIP preview supports single-disk stored and deflated entries.
Workspace originals can be downloaded via `workspace/raw?…&download=1` with the
same session, path and raw file size checks.

`original?…&preview=1` adds the preview policy result as `preview_error` while
preserving the authorized original bytes for download. The attachment UI uses
this result before passing containers to the shared DSH renderer.

Optional existing link host (`adapters.share_intake.service.ShareIntake`): inject app.services['attachment_links'] =
ShareIntakeMaterials(real_ShareIntake_instance, bindings={
(principal,profile,session_id):existing_test_channel}). No alternate downloader.
Channels must have unique native-session binding and isolated test senders;
LinkHost's existing delivery behavior is not disabled or repeated. POST
links/create(session_id,text,requested_outputs), links/apply(session_id,snapshot_id,
proposal_set_hash,proposal_ids), links/dismiss(session_id,snapshot_id,
proposal_set_hash) preserve actual native results and enforce snapshot channel.
C0 configures any external/production source and execution; this worker does none.
