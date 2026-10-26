# C0 native scoring host factory (U08 test support only)

Entrypoint: `host_factory:factory`. Put this directory on the **child**
`PYTHONPATH`, and pass it to I0's unchanged `c0_probe.py --host-factory`.
The accepted factory SHA256 is
`e1467be03f42be39e3989735129d994bc072dfbda8b2b273ab48ff060cc8212e`.
No product source, native runtime resolver, parser, receipt, or shared harness
is replaced. There is no listener, scheduler, tool provider, or external action.

## Host contract and ownership

The context manager creates the actual `APIServerAdapter(PlatformConfig(...))`
and obtains its actual cached/registered `SessionDB`, with a synthetic owner,
isolated named profile and persisted session key/model. Its normal
`disconnect()` releases ResponseStore, run state and cached SessionDB handles.
Core is an actual disposable Store + CorePreferencesHost + PreferencesClient;
U07 is an actual ConnectionService over that same Store. The supplied
`bind_fake_bili(api)` installs only the probe's BiliAPI object as the collect
and follow capability for synthetic account 17. Navigation/account health is
synthetic. No CookieStore or production binding is opened.

Native does not expose a synchronous whole-turn context-manager matching this
factory contract. `NativeAdmission` is the minimal test adapter: native
`_reserve_pending_api_work` and `_api_agent_request_reservation`, native drain
and concurrency gates, native `SessionTurnLeaseRegistry`, and native
`_bind_api_server_session` / `clear_session_vars`. The reservation stays visible
through the direct scorer's real AIAgent construction, execution and close.
One owned event loop only acquires/releases that native lease; no loop thread
or background server is launched. The enclosing I0 factory supplies the native
profile/secret scope. This adapter serves this disposable synchronous host;
it does not claim to hold a different running GatewayRunner's lease/authority.
No change to I0's `c0_probe.py` or `combined.py` is required.

## Public selection and credentials

Supply exactly one of `U08_C0_SELECTION_JSON` or `U08_C0_SELECTION_PATH`.
The JSON has exactly `model`, `provider`, `base_url`, `context_length`.
All four are **public C0-selected values**. No runtime/product default is
chosen here. An endpoint must have no userinfo, query, fragment or expansion.
The factory mirrors this selected OpenAI-compatible transport as a named
native provider entry, with `api_key_env: U08_C0_MODEL_KEY` (the reference only).
Native may canonicalize a custom transport's provider name to `custom`.
The observed native model must still equal C0's selected model.

C0's existing supervisor supplies its already-resolved secret **in memory** as
credential-FD JSON `{"U08_C0_MODEL_KEY": <secret>}`. The FD number is safe in
argv; the value is never in argv, a selection file, or config. The probe owns
`prepared_secret_scope`; factory construction uses an explicit empty prepared
scope. No host config, ambient secret environment or `.env` is inspected by
this support package. Do not copy production configuration/profile files.

The isolated config bounds native output to 2048 tokens through the native
custom-provider request override, request/stale timeout and run budget to 25s,
application attempts to one, automatic recovery cycles to zero, and disables
auxiliary title generation under `auxiliary.title_generation`. The genuine
U08 analysis constructor already makes tools empty, fallback off, iterations
one, memory/context/background review off, and closes each real agent. The
native SDK disables its own retry layer. The probe's total watchdog remains
120s (hard maximum supported by the probe: 180s). A provider rejection or
timeout is evidence to preserve, not an instruction to rerun.

## C0 staging / existing supervisor recipe (NOT executed live by U08)

1. Collect only this directory's source, README and sanitized `evidence/`, plus
   `../U08-a7.md`. Exclude `.private/`, `__pycache__/`, source snapshots and all
   databases. `.gitignore` excludes the private local artifacts.
2. Stage the accepted integrated backend, the existing pinned native source
   `c07501ec411b5364e5b12b7258c25a6a4c758545`, and I0's harness. Check the
   harness hashes against `evidence/synthetic-02-manifest.json`; mutable shared
   files were privately snapshotted for local execution. Keep capture producer
   references private. The existing interpreter is
   `/private/tmp/ui26-i0-a5-runtime/bin/python` on this Mac; C0 chooses the
   corresponding already-prepared native interpreter on its execution host.
3. In the existing credential supervisor, prepare a fresh root (0700), its
   `home/` and `hermes/` directories **before starting Python**. Native imports
   happen before factory entry. `HOME` must equal `<artifact_dir>/home` and
   `HERMES_HOME` must equal `<artifact_dir>/hermes`. The genuine
   `get_profile_dir('synthetic-profile')` then resolves to
   `<artifact_dir>/hermes/profiles/synthetic-profile`; a mismatch fails closed.
4. Supply the following child environment/argv to that supervisor. Variables
   below are C0's existing staged paths, public selection, and credential FD;
   this is an invocation recipe, not a credential loader:

```python
root.mkdir(mode=0o700)  # exclusive, never reuse an uncertain started root
(root / 'home').mkdir(mode=0o700)
(root / 'hermes').mkdir(mode=0o700)
child_env = {
    'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
    'HOME': str(root / 'home'), 'HERMES_HOME': str(root / 'hermes'),
    'PYTHONPATH': str(staged_u08_c0_native_host),
    'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
    'U08_C0_SELECTION_JSON': json.dumps(public_selection),
}
argv = [native_python, '-s', str(backend / 'tests/ui26/scoring_host/c0_probe.py'),
        '--backend-root', str(backend), '--native-root', str(native),
        '--private-source', str(private_capture_reference),
        '--host-factory', 'host_factory:factory', '--artifact-dir', str(root),
        '--deadline-seconds', '120', '--credential-fd', str(credential_read_fd)]
child = subprocess.Popen(argv, env=child_env, pass_fds=(credential_read_fd,),
    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    start_new_session=True)
os.close(credential_read_fd)
```

Keep the existing C0 supervisor's bounded wait and process-group cleanup
(TERM, bounded wait, then KILL if necessary), with an outer deadline slightly
above the 120s probe watchdog. Do not echo captured stdout/stderr, requests,
responses or exception strings. Parse only the probe's final sanitized JSON;
retain native/Core state privately. `factory-lifecycle.json` should show
released admissions and closed resources. A successful local model is wiring
evidence only; C0 alone runs the actual selected provider once wiring is
verified. No live execution occurred in this U08 leaf.

The existing `started.json` uses exclusive create and survives uncertainty;
never remove/rekey it to retry. Cache replay is tested inside the first process.
On STOP_REQUESTED or an unknown outcome, preserve state and return control to
C0. Cross-machine execution, host credentials and any live call remain C0's.

## Reproduce the bounded local checks

From U08, the actual successful full-probe command was:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python \
  tests/features/preferences/c0_native_host/verify_loopback.py \
  --backend-root ../I0/.local/backend \
  --native-root ../I0/.local/i0-attempt6/native-original \
  --native-archive ../I0/.local/i0-attempt6/hermes-c07501.tar.gz \
  --private-source ../I0/.local/capture-producer-ref \
  --python /private/tmp/ui26-i0-a5-runtime/bin/python \
  --case synthetic-02 \
  --correction auxiliary.title_generation-native-config-path-and-video_identity.bvid
```

Exit 0. This historical root already exists and intentionally refuses reuse.
Do not rerun just to accumulate evidence. A justified new synthetic correction
requires a new explicitly named case and correction. The verifier snapshots
six mutable I0 harness files privately, verifies native critical source bytes
against the existing archive, starts only loopback HTTP, sanitizes the child
environment, passes a synthetic key through a pipe, and blocks non-loopback
network connects/DNS with a Python audit hook. It retains private state and
exports only public source hashes and bounded summaries.

`verify_guards.py` is an additional local negative driver, not another live
probe. Launch it in an empty environment with HOME/HERMES_HOME rooted at
`<this-directory>/.private/<case>/home` and `.../hermes`, respectively. Pass
`--backend-root <the frozen full-probe backend snapshot>`, `--native-root`,
`--private-source`, and `--case`. The exact successful launch environment and
argv are in `evidence/commands.json` (`synthetic-guards-02`). Its provider is
always its own loopback server. It checks the native cap, native lease timeout,
extra-action parser rejection and 503 unknown replay, without retrying either
source. Its corrected fixture implements both JSON and SSE.

See `evidence/attempts.md` for preserved failures and precise evidence scope.
