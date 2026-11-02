# Browser host canonical verification — event 262

The existing host candidate and final material-list expiry check were reconciled with main `9994308a22b376f7d0f0d27854659dcb2a1f0f16` without resetting or discarding the previously accepted finance fixtures. The exact tested source baseline is `6061248dc0215fd95b168fd11eba7fcdaa04ed9d`; this report and its NEXT pointer do not change that baseline.

On local macOS using the existing Python 3.11.16 runtime, C0 ran:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH="$IB:$IB/core" python -B -m pytest -p no:cacheprovider --basetemp=FRESH_OWNED_TEMP tests/browser_runtime/test_profiles.py tests/browser_runtime/test_profile_cleanup.py tests/browser_runtime/test_host.py -q --tb=short
```

The observed result was **PASS: 53 passed, 4 subtests passed in 6.19s; exit 0**. No BR01_ENGINE_SNAPSHOT, CB_CORE_SNAPSHOT, BR03_AUTHORITY_SNAPSHOT, BR03_ENGINE_PATH or BR03_CB_PATH override was present. The test process had an owned, detached lifecycle and a fresh temporary directory. The private run record is `e9-262-C0-host-canonical53-result.json` in the original D03 lane.

Earlier C0 runs remain recorded: the incomplete 75-second run and a subsequent first-six sequence with 1 failure / 5 passes, a child join timeout and unresolved process exit. Worker event 253 could not reproduce the failure under either requested Python path, including the same 53-item collection / first-six selection. Its child lifecycle trace is diagnostic; neither the high file-descriptor limit nor any other root cause has been proved. This fresh pass does not relabel those earlier observations.

The fixed candidate retains material-list final expiry filtering and the existing profile/host authority and cleanup checks. Historical live Mac 216 and Linux 220 host/UI acceptance retain their own versions and scope; this local test does not replace them. New remote checks, normal PR merge, deployed state, customer acceptance and full D03 acceptance remain separate. No workflow, runner, runtime, default model or production setting changed. Rollback follows the normal PR revert path; no user profiles or private assets were removed.
