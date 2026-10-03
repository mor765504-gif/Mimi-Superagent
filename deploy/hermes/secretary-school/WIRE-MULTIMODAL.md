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
  no workspace header). Models exactly `["qwen3-vl-flash","qwen3-asr-flash"]`:
  the two IDs in the existing synthetic canary. OCR uses VL; no unverified OCR,
  Omni or filetrans ID is enabled. Never fallback to another model/provider.
- `data_policy=["image","video","audio"]`: existing adapter categories for
  D018's screenshots/images, course videos and recordings/meeting audio. Native
  course PDF/text parsing is local; the registry supplies each material's category.
- `budget_ref=school:bailian:free-only:200-requests:10800-audio-seconds:v1`;
  `credential_ref=school:bailian:cn-beijing:default`.
- Budget calendar: Asia/Shanghai (Bailian cn-beijing). 200 submissions/month;
  `3 * 3600 = 10800` seconds/month, stored as 10800000 ms. Measured host audio
  durations round upward to ms; missing/nonfinite duration is denied. Requests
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

1. **Free-only billing:** repository has no proof of a provider-side no-paid-
   spillover facility. A local request cap is not a money/free-quota guarantee.
   Factory defaults `free_quota_only_confirmed=false`, returning
   `free_quota_guard_unverified` / `needs_authorization` before credentials or
   reservations. C0 must verify a real no-paid-spillover account/provider policy
   before explicitly attesting true in the root-managed host file. If no such
   policy exists, leave outbound disabled. Do not treat the canary's free usage
   or its fake `reserve=1` as such a guarantee. Quota/Arrearage errors latch
   `budget_exhausted`; clearing that latch requires a separate reviewed action.
2. **Native tool visibility:** run session → core → multimodal → school-mcp
   (see WIRE-MG). School-mcp installs school_ingress and reconciles only the
   optional multimodal toolset with an existing enabled multimodal entry; it does
   not pre-stage a dormant toolset or enable/create that entry. It accepts the
   production RESEARCH_TOOLSETS, optionally plus `mcp-multimodal`. Any obsolete
   `moodle-core` entry is removed, never launched; unsupported toolsets fail closed.
   School cannot reach `/run/assisthub-core/core.sock` and is not in the Core group.
   Its only Core route is `/run/assisthub-school-broker/school-broker.sock`; future
   Moodle access needs a separate broker-forwarding ticket. Main secretary already
   gets all five Moodle tools through its Core MCP according to C0 readback.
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

Short WAV ASR is implemented with stdlib. Compressed audio/video extraction uses
already installed `/usr/bin/ffprobe` and `/usr/bin/ffmpeg`, local file/pipe protocols,
bounded output/time and private derived artifacts. No binary/dependency installer
is provided; host availability and real decoding are unverified. Audio >60 s or
>1 MiB uses the existing filetrans branch, which is explicitly not allowlisted:
no automatic hosting, upload, chunking or paid fallback. Long lecture ASR needs
C0's filetrans canary and an authorized single-object hosting port. Native PDF
needs already installed pypdf 5/6; scanned PDF rasterization is not implemented.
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
