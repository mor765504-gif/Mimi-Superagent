# I0 fixed integration wave7 — construction handoff

The concrete shared delta is prepared. All 52 fixed inputs are ancestors of the
local candidates. The three original red integration assertions now pass in
bounded verification. A new actual-native browser gate remains FAIL after a
control update: U13 loses the trusted restore provenance, disables the canonical
button and replaces the App. This is not RC acceptance.

New shared source is **uncommitted/unpushed for C0**, as explicitly assigned.
Only authorized input merges were committed locally. No remote/main merge,
feature-owner edit, recursive/native agent, production/config/service/runner or
credential change, real external model/channel/account effect occurred.
The sole C0 STATE was read, not edited; all three milestones remain false.

## Exact candidate and files

- Start UI `7aa634361c80d9e2919a7c02d61a3ad34a39b418`; after eight conflict-free
  normal input merges `0095917d5ad89eb87d9908c17299553aaf89eae1`.
- Start backend `dc938d526f9be21482c39272c8edeedade6db05d`; after five
  conflict-free normal input merges `b94e52af927272c0025bff2acebab32ae47c556d`.
- Explicit manifest `.local/integration-inputs-a7.json`, SHA256
  `52b32d49a4bb7d199f4ae15a7d83973c32263ecf7f34e27dff027c174078bc0c`.
  Its bytes/heads were not updated from floating files. The public
  [candidate fingerprint](i0-attempt7-candidate.json) lists all 26+26 input SHAs,
  first-parent merges, final working-file hashes and later unconsumed heads.
- Original native public source remains
  `c07501ec411b5364e5b12b7258c25a6a4c758545`; the retained archive was rehashed as
  `400f709e740521c52f78c5af8e1360016319b0d74d633ff7c70fddc473831ba2`.
  Native generated outputs are fingerprinted separately from that original.

UI shared changes: `server/shared/ui26_host.py`; `tools/run-ui26.py` and the new
`tools/run-ui26-model.py`; files under `tests/integration/ui26/`; stage runner,
model-only requirements and instructions under `tests/integration/vps/`.
Backend shared change: only `deploy/mimi_cli/ui26_host.py`.
Owner modules and original `test_owner_gates.py` assertions were not edited.
The original browser nested-button assertion is byte-identical; only its private
staging directory was made `/tmp` so it uses the actual disposable workshop host.

The complete scoped diff was reviewed once; whitespace, Python/JS syntax, input
ancestry and write ownership pass. Per-browser before/after source fingerprints
are preserved. Final unused-import/whitespace cleanup is recorded in the final
working hashes; earlier tests are not relabeled as new committed-baseline runs.

## Integrated behavior

U01 alone parses/forwards native Session SSE and nonstream completion. The root
now binds its `observe_session_event` directly to the same U13 repository's
`observe`, retaining current trusted identity and the native-history membership
verifier. NativeSessionOwnership and current rotation/group mappings remain.
The isolated source installer composes U01 identity, U05 request-memory refresh,
all five U11 leaves including Session, and U22 execution/output/usage/terminal/tick
hooks. All preimages and generated syntax validate before target writes;
reapplication is byte-identical. The tested U01/U11 and U01/U05 valid orders match.
No parser, sender, scheduler or business authority was copied.

The U17 HostBinding now receives actual U18 WorkshopRedo, U19
WorkshopAcceptance, U20 DeliveryService and U21 WorkshopFlagsClient over one
WorkshopStore/Authority/Supervisor/repository/socket. The new trusted
`workshop_candidate:workshop_gate` satisfies the original U17 gate. Actual U18
processes start, exit and collect; actual Integration prepares a CandidateRun and
executes semantic file/readback checks in the real combined worktree. U19 records
fresh independent evidence and accepts; U20's real local Git CAS and authoritative
proof/readback/reconcile succeed with the same operation. Check outputs, P5
journals and disposable Git proofs remain at their actual private evidence refs.
U21 correction retains a real redo receipt through client recreation and
collection. Its incident input is explicitly synthetic FAIL data, not candidate
acceptance evidence. U20's separate crash-after-CAS scenario remains original
owner evidence; it was not re-created or promoted here.

The actual workshop browser exercises U19 acceptance, U20 CAS/requery and U21
record/correction on those concrete services. It also exercises U11's existing
session event/card mount against the real Core approval authority with an
explicit pending protocol fixture. The card appears without demo `ask` or
synthetic native chat rows. This UI-card check does not claim a full native tool
execution; the original U11 native caller suite supplies separate scoped proof.

U07 construction uses the actual BridgeClient signature, including existing
trusted peer UID/GID grants, with no host membership/service change. Bili's
installed collect/follow capabilities are the actual same-account API methods;
current Core grants remain separate, and read does not authorize writes. The
restored U08 main factory receives explicit round path/current identity/current
U07 grant and is not run externally. Numeric video/author policy/source remains
pending; no grade or threshold was invented.

U22 producer selectors are distinct from browser selectors and re-resolve current
identity on callbacks. The same RoutineService receives native job/execution IDs,
actual output refs, terminal outcomes and coverage. The U08 wrapper replaces the
single native `run_job` invocation. Actual local no_agent script success is
observed; replay and disabled preference execute no second script. A denial is
recorded as native failed / `policy_skipped` with `suppressed_policy`, before
output/delivery, rather than an invented success. No Core attempt or price is
fabricated. U22's source-specific systemd timer remains separate and unexecuted
on this Mac.

## Runnable native model-only host

[run-ui26-model.py](../../tools/run-ui26-model.py) and
[model_host.py](../../tests/integration/ui26/model_host.py) import the real
APIServerAdapter/AIAgent/SessionDB. They retain the original handlers,
conversation loop, persistence/finalizer, renderer and Core services. Trusted
host hooks fix model construction and append the actual passive U05 provider
block in the explicit empty-tool mode. They do not AST-stub AIAgent. Actual
platform toolsets, agent schemas and fallback chain are empty; native safe mode
and a new minimal `/tmp` home exclude production profiles/plugins/skills/jobs/MCP.

The launcher accepts explicit trusted model/provider/base URL/actual context
capacity and an inherited readable credential FD. It scrubs inherited environment
and never persists/logs credentials or accepts browser model authority. Worker
verification used only a local OpenAI-compatible model HTTP leaf. Three actual
native turns prove generation -> canonical saved ID -> U13 control PUT -> U14's
U01 nonstream next turn -> history/U25 feedback and U05 cross-session memory.
The fake credential sentinel did not occur in any isolated state file. The
inherited-FD branch is separately exercised against a local model leaf.
C0's selected existing VPS endpoint and real model turn remain NOT_RUN.

See the [runnable commands and boundaries](../../tests/integration/vps/README.md)
and [test-only model dependencies](../../tests/integration/vps/model-requirements.txt).
The native browser launcher retains its red App/control assertion; API success
is not substituted for that browser gate.

## Observed verification

macOS arm64, Python 3.11.16, Node 26.10.0; no pytest. The
[verification receipt](i0-attempt7-verification.json) binds actual command argv,
exits, log hashes, boundaries and browser source snapshots to the candidate.
Exact unabridged argv/cwd/logs and failed first attempts remain private in
`.local/i0-attempt7/commands.jsonl` and `.local/i0-attempt7/logs/`. All a6 logs and
Linux statuses were left intact.

| Check | Observed result |
| --- | --- |
| Actual app/Core/P5 common, original owner red assertions retained | 14 PASS, exit 0 |
| Original native identity/persistence/rotation assertions | 5 PASS, exit 0 |
| Original U11 native terminal/Session/approval caller assertions | 16 PASS on Mac, exit 0 |
| Normal native ownership and MM current-authority check | 2 PASS, exit 0; MM is negative authorization only |
| Corrected brief unittest package invocation | 10 PASS, exit 0 |
| Actual JS owner composition | 14 PASS, exit 0 |
| Native patch orders/idempotence + real U08/U22 local producer | 2 PASS, exit 0 |
| Original U17 real CandidateRun/checks/U19/U20 gate | PASS, exit 0 |
| Actual workshop/U11-card browser | 10 PASS, exit 0, no uncaught exceptions |
| Ordinary unified browser, including unchanged U12 nested-button assertion | 9 PASS, exit 0, no uncaught exceptions |
| Imported full-native model-only API journey | PASS, exit 0; three actual AIAgent turns, model leaf fake |
| Full-native browser after control | 7 PASS / 3 FAIL, exit 1; no uncaught exceptions |

The three native-browser failures share one owner defect. U14 emits
`genui:restore` after successful PUT; U13 subscribes with `store.restore(record)`
without `provenance: 'core'`. Its trust gate demotes the returned canonical record
to pending, clears the rendered message ID, disables the button and replaces the
App. `native-browser4/pre-button.json` captures the disabled empty-ID button and
changed iframe; screenshots/DOM/report are retained alongside it. The actual
Core state PUT and reload/history restoration pass. I0 did not trust browser
records automatically, patch U13/U14, hide the button or weaken the assertion.
C0 needs an original-owner repair head and a later explicit manifest for this.

## C0 continuation / publication

1. Review and commit/push the scoped shared files in both candidates. Preserve
   these merge SHAs and working hashes as the tested construction baseline.
   No new-source upload or main/remote merge is claimed by I0.
2. Collect a new explicit manifest for later committed owner repairs. U07, U10,
   U11 and U22 have further observed committed heads, listed exactly in the
   candidate JSON, all **not consumed**. No dirty owner files were read. The
   U13/U14 trusted-restore repair is additionally required by the actual browser
   failure. Do not silently consume any new head on this a7 candidate.
3. MM positive still requires the original U10/Core issuer's exact current U09
   browser-original/source/task/attempt association. The original native issuer
   rejects `exact_current_original_required`; no alternate school-lark identity,
   permissive signer or provider call was substituted.
4. On the existing Linux stage rerun **only** the corrected command below for the
   prior brief relative-import error, retaining its new exit/log separately:

   ```sh
   "$runtime" -s -m unittest discover \
     -s .local/backend/core/tests -t .local/backend/core \
     -p test_tool_brief.py -v
   ```

   Use the same scrubbed stage environment from `stage-native.sh`. The supplied
   a6 Linux approval result remains 14 PASS / 2 VERSION_CONFLICT errors on the
   original initial-decision tests. Mac's 16 PASS does not close that Linux gate;
   the unconsumed U11 owner repair must be evaluated on its own fixed candidate.
5. C0 retains selected Linux/cross-UID/systemd/model endpoint execution, Luna High
   independent acceptance and full four-group/CI gates. Their a7 status is
   NOT_RUN, not product PASS. No production action is authorized by publication.

STOP_REQUESTED was absent at the latest checks. The deterministic final lane
check has no READY_IDLE package and keeps I0 on the existing executor; some
GitHub checks remain unverified/without CI conclusions. No duplicate controller,
worker or native subagent was started. Roll back only by a scoped source revert,
retaining input ancestry, domain/memory rows, native receipts and private failed
states. All milestones remain false.
