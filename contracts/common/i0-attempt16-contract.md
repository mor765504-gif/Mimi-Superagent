# I0 attempt16: capture publisher / reader / shared factory

Construction baseline UI `1e9e47f43be13a103df52e544c2fa810c91683f7`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`. U08 port:
`../U08/tests/features/preferences/U08-a4-I0-contract.md` (read only).
Existing attachment source/joint/final VPS ten checks are inherited, not rerun.

## Frozen additive interfaces (written before implementation)

* `patch_bili_round_scoring.patch_stopped_copy(root)` preflights the entire
  exact original or exact patched round AND exact storage SHA before writing.
  C0 supplies an explicit STOPPED ISOLATED copy. No installed production patch.
* Optional env `UI26_BILI_CAPTURE_CONTEXT` is an absolute private context JSON
  path selected by the job host, never by search/model/browser output.
  Absence leaves the original round unchanged. Immediately before scratch
  cleanup the patch calls `publish_round_capture(done, scratch, storage_path)`.
* Context schema `mimi.bili.capture.context.v1`: exact `schema,job_id,capture_id,
  scope,artifact_dir`. Scope is `{principal,profile_id,profile}` with the current
  U08 profile dict (including timezone). Existing job/capture identities are
  REQUIRED host inputs; no UUID, timestamp or content hash substitutes for them.
* Publisher atomically writes private `capture-v1.json` in that already existing
  private job/attempt directory, using the installed storage.atomic_json.
  Schema `mimi.bili.capture.v1`: exact `schema,context,producer,records`.
  Producer identifies original round SHA and storage SHA. Each record has exact
  `bvid,source_event_id,text,segments,provenance`; segment entries contain only
  original text. Transcript is the original round's full `" ".join(...)`.
  Provenance gives original watch-file SHA256/byte length, UTF-8 text SHA256,
  and explicit transformation / original_bytes_retained=false. Raw watch bytes
  are hashed before scratch cleanup but not copied (may include private URLs).
  No title, author display name, URL, cookie, headers or other watch metadata.
* Limits: 4 MiB watch/artifact/context bound (context 16 KiB), 100 videos,
  10000 segments/video, 200000 transcript characters/video (U08 input bound).
  No truncation. Invalid/missing/oversize capture writes a rejection artifact
  with schema `mimi.bili.capture.rejected.v1` and category only. Human digest,
  cursor, search/watch, seen and cleanup remain the original round's behavior.
* Event ID `bili-capture:v1:` + SHA256(canonical JSON `[job_id,capture_id,bvid]`).
  Ref is `<event-id>:transcript`. Same attempt retry cannot replace a different
  artifact; immutable publication compares full bytes/records, no hidden rekey.
* `CaptureRoundPort(...).runner(argv, **kwargs)` binds the context to the actual
  round subprocess without printing content. `.captured_sources(digest)` reads
  ONLY its exact current artifact after successful round, never the digest.
  It validates current scope, stable IDs, hashes, producer and full segments;
  then current U07 read grant + authenticated `BiliAPI.resolve_video(bvid)`
  supply canonical `{content_id,bvid,aid,mid}`. All records resolve before yield.
  Missing author evidence is `[]`; this leaf invents no author history.
* `build_scoring_job(...)` constructs actual U08
  `HermesRatingAnalysis.from_api_host(...)` and `MimiBiliScoring(...)`, and returns
  exact U08 main kwargs including `runner,scoring,captured_sources`. Current
  identity/interests/PreferencesClient/BiliAPI/U07 service/account, native
  api_host/session/key/profile home and existing execution guard are REQUIRED.
  `threshold,author_threshold,folder_id` are explicit setup inputs, may be None.
  Optional `round_runner` is the existing subprocess transport port (default
  subprocess.run); C0 can bind authored local MCP/watch endpoints to the real
  staged round without changing native inference or installing a new runtime.
  The shared `bili_job_factory(..., scoring_setup=...)` opts into this binding;
  old calls without setup retain their existing kwargs.
* Factory resolves U07's string profile separately from U08's timezone dict;
  never passes that dict as a U07 scope key. Native profile scope is explicit,
  native current home and DB user_id/profile_name/session_key/model are checked.
  Existing host `native_execution_scope()` admits the invocation under its
  lifecycle/concurrency guard; no new lock/timer/controller or config mutation.
  After entering that guard, current Core preference and U07 read permission are
  checked again before the native adapter can run. U07's currently bound source
  must expose the SAME BiliAPI object's bound methods installed by the existing
  `bind_connection_sources`; capability installation does not grant writes.
  U08 alone owns analysis reservation/replay, strict parser, tools and effects.

Build DAG: frozen port -> patcher/publisher -> runner/reader -> shared factory.
Acceptance DAG: exact private source execution with authored MCP/watch ports ->
full artifact -> native ID resolution -> declared scoring port once before job
report; negatives for changed scope/IDs/missing/oversize, no opt-in parity and
unknown/partial patch preflight; accepted U08 native integration -> C0 synthetic
actual selected Mimi with fake Bili effect transport -> independent Luna review.

Write set: backend NEW `deploy/mimi_cli/{ui26_bili_scoring_host,
patch_bili_round_scoring}.py`, `tests/ui26/scoring_host/**`, necessary existing
`deploy/mimi_cli/ui26_host.py` factory only; lab `contracts/common/i0-attempt16*`
and `tests/integration/ui26/scoring*/**`. U08 files/private reference read only.
No Git mutation, STATE, schema, credentials, provider, SSH, production or real
outbound. Local ports only. No owner source integration without C0 manifest.

Rollback: remove the opt-in factory setup; restore the isolated round from C0's
original copy, or scoped revert the shared leaf after normal integration.
Keep captures, Core uncertain effects, prior evidence and counters. Disabling
the env alone restores original producer behavior; never erase/rekey effects.

## Owner integration observation (not an I0 source change)

Current actual U07 `ConnectionService.read_binding` throws its typed 403
`source_permission_denied` when the scope has only read permission and the
requested operation is collect/follow. Current U08 `U07BiliGrant.__call__`
propagates this, and `BiliPreferencesConsumer.rated` checks the grant before
unconfigured thresholds. Thus native scoring can complete/persist, then the
read-only action check can raise before the final job report. U08/C0 must decide
the exact denied-action receipt handling at their owned port before final job
acceptance. I0 does not catch it as success, grant an operation or edit U08.
Bounded reproduction is the `--case u07` check in the I0 suite, using actual
current Core/U07/U08-grant code with authored protocol nav, no actual action.
