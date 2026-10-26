# I0 attempt13 — bounded existing-account ASR in the combined candidate

Construction and local fake-transport verification **PASS**. Real ASR, VPS,
independent integration review and RC acceptance remain **NOT_RUN**. No Git
mutation/upload, delegation, SSH, real provider request, installed credential/
configuration read, production action or STATE edit occurred. C0 owns collection,
cross-machine execution, publication and acceptance.

Fixed UI `4ad8b04c944545f835eb7ce53178258bdbbc9eb2`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`. U10 helper source HEAD is
`2f34ecc95109eab25b81891fe3e74f3a385a7dc5`; its lab backend HEAD is
`1dfdd015e6db92783e90b3bc0b90e01babf54622`, which is **not loaded** here.
Native comes from the supplied `native-original` at the retained
`c07501ec411b5364e5b12b7258c25a6a4c758545` baseline. The local runner copies
it into disposable test source, adds the explicit isolated-source marker and
runs the existing complete `prepare_native_sources` validation/patch procedure.
The original copy is preserved. Git HEAD labels and actual working bytes are
separate in [the designated result](i0-attempt13-verification.json).

## Implemented composition

`tests/integration/ui26/asr_candidate.py` accepts a trusted optional provider
factory. Its default fake provider remains available. The injected path uses
the actual returned BailianClient, its actual `binding`, and its actual
`usage_sink` throughout NativeASRAuthority, NativeMMHost and ASRService. The
existing native scope verifier, signing clock, processing broker and authority
request port remain in place. Before upload, the host checks that U09 uses the
same local MM guard and ASRService uses the same native request authority.

`tools/run-ui26-model.py --real-asr` explicitly selects U10's existing factory;
it cannot select `--fake-asr` or the local ASR fixture simultaneously. Source
root, host projection, binding file, both account confirmations and a UI-token
output FD are mandatory. Even with the default local fake model, real-ASR mode
has no token-file fallback. The existing actual model/provider/token FD
interface is preserved. Real-ASR refuses model self-check journeys. Fatal real
startup errors expose only fixed refusal codes/error types, never raw paths or
request details. The original STOP_REQUESTED path survives home isolation.

Only the existing global ledger authorizes quota. The existing a5
AccountUsageMirror journals this one attempt after account operations. No
ledger is copied/reset/initialized in real mode; no owner marker/lease is
manufactured for the existing account. Both confirmation flags are required,
and the **actual factory/ExistingAccount** still checks the marker and existing
ledger. A newly discovered managed marker refuses without an owner port; this
CLI supplies no such port. Local fake-account creation is confined to the
explicit `--fake-asr --asr-fixture` regression branch.

The authenticated test-host adapter/observation/fence-reopen routes are mounted
only with the explicit helper input. The browser uses U10's unchanged
`prepareCanary`, actual U09 upload, U10 prepare/submitOnce/resume/list and U01
capture/insert. It reads original bytes back and checks the provider transcript
in the original draft, unchanged draft identity/revision on repeated insert,
one original attempt and persisted readback. The browser blocks off-origin
traffic and chat/run POSTs, records attempted forbidden requests, and never
starts a microphone or sends a chat/model turn.

After awaited operations, the driver invokes the actual native snapshot fence
and manifest validation, clears held ASR source consent, and reopens the same
Core Store and native SessionDB objects while retaining the **same MM owner**.
Normal Store reopening runs its existing current-version migration checks;
there is no standalone schema bootstrap/manual SQL. Resume then denies until
explicit consent is renewed for the **same durable row**. That second API
`submit` is readback/re-consent, not a new attempt or provider retry. Original
UNKNOWN/denial outputs are retained. UNKNOWN gaps may converge on resume;
completed capability results must match exactly. No refund or new attempt is
created to disguise an outcome.

## Exact source dependency closure

Collect the two changed shared-host files above and these five I0 helpers:

- `tools/tests/native/asr_a5_source.py`
- `tools/tests/native/asr_fake_transport.py` (local tests only)
- `tools/tests/native/asr-browser.mjs`
- `tools/tests/native/check_asr_a13.py` (local tests only)
- `tools/tests/native/test_asr_a13.py` (local tests only)

Also collect this report, the designated result and
[the source hash manifest](i0-attempt13-source-closure.json). Keep private
runtime evidence/state outside publication.

The explicit staged U10 source root needs **exactly four** test-owned files,
at their original relative paths `tests/features/asr/attempt5/`:
`real_provider.py`, `account_usage.py`, `live_candidate.py`,
`browser_adapter.mjs`. Their exact SHA256s are in both JSON reports. The loader
executes those original bytes with private import bindings for these helper
names and import-only bootstrap constants. Bootstrap `setup` raises if invoked.
Only `make_client`/`short_wav` are used from `live_candidate.py`; its standalone
candidate is never constructed. The actual `provider_factory` remains U10's;
there is no second real factory or copied domain implementation.

Stage the existing **complete final UI/backend/native candidate roots** and
the existing runtime as before. Every domain import resolves against that
final candidate/backend, including `adapters.multimodal.host`, production,
Bailian client, native authority, U09 and U10. No U10 backend/sys.path overlay,
frozen producer, U10 standalone bootstrap, `run_canary.py`, manual schema or
second host is required. The manifest records the passing host's 661 loaded
project Python sources, 8 additional current-backend sources verified by
importing real-factory definitions without calling readers, and 64 served
browser assets. This is the observed/import-checked source closure, not a
claim that real transport was executed. Installed runtime/stdlib are excluded.
C0 collects/reconciles ancestry subsequently.

## Observed local verification

The designated JSON records exact commands, exit codes and working hashes.
Private logs, snapshots, browser reports and screenshots remain under
`.local/i0-attempt13/`; original isolated state/profile locations remain in
those private receipts. No failed state was deleted or rebuilt.

- Combined actual native/Core/U09/U10/client + real browser/U01: completed
  **PASS**, 14 assertions; UNKNOWN **PASS**, 13; global quota deny **PASS**, 13.
  Fake key/transport counts are respectively **1/1**, **1/1**, **0/0**.
  Native messages and native agent constructions are zero in every case.
- Final `final-u01-dedup` positive evidence also calls actual U01
  `chat:draft-insert` again with the original attempt key: `inserted=false`,
  identical text/revision. This checks U01's stored dedup beyond U10's local
  insertion guard. Its current browser-driver hash is in the designated result.
- Completed screenshot shows `Original draft` followed by
  `UI twenty six acceptance test`. This is the **mock transport's** transcript.
  The local 2.254s PCM16 WAV is synthetic test bytes, not a real spoken-phrase
  recognition result. C0 must use the supplied synthetic spoken WAV.
- Original fake-provider native scope/signature/revocation/snapshot/reopen
  regression: **4 tests PASS**. CLI refusal/import isolation/current-backend
  definition checks: **3 tests PASS**. Python parsing, Node syntax and scoped
  diff whitespace checks pass.
- Final positive rerun matches the current runtime source hashes. Earlier
  UNKNOWN/deny manifests retain their exact tested bytes; the final two source
  changes removed an ineffective test-host quiescence query and exposed fixed
  startup refusal codes. The final positive rerun covers the resulting path.
- Retained failures: local1/local2 refused a synthetic account incorrectly
  nested in test state; local3 returned UNKNOWN because the mock's international
  binding conflicted with the asserted Beijing URL. The fixture was corrected.
  These are test-harness failures, not real provider observations.

Reproduce the bounded local regression with a **new** output directory:

```bash
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python -s \
  tools/tests/native/check_asr_a13.py \
  --output .local/i0-attempt13/new-local-evidence \
  --u10-source ../U10 --native-original .local/i0-attempt6/native-original
```

## One C0 real-browser canary path

Run only this browser path, **not** U10's standalone API canary as well. Use
the existing Hermes UID, existing unmanaged account/projection/binding, existing
runtime and freshly staged marked native copy. Preserve the existing small-cap
policy; do not initialize the ledger or alter permissions/configuration. Values
below are C0-owned runtime path variables, never credential values. No actual
account or binding path belongs in public reports.

VPS launch through C0's existing supervisor, with inherited writable UI-token
FD **4** (never redirected to a file/stdout):

```bash
"$C0_EXISTING_PYTHON" -s tools/run-ui26-model.py \
  --python "$C0_EXISTING_PYTHON" \
  --backend "$C0_FINAL_BACKEND" --native "$C0_STAGED_NATIVE" \
  --state-root "$C0_FRESH_ASR_STATE" --fake-model \
  --real-asr --asr-source-root "$C0_STAGED_U10_SOURCE" \
  --host-projection "$C0_EXISTING_HOST_PROJECTION" \
  --binding-file "$C0_EXISTING_BINDING_FILE" \
  --verified-account-policy --confirmed-unmanaged-account \
  --session-token-output-fd 4 --port 18265
```

C0's existing forwarding/supervisor connects host output FD 4 to browser input
FD **3**. Run the browser once against that isolated origin, using the supplied
2.254s PCM16 WAV saying “UI twenty six acceptance test”. This worker has not
opened/recorded real audio. The input is size/PCM/duration validated and hashed;
real provider text is preserved without requiring a fabricated exact phrase.

```bash
CHROME_BIN="$C0_EXISTING_CHROME" \
UI26_EVIDENCE_DIR="$C0_PRIVATE_ASR_BROWSER_EVIDENCE" \
node tools/tests/native/asr-browser.mjs \
  --external-base-url "$C0_EXISTING_FORWARDED_ORIGIN" --token-input-fd 3 \
  --audio "$C0_SUPPLIED_SYNTHETIC_WAV" --submit-once \
  --remote-ui-input "$C0_COLLECTED_UI_SHA" \
  --remote-backend-input 9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146
```

Do not supply `--expect-fixture` on this real run. Browser exit 0 requires an
observed completed result, actual draft insertion/no duplicate, matching
readback, valid same-owner snapshot/reopen and zero messages/agent construction.
Provider success, independent integration review and RC acceptance remain
separate. C0 source SHA arguments are labelled supplied, not driver-verified.

The real a5 client allows one short synchronous qwen3-asr-flash attempt and the
exact DashScope sync POST; retries, fallback, OSS/filetrans are absent. Preserve
`report.json` checkpoints (especially `providerOutcome`), screenshot, host log,
`asr-leaf-report.json`, `asr-recovery.json`, `asr-source-inputs.json`,
`asr-runtime-sources.json`, originals and every native/Core/MM/account state.
Nonzero/UNKNOWN/denial means collect evidence and stop; never relaunch to obtain
a better result, refund quota, recreate state or retry UNKNOWN.

Cleanup: after collection, C0 sends **SIGINT to this test host's recorded PID**,
waits for its normal native/ASR/broker cleanup and exit, then closes the existing
forwarding/token handles. The browser driver closes its own incognito Chrome.
Do not remove test state/profiles or touch production processes/account files.
If collection/recovery fails, preserve the partial report and original state.

Rollback is a scoped normal source revert of these I0 files, performed later
by C0. It does not reverse an account reservation/claim or delete any state.
STOP_REQUESTED was absent at start and completion. No RC self-acceptance.
