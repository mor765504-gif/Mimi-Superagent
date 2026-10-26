# I0 shared capture leaf

Run from the backend root (the private reference is an external argument):

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python \
  tests/ui26/scoring_host/check.py \
  --private-source /absolute/private/capture-producer-ref \
  --output /absolute/private/check-output
```

Only authored synthetic MCP/watch/HTTP data are fixtures. The exact private
round/storage are copied into disposable private test roots; never add them to
Git. The actual copied round executes its own search/Sess/watch/digest/seen and
cleanup. Native U08 analysis/scorer/job remain declared-port fakes until C0's
accepted manifest. `--case factory` or `--case u07` runs only that changed edge.
For the attempt17 reader repair, `--case author-batch` runs six direct checks:
three authored canonical videos (two with the same verified MID), canonical
other-work evidence and retry/digest parity, whole-batch refusal, single-video
unknown input, owner/profile/event/hash rejection, missing/oversize rejection,
and the shared factory's declared scorer delivery. Native analysis and actual
effects remain NOT_RUN, including duplicate-effect suppression owned by U08.

After validating ALL raw records and authenticated native IDs under the current
owner/profile/read permission, the reader groups this one capture by native MID.
Only the smallest BVID event per MID receives other captured works as author
data, sorted by BVID. Each `{ref,text}` is
`<other-source-event-id>:author-work:transcript` plus that other record's EXACT
full transcript, linked to the original record's watch/text hashes and byte
length in the unchanged capture artifact. Each video's own content remains
`<own-source-event-id>:transcript`; author refs occupy a separate namespace.
Different BVIDs resolving to the same aid reject before any source is yielded.
No digest text, cross-MID records, filesystem history or profile metrics enter
author data. Single-video authors and noncanonical events receive `[]`, requiring
strict U08 unknown author/no-follow. Availability permits analysis, never forces
a known score. This selection is batch-local, not a claim of historical coverage.

Immutable new-reader retries produce the same payload. If an event was ALREADY
reserved using the previous empty-author payload, the changed content hash must
retain U08's existing conflict/completed/unknown behavior; this repair never
rekeys, clears reservations or forces a new analysis to bypass that fence.
The full delta contract is `contracts/common/i0-attempt17-contract.md` in I0.

For C0's explicit **stopped isolated** staged source copy, from an integrated
backend root:

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python \
  -m deploy.mimi_cli.patch_bili_round_scoring \
  --stopped-isolated-copy /absolute/stopped/isolated/video-analysis
```

Both exact producer and storage sources are checked before writing anything.
Running again is unchanged. Unknown or partial sources reject. The patch never
finds an installation or touches production. The shared backend must be present
on the child Python path; the paired runner supplies that path explicitly.

After normal U08/I0 integration, C0 calls the existing job under its configured
trusted native/Core host. No HTTP setup endpoint or second controller is added:

```python
from deploy.mimi_cli.ui26_bili_scoring_host import run_scoring_job

exit_code = run_scoring_job(
    services, preferences=current_preferences_client,
    identity_provider=current_identity, account_mid=current_account_mid,
    round_path=staged_round_path,
    scoring_setup=dict(
        api=current_same_account_bili_api,
        interests_provider=current_trusted_interests,
        api_host=current_native_api_host,
        session_id=current_allowed_analysis_session,
        gateway_session_key=current_persisted_session_key,
        configured_profile_home=current_native_profile_home,
        native_execution_scope=existing_host_execution_scope,
        confirmed_runtime_lock=current_native_runtime_lock,
        artifact_dir=current_private_job_attempt_artifact_dir,
        job_id=current_existing_job_id,
        capture_id=current_existing_capture_attempt_id,
        threshold=None, author_threshold=None, folder_id=None,
    ),
)
```

Names beginning current/existing/staged above are REQUIRED existing host values,
not new endpoint names or defaults. `current_identity()` re-reads the shared
host's current principal/session allowlist and profile authority; U08 shape is
`authenticated=True,principal,profile_id,profile={timezone:...},allowed_sessions`.
U07 receives profile_id as its string profile. The profile dict comes from the
host's actual preferences profile binding, never browser JSON. Interests are the
current configured trusted reader (for the native job, its real interests.yaml
core reader), not selected keyword/digest text. Current Core PreferencesClient
and the actual U07 ConnectionService are reused; no new database or migration.
Existing shared bind_connection_sources must have installed the supplied BiliAPI
object on that exact account/scope. No CookieStore is opened here.

`native_execution_scope()` is the host's existing admission/lifecycle guard,
which may refuse busy/draining/stopped work. It is not an attestation boolean or
a new lock. The native api_host's own `_profile_scope`, current home, persisted
session owner/profile/key/model and current permissions/policy are checked
inside the guard. U08 performs the actual native empty-tool invocation and
effect reservation. No model/provider/tool setting is written by I0.

For C0's later synthetic-content / actual-selected-Mimi probe, use the same
entry and actual native bindings, actual disposable current Core, synthetic
job/capture/session identities, and BiliAPI's existing isolated protocol opener.
Supply `round_runner=...` only to redirect the real staged round's MCP/watch
process ports to the authored fixtures (the tests' round_entry.py shows those
exact ports). The normal job still supplies argv and calls captured_sources
then consume before its final report. Never use a real Bili write opener here.
Existing credential FDs/native setup remain with C0; this leaf reads no keys or
provider configuration. No new model-mode or empty-tools attestation flags.

`artifact_dir` must already exist, be owned by the current UID, and be mode 0700.
Context/artifact files are mode 0600 and stable for the existing attempt.
`capture-v1.json` stores full segment text plus exact joined transcript and watch
SHA/length, excluding watch URLs/auth metadata. Raw watch bytes are explicitly
not retained. Full contract/design/rollback is the lab's
`contracts/common/i0-attempt16-contract.md`.

No opt-in preserves original round behavior. Missing/oversize content produces
a rejection artifact and no score; no digest summary becomes a transcript.
Do not invent an attempt key or replace an uncertain artifact to retry. Remove
scoring_setup/opt-in to disable the wiring and preserve all Core/capture evidence.
The observed read-only U07 denied-action propagation still needs U08 owner
resolution before final combined native job acceptance; it is not fixed here.
