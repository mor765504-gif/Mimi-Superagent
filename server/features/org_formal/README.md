U15 exports `feature.py:register(app)` and `registry.py:RegistryReader(path, *, source_kind, source_id).read()`.

The actual route is `GET /api/features/org_formal/registry`. It reads the configured file on every request, hashes the exact bytes, validates stable IDs/status/references/cycles and returns `contracts/seats.json` (`seats.v1`). It never reads a request-supplied path or uses prototype data. There are no writes, new domain database, SQL migration, Core tool, or network request. The canonical host file remains the authority. YAML uses the installed host PyYAML runtime; JSON registries use only the standard library. A missing YAML runtime reports `YAML_RUNTIME_REQUIRED`.

I0 binds this trusted configuration before registration:

```python
app.services['org_formal'] = {
    'registry_path': authorized_registry_path,
    'source_kind': 'registry',       # fixture only in explicit host fixture mode
    'source_id': 'organization',     # safe public label, not a secret filesystem path
    'registry_readers': [trusted_principal], # explicit full organization read grant
    # Optional callable supplied by U16/U17, never browser-controlled:
    # 'instances': lambda identity: actual_running_instance_records,
}
```

Without a full read grant the adapter projects only `request.auth.allowed_seats`, redacts invisible parent/called_via IDs, and omits diagnostics referencing hidden records. Empty/unknown access denies. The host supplies `authenticated` and `principal`; headers/query names cannot grant access. `allowed_seats` remains required to navigate to a seat, even for full-registry readers. The host's real U07 authentication and read policy are integration gates.

Instance records use `run_id`, `spawned_by`, `seat`, `status`; only `run`/`running` records attributed to a visible formal spawner are returned. `instances=null` means the observer was not configured. A configured provider failure is an actual error, never a synthetic zero. Source kinds and fixture mode must be explicit; example/sample/fixture file names are refused as formal sources.

Registration is discovered automatically by mount-v1; no root import or registry change is needed. The isolated AssistHub source contains no existing seats authority to call. No backend product file was changed: a read-only host-file adapter satisfies this read-only line without cloning Core persistence. The backend unique check `tests/ui26/org_formal/test_host_reader.py` exercises this concrete adapter from the isolated checkout.

The original `seats-registry.md` / `seats.example.yaml` snapshots are referenced by the task but were not supplied in `.local/backend` or `sources/`; validation follows the task's enumerated required fields and preserves optional native values verbatim. C0 must reconcile this projection against those exact source files before shared-contract acceptance.

Rollback: normally revert only U15's files and remove its host binding, preserving registry/domain data. No production registry file is changed by this feature.

Line checks (cwd U15): `python3 -m unittest discover -s tests/features/org_formal -p 'test_*.py'`; `node --test tests/features/org_formal/feature.test.mjs`; `node tests/features/org_formal/browser-check.mjs`; `U15_FIXTURE=1 node tests/features/org_formal/browser-check.mjs`. On this host Node 26.10 / 24.16 both reject the removed `--experimental-default-type=module` flag (exit 9); current Node detects native ESM without modifying root package metadata. Python is 3.9 with installed PyYAML 6.0.3. Browser smoke binds only reserved loopback ports 18450/18459.
