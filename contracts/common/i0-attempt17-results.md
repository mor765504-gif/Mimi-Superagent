# I0 attempt17 — original author-evidence failure repaired locally

The shared reader now supplies actual OTHER captured works from the same
validated batch and authenticated MID to one deterministic event per author.
Every video retains its own content input. Six direct checks PASS, exit **0**.
This is implementation/fixture evidence, **not RC acceptance**.

[Minimum delta and raw capture contract](i0-attempt17-contract.md).
[Exact commands, working hashes and boundaries](i0-attempt17-verification.json).
Private C0 output: `.local/i0-attempt17/result.json` (same verification bytes).

## Behavior and changed paths

Backend paths are relative to `.local/backend/`:

* `deploy/mimi_cli/ui26_bili_scoring_host.py`: after all existing capture,
  owner/profile/read-permission and native-ID checks, reject duplicate native
  aids and group resolved records by MID. The smallest BVID event receives the
  other works, sorted by BVID, as full `{ref,text}` author evidence. No additional
  metadata read is added. All original scope checks remain, including between
  yields. The product delta is 16 added lines and one replaced declaration.
* `tests/ui26/scoring_host/{check,fake_mcp,fake_watch}.py`: extend the existing
  authored fixture to two canonical videos with MID 83 and one with MID 94;
  the canonical event is deliberately last in capture order. Add the bounded
  author-batch selection and assert delivery through the shared factory.
* `tests/ui26/scoring_host/README.md`: document the exact batch-only input,
  separate ref namespaces, retry conflict boundary and remaining native gate.
* Lab: only `contracts/common/i0-attempt17-{contract,results}.md` and
  `contracts/common/i0-attempt17-verification.json`.

Example authored batch: `BV1xx411c7mD` and `BV1yy411c7mD` resolve to the same
verified MID; `BV1zz411c7mD` resolves to an unrelated MID. Only the first BVID
receives the second video's full captured text. Its author ref is
`<second-video-source-event-id>:author-work:transcript`, pointing to the second
record in the same artifact and its unchanged watch/text hashes and byte-length
provenance. Each video's content ref remains `<own-source-event-id>:transcript`.
The author evidence array contains no profile/display-name/history metrics.

Noncanonical events and single-video authors receive `[]`. U08's strict
contract then requires unknown author/no-follow; available other-work text
permits analysis but does not force any score. Only one event per MID has an
author-analysis/follow-intent-capable input in this batch. Actual native scoring
and duplicate-effect suppression were not executed here.

Raw `capture-v1.json`, hook, publisher, patcher, SourceRating/event/content IDs,
Core schema/registration and U08 thresholds/effect ownership remain unchanged.
Existing source/capture IDs and new-reader immutable retry payloads are stable.
For events ALREADY reserved under the old empty-author payload, the repaired
payload may conflict with the existing content hash. Preserve that conflict,
completed/unknown cache and all evidence; no rekey, clearing or forced analysis.

## Actual commands and observed results

Working directory: `/Users/run176504/Documents/Codex/ui26/I0`.
HEADs observed unchanged before and after work:
UI `572ca83444e34f283a7fd04857d81ac4fec7fab7`, backend
`24b760a78f7d2d598f68f43a7be86d9573f0f6a6`.
The verification JSON records SHA256s only for the five changed backend files.

RED, before product repair, exit **1**, six tests / three failed assertions:

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python .local/backend/tests/ui26/scoring_host/check.py --private-source .local/capture-producer-ref --case author-batch --output .local/i0-attempt17/red > .local/i0-attempt17/red.log 2>&1
```

Original failure is observed both in direct reader output and the shared
factory's declared scorer: author evidence remains empty despite the second
same-MID work. A direct closure assertion also exposes acceptance of different
BVIDs resolving to the same aid. All three original failures are preserved.

GREEN, after reader repair, exit **0**, **6/6 PASS**:

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python .local/backend/tests/ui26/scoring_host/check.py --private-source .local/capture-producer-ref --case author-batch --output .local/i0-attempt17/green > .local/i0-attempt17/green.log 2>&1
```

Checks cover exact other-work text and provenance beyond the human digest,
separate refs, each video's own content, three authenticated metadata reads,
one stable author event, order-independent selection, byte-identical immutable
retry, unchanged digest body/seen identities and scratch cleanup. Missing text,
oversize transcript or missing capture, owner/profile/version/source/hash mismatch, missing or
mismatched native IDs, duplicate aid, permission revocation and profile change
refuse before any source is yielded. Valid different MIDs remain separate and
produce no invented author evidence. Single-video unknown-input behavior passes.
The existing factory test also checks actual current Core/U07 source binding,
revocation and native-admission/session/policy fences with declared native ports.

Evidence: `.local/i0-attempt17/{red.log,green.log,red/checks.json,green/checks.json}`;
authored full capture: `green/synthetic-author-batch/`; exact scoped diff and
syntax/HEAD/whitespace audit: `{scoped.diff,source-audit.json}`.
Python AST parsing and both scoped `git diff --check` commands exit **0**.
One complete scoped diff review was performed; no unrelated tests were added or
rerun. The already-passing original patcher/full-capture path was reused.

## Fixture boundaries and C0 handoff

Executed: exact installed private producer copied into disposable stopped test
roots, unchanged patcher/hook/publisher, full-capture reader, actual BiliAPI
response parser, actual current Core PreferencesClient/Store and U07 binding.
Authored/fake: MCP/search/watch subprocess data, in-memory authenticated metadata
HTTP responses, U08 scorer/analysis/job ports and native api_host/session/home.
No external sockets or real account/credential reads/actions were required.

U08 announced committed producer UI `95047f908cc439f26033eff02e380d1c0234ddf3` /
backend `9634885ea10e88a28e7ec41dc2fe0cf8408d25b3` remains unintegrated here;
no C0 accepted manifest was supplied. U08a5 owns normal-U07 denial handling.
This repair neither catches that denial as success nor adds grants.

Pending, all **NOT_RUN**: C0's joint accepted U08/native job integration;
actual selected Mimi automatic analysis with isolated fake effect transport;
independent **Luna High** review; actual effects. This original worker does not
recursively launch the reviewer and does not self-certify RC. C0 collects,
reviews and commits/pushes through its existing authority. Cross-machine work
stays with C0; account binding and threshold setup remain later setup.

No Git mutations, U08 source edits/merges, STATE edits, schema/registration
changes, scheduler/database/ledger, provider/SSH/credential access, permission or
model changes, real Bili/notification actions or production changes. Prior
attempt16 failures/evidence remain in place. STOP_REQUESTED was absent at work
boundaries and final audit. Rollback is the scoped reader/test revert described
in the contract, preserving captures and all native completed/unknown evidence.
