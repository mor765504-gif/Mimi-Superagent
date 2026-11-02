> **SUPERSEDED (2026-10-15): school multimodal is permanently retired and the
> default (mimi) profile owns Bailian multimodal.** The model allowlist, budget
> semantics and OCR/ASR limits documented below still apply; the ownership,
> isolation and ingress sections no longer describe production. See
> [`../MULTIMODAL-OWNERSHIP.md`](../MULTIMODAL-OWNERSHIP.md).

# WIRE-MM implementation handoff (2026-10-04)

WIRE-I0 update: school optional allowlist/toolsets, authenticated prefix gate and
host attachment registration are implemented and locally fake-tested. Deployment
uses the corrected isolated school target below; see WIRE-MG.md WIRE-I0
deployment order. The former package-level Core blocker was resolved in WIRE-I0b. Canonical Core usage linkage is a gap.

Repository implementation only. No deployment, network, provider calls, commit,
merge or push was performed. Worker test baseline: `a41cc18618b240a782301c71469e1e23a9cf9db7`
plus this scoped working diff. Locally observed `origin/main` was `64a937a2` at
review; it has no changes relative to this baseline in the ticket's component,
shared capability contracts or configuration entry. No remote fetch was allowed.

## Production choices

- C0 readback correction (2026-10-04): isolated unit `assisthub-school.service`,
  user/group `assisthub-school` (uid 992), `HERMES_HOME=/var/lib/assisthub-school/.hermes/profiles/school`;
  config is `assisthub-school:assisthub-school 0600`. Both scripts resolve User
  and HERMES_HOME from `systemctl show assisthub-school.service -p User -p Environment`
  and abort before writes on missing/ambiguous values. Interpreter:
  `/opt/assisthub-school/venv/bin/python`. This worker has not re-observed production.
- Factory: `adapters.multimodal.production:load_host_context`.
- Root-installed identity/policy projection:
  `/etc/assisthub-providers/multimodal-host.json`, root:assisthub-school 0640. It contains
  only `owner`, `chat`, `blob_root`, `free_quota_only_confirmed`; identity comes
  from the same `/etc/assisthub-school/runtime.json` used by Core. The school user receives
  no new access to that private runtime file or to Core's keys/database.
- Blob/state root: `/var/lib/assisthub-school/multimodal-blobs`, assisthub-school:assisthub-school 0700.
  Host config stays outside this writable root, protecting the free-only guard.
- No fixed task placeholder: each authenticated profile MCP invocation gets a
  host-generated `school-media:<uuid>` task and `school-attempt:<uuid>` attempt.
  These are local invocation references, **not canonical Core task IDs**.
- Bailian region `cn-beijing`; default workspace (no workspace field appended and
  no workspace header). Deployed baseline models are `["qwen3-vl-flash","qwen3-asr-flash"]`.
  ASR-LONG below adds `qwen3-asr-flash-filetrans` in repository code and a C0-only
  upgrade script; this worker has not enabled it on the host. OCR uses VL; Omni
  remains disabled. Never fallback to another model/provider.
- `data_policy=["image","video","audio"]`: existing adapter categories for
  D018's screenshots/images, course videos and recordings/meeting audio. Native
  course PDF/text parsing is local; the registry supplies each material's category.
- `budget_ref=school:bailian:free-only:200-requests:10800-audio-seconds:v1`;
  `credential_ref=school:bailian:cn-beijing:default`.
- Budget calendar: Asia/Shanghai (Bailian cn-beijing). 200 submissions/month;
  `3 * 3600 = 10800` seconds/month, stored as 10800000 ms. Measured sync audio
  durations round upward to ms; ASR-LONG filetrans rounds upward to whole seconds; missing/nonfinite duration is denied. Requests
  reserve before credential access, including failed/ambiguous submissions.
  Flock serializes writers; temp-file/fsync/replace commits state atomically.
  Persistent months survive process/restart/month rollover; no automatic reset
  on quota errors. Repeated dispatch of a reserved attempt is forbidden.

## Deployment and rollback

C0 runs `deploy/gha/mimi-wire-multimodal.sh` as root with reviewed `SRC_REV` and
`SRC_TGZ`. The archive includes `adapters/` and `core/` as public school-process
source under `/opt/assisthub-school/releases/<rev>-wire-mm`; it does not switch or
restart Core. Reuse of that revision is idempotent. `WIRE_MM_*` overrides are retained only for synthetic tests; production must
use the resolved service target. Run multimodal before school-mcp.

Before unpack/mutation: check one nonempty key assignment by length and regular
school-owned config. The env and host projection use root:assisthub-school
0640 in a root:assisthub-school 0750 directory; blob/state is owned by the school
user/group with mode 0700 (the service must write it). Then verify service-user imports, take private backups and
baseline school preflight. Only missing nonsecret env fields are appended;
conflicting/duplicate bindings abort. The key assignment is never printed,
sourced or rewritten by the append operation. Config patch preserves all other
field values, owner/mode and copyable ACL/xattrs, and uses atomic replacement.
Where the production platform_toolsets exist, the same patch adds the matching
`mcp-multimodal` toolset on feishu/cli so the real allowlist gate passes before
school-mcp runs; unexpected toolsets abort.
An intervening rewrite detected since backup aborts the patch.

The regression gate rejects new failures/disappearing results. As the resolved
school user, check MCP tools/list and host/client/binding construction before and
after restarting only `assisthub-school.service`. Verify that the school user can
read bailian.env and that `hermes` cannot read it; inability to execute the access
check fails verification. Neither MCP/host check reads the key, reserves budget
or calls Bailian. Main secretary service/config is untouched. Estimated outage: 5–30 seconds, unmeasured. Failures
restore config/env/host projection and original env/directory ownership/modes;
restart only the school unit again if restart was attempted. Blob/job/usage state remains.

## Required I0/C0 wiring (production usability is not yet accepted)

1. **Free-only billing (corrected C0 facts, 2026-10-04):** the deployed host
   projection has `free_quota_only_confirmed=true`; outbound is enabled under the
   user's accepted worst case of about ¥3/month, with the local 200-request /
   10800-second monthly cap. This worker did not re-observe or change that flag.
   Unattested hosts still fail closed. Provider quota/Arrearage errors latch
   `budget_exhausted`; no automatic latch clearing, refunds or paid retries.
   The local ledger does not independently prove provider billing. Temporary
   upload billing remains unknown and needs C0 readback/canary.
2. **Native tool visibility:** run session → core → multimodal → school-mcp
   (see WIRE-MG). School-mcp installs school_ingress and reconciles only the
   optional multimodal toolset with an existing enabled multimodal entry; it does
   not pre-stage a dormant toolset or enable/create that entry. It accepts the
   production RESEARCH_TOOLSETS, optionally plus `mcp-multimodal`. Any obsolete
   `moodle-core` entry is removed, never launched; unsupported toolsets fail closed.
   School cannot reach `/run/assisthub-core/core.sock` and is not in the Core group.
   Its only Core route is `/run/assisthub-school-broker/school-broker.sock`; future
   Moodle access needs a separate broker-forwarding ticket. Main secretary already
   sees all 40 Core tools, including six Moodle tools, according to corrected C0 readback.
3. **Ingress (I0 source/fake verified, not live):** school_ingress admits exactly
   the added `mcp__multimodal__` and `mcp__moodle-core__` prefixes after current
   authenticated-event binding. The native hook registers image/audio/video bytes
   from this event's downloaded files and removes native media paths before model
   handling. pre_llm_call supplies only capability/v1 MaterialRef values; the
   nonsecret projection loader verifies owner/chat without reading provider env.
   Real Hermes/Lark hook ordering and client handling still need C0 acceptance.
   Moodle-original → multimodal registry transfer is not wired by this ticket.
4. **Canonical usage/task linkage:** the counter, jobs and usage are durable local
   host state, not a Core ledger. Optional I0 Core UsageSink/task linkage was not
   implemented and remains a gap; future integration can replay/export
   `record_once` records through existing Core UsageSink ports.
   No new shared contract type/change is requested.

## Limits and offline evidence

Short WAV ASR is implemented with stdlib. Compressed audio/video extraction requires runtime-detected `ffprobe` and `ffmpeg`,
local file/pipe protocols, bounded output/time and private derived artifacts.
Corrected C0 facts say the production host has no ffmpeg yet; C0 installs it
from the official Ubuntu 24.04 repository in a separate ops step. No binary/dependency installer
is provided; host availability and real decoding are unverified. The former audio >60 s / >1 MiB rejection is addressed in the ASR-LONG
repository implementation below; production activation and the real long-file
provider path remain C0 gates. Native PDF uses pypdf 5/6 when available, with pypdfium2 as the production
text-layer fallback. R4 below adds bounded scanned-page rasterization and OCR.
There is no dedicated OCR MCP tool; existing inspect_visual can read screenshot
fields using VL, and the internal ocr_image adapter is configured for that ID.

Offline TDD receipts (no skipped tests):

```text
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest adapters.multimodal.tests.test_production -v
RED: Ran 10 tests in 0.006s; FAILED (failures=6, errors=8)
# Subsequent negative/recovery additions were separately run RED before repairs:
RecoveryTests: Ran 4 tests; FAILED (failures=2, errors=1)
IntegrationTests: Ran 2 tests; FAILED (failures=1)
CounterSafetyTests: Ran 2 tests; FAILED (failures=1)
QuotaTests (AllocationQuota regression): Ran 2 tests; FAILED (failures=1)

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/multimodal/tests -t . -v
GREEN: Ran 177 tests in 0.626s; OK

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/gha/tests -p test_mimi_wire_multimodal.py -v
RED: Ran 5 tests in 0.037s; FAILED (failures=2, errors=1)
GREEN: Ran 10 tests in 16.000s; OK
```

Deployment tests run the actual checkout's shell/helper/import/MCP/host checks
with fake systemctl/runuser/install/chown and synthetic temporary files. They
prove append idempotence, other-field preservation, private backups, missing/empty/
duplicate-key abort, no key in stdout/stderr, conflicting bindings, regression
rejection and verify-failure rollback. Linux ownership/ACL/systemd, archive staging,
Hermes real ingress/consumer, paid guard availability, provider quality and
production downtime remain unverified. These are not live acceptance receipts.

## Implemented host interface signatures

```python
load_host_context() -> dict
MonthlyBudget.reserve(*, task_ref, attempt_id, budget_ref, model_id, audio_seconds=0) -> str
MonthlyBudget.reserve_audio(**kwargs) -> str
MonthlyBudget.claim_dispatch(attempt_id) -> None
MonthlyBudget.block_quota() -> None
MonthlyBudget.record_once(attempt_id, record) -> str
MaterialRegistry.register(ref: MaterialRef, content: bytes, *, category: str) -> MaterialRef
MaterialRegistry.resolve(ref: MaterialRef) -> Path
JobStore.create(job: ProviderJob, metadata: dict) -> bool
JobStore.load(attempt_id) -> tuple[ProviderJob, dict] | None
JobStore.save(job: ProviderJob, metadata: dict) -> None
MediaTools.probe(ref: MaterialRef) -> dict
MediaTools.extract_audio(ref: MaterialRef, track_id) -> MaterialRef
MediaTools.extract_frames(ref: MaterialRef, timestamps_s) -> list
MediaTools.read_subtitles(ref: MaterialRef, track_id) -> list
quota_exhausted(value) -> bool
```

All material/job/business results consume existing capability/v1 contracts. The
five MCP names/schemas remain unchanged. OCR's internal adapter remains internal.


I0 receipts and deploy order are consolidated in
[WIRE-MG](../../../adapters/moodle_gateway/WIRE-MG.md#wire-i0-offline-tdd-receipts).
Ingress: RED Ran 3 (failures=1, errors=1); replay RED Ran 6 (failures=1);
GREEN Ran 6 / OK. Production adapter regression Ran 177 / OK; unchanged
capability plugin Ran 24 / OK. School deployment shell/helper Ran 13 / OK,
with fake uid/systemctl and synthetic files, including actual xattr readback
and YAML/JSON patching; this is not Linux ACL or live Hermes acceptance.


## ASR-LONG repository handoff (2026-10-04)

Baseline `27288a5c304d8e255b8e993351d7de7efab783df` equals the locally observed
`origin/main`; no fetch, network, provider call, deployment, commit, merge, push
or child agent. Receipt applies to that baseline plus this worktree's scoped diff.

Implemented flow: host-measured >60 s OR >1 MiB selects filetrans. The durable
attempt is created before external I/O. `MonthlyBudget` reserves one request and
`ceil(duration_s)` seconds before policy retrieval/upload/submission; upload,
polls and download consume no additional local requests. Existing sync ms buckets
remain valid in the same ledger. A file larger than remaining monthly seconds is
refused before credential access. Failed/ambiguous operations retain reservations.
Provider quota in policy, OSS upload, submission or poll latches the durable
`budget_exhausted` flag; provider task failure/timeout has structured capability/v1
status/gaps. Upload billing is explicitly recorded as `unknown`, not free/zero.

Production `MaterialRegistry.audio_upload` supplies one hash-checked authorized
original in its compressed form (or original WAV), without third-party hosting.
The candidate official DashScope flow uses:

- `GET https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy&model=qwen3-asr-flash-filetrans`,
  same region/key/workspace as submission; response `data` fields `upload_host`,
  `upload_dir`, `policy`, `signature`, `oss_access_key_id`, `x_oss_object_acl`,
  `x_oss_forbid_overwrite`.
- Multipart POST to that private Beijing OSS upload host: `OSSAccessKeyId`,
  `Signature`, `policy`, `key`, `x-oss-object-acl=private`,
  `x-oss-forbid-overwrite=true`, `success_action_status=200`, `file`. No Bailian
  bearer key is sent to OSS. The resulting `oss://<key>` is held in memory only.
- `POST /api/v1/services/audio/asr/transcription`, model
  `qwen3-asr-flash-filetrans`, `input.file_url` (singular), parameters
  `enable_itn=false` and optional `language`; headers `X-DashScope-Async=enable`
  and `X-DashScope-OssResourceResolve=enable`.
- `GET /api/v1/tasks/<task_id>`; direct `output.transcription_url` or the existing
  one-file `output.results` manifest; bounded JSON fetch without provider headers.
  Full text and returned sentence/word times become existing `EvidenceItem`s;
  no invented times. Temporary URLs/policy/signatures are not stored in JobStore.

**C0 live canary (2026-10-04, C0-reported):** synthetic Chinese TTS audio, 218 s,
cn-beijing, against this worktree's pre-ASR-LONG2 code, passed getPolicy upload →
`oss://` → filetrans submit → PENDING → poll SUCCEEDED, with `usage.seconds=218`.
Poll output keys were `end_time, result, scheduled_time, submit_time, task_id,
task_status`; the signed URL was at `output.result.transcription_url`. Result
fetch failed with `unsafe_result_target` because its scheme was HTTP. C0 verified
that changing only the scheme to HTTPS returned 200 and JSON containing
`transcripts[0].text` and `sentences`. No signed query is included in this record.

ASR-LONG2 consumes the nested result object and permits HTTP → HTTPS only for
the exact host regex `dashscope-result-bj\.oss-cn-beijing\.aliyuncs\.com`, with a
cn-beijing binding and no explicit port. All other HTTP targets remain rejected;
HTTPS URLs retain their existing validation. No redirect following or provider
credentials are used for fetching. The synthetic fixture mirrors the observed
poll/result shape and checks raw/clean text, sentence times, usage and archiving.
This repair has offline verification only; C0 must rerun the repaired live
fetch/archive path before treating it as a successful end-to-end canary.

**Remaining C0 gates:** this checkout still has no official upload documentation
snapshot. The old Paraformer-style `file_urls` / `language_hints` shape was
corrected to the Qwen-specific singular `file_url` / `language` shape. Check current official
[Qwen ASR API reference](https://www.alibabacloud.com/help/en/model-studio/qwen-asr-api-reference)
and its temporary upload guide. Independently confirm policy fields, OSS
resource-resolve header, automatic expiry/retention, upload quota/billing and timestamps.
No exact expiry duration or zero-cost upload claim is made. Official OSS hosts
must match `<bucket>.oss-cn-beijing.aliyuncs.com`; redirects, unrelated domains,
userinfo/alternate ports and bearer headers to OSS are denied. Live DNS/connected-
IP behavior is not independently verified by the offline HTTP fixture.

After restart, the caller repeats the same MaterialRef and original options with
`options.job_ref=<returned job_ref>` through existing `transcribe_audio`. This
loads only the old attempt, verifies material/options/category/provider binding,
polls the same task_id and returns timestamped evidence. It works even when the
original blob is missing after acceptance. MCP's current registry owner/category
check remains in front of recovery. No autonomous polling daemon was added. R4 below adds a bounded foreground
wait on the initial async call; I0/consumer retains job_ref only for timeout,
interruption or failed result retrieval and can invoke existing recovery. A crash without
a saved provider task_id stays `unknown`, including during upload/submission;
that attempt never uploads/submits again. No automatic retry or new paid attempt.

C0 upgrade script: `deploy/gha/mimi-wire-multimodal-filetrans.sh`, root with reviewed
SRC_REV/SRC_TGZ. Resolve only `assisthub-school.service` User/HERMES_HOME; take opaque
private backup first; stage public source without switching Core; import as school
user; preflight allowlist; splice only allowed_model_ids JSON value in bailian.env;
keep root:assisthub-school 0640. No key value is materialized, printed, sourced or
rewritten: metadata scanning finds delimiters/names via mmap and skips key values;
splice/rollback writes start AFTER the key byte range and retain the original inode.
If key assignment occurs below the allowlist, abort without mutation. Copying the
private backup is an opaque filesystem operation. The script changes only the
isolated multimodal MCP source path/interpreter in config, preserving toolsets and
other entry fields; detects config drift since backup. Candidate/final service-user
checks verify tools/list, metadata/identity, audio upload port and existing state
without constructing a secret reader, reserving budget or calling the provider.
Restart only school. Failure restores the original env suffix/config and restarts
school again only if restart was attempted. Main secretary, broker, Core group
membership/socket/keys, runtime config and all ledgers remain untouched.
Synthetic WIRE_FT_* overrides are only for the test harness. Existing production
revision directory is refused rather than silently overwritten. Root/systemd/ACL
and archive staging are not proven by macOS fake-host tests; C0 must verify these.

Interfaces (no capability/v1 changes/new third-party dependency):

```python
transcribe_audio(material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult
resume_transcription(attempt_id: str, material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult
BailianClient.upload_temporary(source: dict, binding: BailianBinding) -> str
BailianClient.submit(task: dict, binding: BailianBinding) -> dict
MaterialRegistry.audio_upload(ref: MaterialRef, track_id: int) -> dict
MonthlyBudget.reserve(*, task_ref, attempt_id, budget_ref, model_id, audio_seconds=0) -> str
JobRunner.resume(attempt_id: str) -> CapabilityResult
filetrans_wire.patch_allowlist(path) -> None
filetrans_wire.restore_allowlist(path, backup) -> None
filetrans_wire.verify(config, envfile, source, python) -> None
```

I0 wiring: keep returned job_ref plus original MaterialRef/options for recovery;
canonical Core task/usage linkage remains the prior package's gap. No contract
change requested. Limits: current bounded intake/upload is 100 MiB (a 120-minute
uncompressed WAV may exceed it); compressed audio profiling needs installed
ffprobe; no new codec installer. Production uploads one registered audio stream;
multitrack compressed sources need a separately bounded extraction port and are
refused here. That ASR-LONG baseline used the prior ≤60 s video audio port; R4 below
extends extraction to bounded long tracks. Filetrans terms are refused rather than ignored.
No Lark/Hermes real consumer, 30–120 minute recording, billing or deployment claim.

ASR-LONG TDD commands and actual output tails (0 skip throughout):

```text
# Prefix for every command, run at repository root:
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python

-m unittest adapters.multimodal.tests.test_filetrans deploy.gha.tests.test_mimi_wire_multimodal_filetrans -v
Initial RED: Ran 16 tests in 0.058s; FAILED (failures=17, errors=4)

-m unittest adapters.multimodal.tests.test_filetrans -v
Recovery/usage RED: Ran 14 tests in 0.076s; FAILED (failures=3, errors=1)

-m unittest adapters.multimodal.tests.test_filetrans deploy.gha.tests.test_mimi_wire_multimodal_filetrans -v
Quota RED: Ran 23 tests in 7.850s; FAILED (failures=2)

-m unittest deploy.gha.tests.test_mimi_wire_multimodal_filetrans.FiletransWireTests.test_concurrent_config_rewrite_is_preserved -v
Config-drift RED: Ran 1 test in 0.083s; FAILED (errors=1)
Config-drift GREEN: Ran 1 test in 0.077s; OK
```

```text
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest adapters.multimodal.tests.test_filetrans deploy.gha.tests.test_mimi_wire_multimodal_filetrans -v
Ran 25 tests in 7.357s
OK
PASS tools_list host_binding filetrans (no provider call or key read)

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/multimodal/tests -t . -v
Ran 194 tests in 0.827s
OK

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/gha/tests -p 'test_mimi_wire_multimodal*.py' -v
Ran 23 tests in 27.464s
OK
PASS tools_list host_binding filetrans (no provider call or key read)

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/capability_contracts/tests -t . -v
Ran 16 tests in 0.012s
OK
```

`bash -n deploy/gha/mimi-wire-multimodal-filetrans.sh` and `git diff --check`
also passed. Actual MCP call_tool → upload/submit fake → new host invocation →
old job poll/download → capability/v1 timestamped evidence passed without another
reservation. Test logs were summarized here and removed; no fixture/session data
is included in the deliverable. No required offline check was skipped.

## R4-MM handoff (2026-10-04, repository + synthetic verification only)

Baseline: `aefb3ca40a7bf2528bb225ea6f5c4ff880630799`, equal to the local
`origin/main` readback. No fetch/network/provider call/deployment/commit/push or
child agent. This receipt describes that baseline plus the scoped worktree diff.

Behavior:

- Production `parse_document` uses the native text layer first (pypdf when
  available, pypdfium2 fallback). Pages with fewer than **40 non-whitespace
  characters** use OCR; native pages never enter the provider payload, including
  mixed documents. Full original intake/hash verification precedes outbound I/O.
  Raster limits: **150 DPI**, **2,000,000 pixels/page**, **1 MiB PNG/page**.
  Oversized PNGs fail with a page gap instead of silent downsampling/retry.
  OCR uses only `qwen3-vl-flash`, **3 pages per request** (last batch may be
  smaller), **30 total pages per call**. Excess is `pdf_page_cap:31-<total>`.
  Every request goes through one existing Bailian budget reservation/dispatch
  claim, including failed or ambiguous sends; no refund/retry/new queue.
  Page text carries the original PDF MaterialRef and `{kind: page, page: N}`;
  native kind is `derived`, OCR kind is `ocr`. Missing/duplicate/empty/malformed
  page output and raster errors produce `ocr_page_failed:N`; truncation produces
  `ocr_page_truncated:N`. Usage records remain known/unknown, never guessed zero.
- Initial async ASR waits inside the tool, polling every **5 s**, default
  **N=600 s**, maximum configurable **3600 s**. Trusted host settings are
  `asr_wait_seconds`, `asr_poll_interval_s`; production reads
  `ASSISTHUB_MM_WAIT_SECONDS`. None are model options. Sleep and poll/download
  time count against the deadline; transport phase timeouts shrink with remaining
  time and streaming checks use that same deadline. The dedicated main-thread
  MCP additionally installs/restores a scoped POSIX deadline timer, interrupting
  a blocked poll/download without leaving a background provider thread. An
  embedding worker thread or pre-existing host timer falls back to job_ref with
  `asr_wait_deadline_unavailable`, without stealing a timer. Success returns full raw/clean
  text and timestamped evidence immediately. Timeout returns the old job_ref
  with `asr_wait_timeout`; existing resume is still one bound recovery operation.
  Unknown submissions never poll/resubmit without an accepted provider task ID.
- `transcribe_audio` admits m4a (M4A/M4B or MP4 audio MIME), AAC ADTS and
  MP4/WebM audio extraction. Runtime detection of missing ffmpeg returns
  `ffmpeg_unavailable`; missing ffprobe is separately `ffprobe_unavailable`.
  Multiple tracks require explicit integer `options.track_id`.
  Tracks ≤60 s become **16 kHz mono WAV**; longer tracks become **16 kHz mono
  MP3, 32 kbit/s** before the existing sync/filetrans selection. No installer.
  Conversion accepts at most **7200 s**, **100 MiB** output and **120 s**
  subprocess wall time; out-of-bounds tracks are refused rather than silently
  truncated. Only local file/pipe protocols, no remote demuxing. WAV scratch uses
  a private auto-closed temporary file in the owner's 0700 registry; long MP3
  output uses a bounded pipe. Registered derivatives are 0600 and retained for
  recovery. Original/options → derivative binding is saved **before upload**;
  resume with original MaterialRef/options/job_ref works without original bytes.

C0 script: `deploy/gha/mimi-wire-multimodal-r4.sh`, root with reviewed
`SRC_REV`/`SRC_TGZ`. Resolve User/HERMES_HOME exclusively from
`assisthub-school.service`, take private backups, publish public school-side
`adapters/` + `core/` source into a unique revision release (no Core switch),
preflight as school user, atomically change only multimodal source command,
PYTHONPATH and **timeout=N+60 (default 660)**. Preserve all other configuration
values, uid/gid/mode and copyable xattrs/ACLs. Reuse existing filetrans allowlist
splice to add the already-authorized third model from C0's two-model baseline:
key line/inode unchanged, never sourced/printed/read by a secret reader; suffix
rollback only. Unexpected binding or key-after-allowlist layout aborts.
Candidate and post-restart checks run tools/list and host self-check without
provider I/O or budget reservation. Restart **only school**. Failure restores
allowlist/config and re-restarts school only if restart was attempted. Config
rewrites since backup abort patching; rewrites after patch block destructive
rollback and report incomplete recovery. Blobs/jobs/usage remain untouched.
Main secretary, broker/Core socket/group membership/runtime and isolation do not
change. `WIRE_R4_*` overrides are synthetic-harness inputs, not production target
selection. Nondefault N must already be configured in the multimodal MCP env
(or inherited service environment), and match `WIRE_R4_WAIT_SECONDS`; the patch
refuses mismatch and does not inject another config field.

Scoped files (all allowed):

```text
adapters/multimodal/asr.py
adapters/multimodal/documents.py
adapters/multimodal/intake.py
adapters/multimodal/jobs.py
adapters/multimodal/mcp_server.py
adapters/multimodal/media.py
adapters/multimodal/pdf_ocr.py
adapters/multimodal/production.py
adapters/multimodal/providers/bailian.py
adapters/multimodal/r4_wire.py
adapters/multimodal/tests/bailian_fakes.py
adapters/multimodal/tests/video_fakes.py
adapters/multimodal/tests/test_r4.py
adapters/multimodal/tests/test_r4_wire.py
deploy/gha/mimi-wire-multimodal-r4.sh
deploy/hermes/secretary-school/WIRE-MULTIMODAL.md
```

Implemented signatures (shared capability/v1 unchanged):

```python
parse_document(material_ref: MaterialRef, options, *, host_ctx) -> CapabilityResult
native_pages(raw, reader, *, max_pages=30) -> list[str]
rasterize_page(raw, page_number, *, dpi=150, max_pixels=2000000) -> bytes
extract_pdf(raw, options, ctx) -> tuple
transcribe_audio(material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult
resume_transcription(attempt_id: str, material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult
JobRunner.resume(attempt_id: str, *, deadline=None, clock=time.monotonic) -> CapabilityResult
BailianClient.poll(provider_job_id, binding, *, deadline=None, clock=time.monotonic) -> dict
BailianClient.fetch_result(result_url, binding, *, max_bytes=8388608, expected_mime='application/json', deadline=None, clock=time.monotonic) -> bytes
MediaTools(registry, *, runner=bounded_run, max_duration_s=7200, max_audio_bytes=104857600)
MediaTools.extract_audio(ref: MaterialRef, track_id: int) -> MaterialRef
patch_timeout(config, *, wait_seconds=600, backup=None, source=None, python=None) -> None
r4_wire.verify(config, envfile, source, python, wait_seconds) -> None
```

TDD receipts, repository root, zero skips:

```text
# Prefix P for every Python command below:
P = PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python

P -m unittest adapters.multimodal.tests.test_r4 -v
Initial RED:
Ran 10 tests in 0.020s
FAILED (failures=6, errors=4)

P -m unittest adapters.multimodal.tests.test_r4_wire -v
Deployment RED:
Ran 5 tests in 0.141s
FAILED (failures=1, errors=4)

P -m unittest adapters.multimodal.tests.test_r4.CodecTests.test_transcoded_video_job_is_bound_before_submit_and_resumes_original -v
Binding-before-send RED:
Ran 1 test in 0.025s
FAILED (failures=1)

P -m unittest adapters.multimodal.tests.test_r4.CodecTests.test_long_audio_extracts_mp3_at_16k_mono_with_bounded_size -v
Long-codec RED:
Ran 1 test in 0.003s
FAILED (errors=1)

P -m unittest adapters.multimodal.tests.test_r4_wire.WireTests.test_happy_timeout_only_and_key_bytes_inode_untouched -v
Corrected-two-model-baseline RED:
Ran 1 test in 1.030s
FAILED (failures=1)

P -m unittest adapters.multimodal.tests.test_r4.WaitTests.test_hard_deadline_interrupts_a_blocking_poll -v
Hard-deadline RED:
Ran 1 test in 0.220s
FAILED (failures=1)
# Actual blocking-poll elapsed was 0.214783209 s with N=0.04 s.

P -m unittest adapters.multimodal.tests.test_r4.PDFTests.test_missing_host_attempt_never_fabricates_an_attempt -v
Trusted-attempt RED:
Ran 1 test in 0.007s
FAILED (failures=1)

P -m unittest adapters.multimodal.tests.test_r4 adapters.multimodal.tests.test_r4_wire -v
GREEN:
Ran 28 tests in 5.588s
OK
PASS tools_list host_binding filetrans (no provider call or key read)
PASS R4 host_self_check pdfium/PIL; ffmpeg=unavailable

P -m unittest discover -s adapters/multimodal/tests -t . -v
Ran 227 tests in 5.748s
OK

P -m unittest discover -s deploy/gha/tests -p 'test_mimi_wire_multimodal*.py' -v
Ran 23 tests in 28.186s
OK

P -m unittest discover -s adapters/capability_contracts/tests -t . -v
Ran 16 tests in 0.012s
OK
```

`bash -n deploy/gha/mimi-wire-multimodal-r4.sh` and `git diff --check` pass.
Tests use fake provider/codec/PDFium ports and synthetic data. Actual MCP
call_tool → scanned PDF → batch request → page evidence, and initial
call_tool → submit/poll/fetch → full transcript are exercised locally. Existing
recovery fixture hosts explicitly set wait=0 to retain their one-poll assertions;
new wait tests separately exercise success, deadline and poll-I/O accounting,
hard interruption of a blocked transport, existing-timer preservation and
non-main-thread fallback. Legacy deployment regression (23) and shared contract
regression (16) are reused after the final ASR deadline/PDF authority repair: those
checks have unchanged interfaces/behavior, while the final 227-test module suite
includes actual R4 shell/helper/import/MCP checks against the repaired code.

**Uncovered / C0 gates:** the specified local interpreter lacks `pypdfium2`:
actual `P -c 'import pypdfium2, PIL'` exits 1 with
`ModuleNotFoundError: No module named 'pypdfium2'`. No dependency was installed,
no required check was skipped or reported as real rendering success. The PDFium
port test verifies dimensions before allocation/closing bitmaps using a synthetic
port; host-check imports in the shell-helper test use synthetic modules. Real
PDFium/PIL rendering, ffmpeg decoding (including libmp3lame availability), Linux
uid/group/ACL/systemd/archive staging, quality/billing, real 30–120 minute provider
results and Hermes/Lark consumer behavior remain unverified. C0 must install
ffmpeg separately and run the real self-check/render/codec/provider canaries.
The N bound covers post-submit foreground waiting; upload/submission/conversion
precede it and disk/scheduler/transport timing can add overhead. In particular,
existing temporary upload has a 300 s write timeout: the N+60 MCP margin is not a
proof that every worst-case upload plus wait fits. Large/dense scanned pages,
short meaningful text pages below threshold, OCR truncation and codec timeouts
remain explicit limits, not full-document quality guarantees.

**I0 wiring:** keep authenticated PDF/audio/video registration and original
MaterialRef/options/job_ref through interruption; Moodle-original registration
and canonical Core usage/task linkage remain the earlier package's gaps. C0
owns deployment/ops/live acceptance; coordinator owns commit/push. No contract
change/new dependency requested. Rollback restores the previous school source
and timeout plus original allowlist suffix via private backup, then restarts only
school; retain all material/job/usage state.
