# Operations guide

**English** · [简体中文](OPERATIONS.zh-CN.md) · [Project overview](../README.md)

This guide covers the published paired-source repository and its verified local entry points. Existing production service names, absolute paths, systemd units and dated server reports under `backend/` belong to their original environments; review them before adapting them to a new host.

## Runtime layout

```text
Browser (loopback HTTP, trusted session)
  -> frontend/server: UI and feature adapters
     -> existing CoreServiceHost: permissions, state, jobs, receipts
        -> SQLite + private blobs (one writer)
     -> explicitly configured Hermes / external providers
```

The isolated launcher owns one temporary Core writer. A production host must compose the UI with its existing `CoreServiceHost` using [`create_application`](../frontend/server/shared/ui26_host.py); do not start another writer against the same database.

## Installation and configuration

Follow the [quick start](../README.md#quick-start). Verify the selected interpreter supports Python 3.11+, including when macOS ships an older `python3`. Use `.venv/bin/python` for all commands. `httpx==0.28.1` and `PyYAML==6.0.3` are pinned in `requirements-convergence.txt`; optional subsystems have their own dependencies and setup instructions.

| Input | Meaning |
|---|---|
| `--python` / `UI26_PYTHON` | Explicit Python interpreter; defaults to the wrapper's interpreter |
| `--state-root` | Required isolated state directory; fixture mode requires a new directory under `/tmp` |
| `--port` | Loopback port in `18260`–`18269`; default `18260` |
| `--factory` | Required for `live`; absolute path to trusted host-owned Python code exporting `build(core_host, root, state_root)` |
| `sources.lock.json` | Source baseline and import identity, not a deployed release version |

There is no automatic `.env` loader in the root wrapper. The child launcher deliberately strips inherited credentials, proxies, production profiles and scheduler settings. A trusted factory must explicitly obtain its intended configuration and bind identity, session verification, native services and provider scopes. Credentials belong in the host's private secret store, never in the public checkout.

## Local fixture and test session

```sh
MIMI_STATE=$(mktemp -d /tmp/mimi-fixture.XXXXXX)
.venv/bin/python tools/superagent.py fixture --state-root "$MIMI_STATE" --port 18260
```

The same terminal must stay open. `/tmp` is intentional: the workshop fixture rejects other roots. Empty directories are initialized with `.ui26-isolated.json`; existing directories must carry the exact ownership marker. The state path printed by the launcher can be canonicalized on macOS (`/private/tmp/...`). Use a fresh directory for independent trials.

Open `http://127.0.0.1:18260`. The shell can load without a session, but feature APIs return `401 AUTH_REQUIRED` until authenticated. For a disposable fixture only, open browser developer tools on that origin, read the local file `$MIMI_STATE/browser-session-token` privately, and set:

```js
document.cookie = 'ui26_test_session=PASTE_LOCAL_FIXTURE_TOKEN; Path=/; SameSite=Strict';
location.reload();
```

The file is mode `0600`; do not copy its value into issues, screenshots or logs. This is a synthetic test session, not a production login mechanism. The fixture's outer mode is `EXTERNAL_PROTOCOL_FIXTURES`; the composed App can still report `fixture: false` because it exercises actual authentication. Use the launcher mode to interpret the environment.

Stop with **Ctrl+C** and check that the port is closed. Retain the state directory while diagnosing a failure. The fixture token and sessions are ephemeral and may change on restart. Temporary directories are not durable production storage.

## Health and logs

From another terminal:

```sh
curl --fail --silent --show-error http://127.0.0.1:18260/api/health
curl --silent --output /dev/null --write-out '%{http_code}\n' \
  http://127.0.0.1:18260/api/features/preferences
```

Expected: health returns `host: ready`, a feature list and `backends: not_probed`; an anonymous feature request returns **401**. A health response proves HTTP readiness only. It does not prove provider health, delivery, job completion or model quality. Use the corresponding service receipt/readback for those claims.

Startup emits JSON including URL, mode, interpreter, schema version and mounted features. HTTP access logs and failures go to the terminal. For a retained local log:

```sh
mkdir -p .local/logs
.venv/bin/python tools/superagent.py fixture --state-root "$MIMI_STATE" \
  > .local/logs/fixture.log 2>&1
```

Keep this foreground command in its own terminal and stop it with Ctrl+C. Apply host-specific rotation and retention for long-running services. Avoid logging request bodies, cookies, tokens or document contents. Root CI uses GitHub-hosted runners and requires no production secrets.

## Explicit real-service bindings

```sh
.venv/bin/python tools/superagent.py live \
  --factory /absolute/path/to/trusted_host.py \
  --state-root /absolute/path/to/new-isolated-state \
  --port 18260
```

The factory is executable trusted code, not a downloaded configuration file. It must return `(app, cleanup)`, supply host-owned identity/session/provider bindings and release resources in `cleanup`. A fixture factory requires the explicit fixture command and cannot silently stand in for a live factory.

This entry still creates isolated Core state; it does not launch the production gateway, consumers or scheduler. For an existing deployment, integrate through the existing host composition boundary. Hermes and optional collectors/providers require their own installed runtime and explicit configuration. Public-domain hosting remains unimplemented in this publication: the current server is loopback-only with Host/Origin checks. Do not disable those checks or treat a generic reverse-proxy snippet as a verified deployment.

## State, backup and recovery

Keep runtime state outside the Git checkout. Relevant state includes Core SQLite, referenced blobs, host-owned memory authority/control files, adapter spools and delivery receipts, Hermes state, and private configuration. A source clone or Git tag is not a business-data backup.

The existing [`backup.snapshot`](../backend/core/assisthub_core/backup.py) uses SQLite's backup API and a blob manifest. An active memory host must invoke it through the currently bound writer/recovery guard so its snapshot fence is respected; a separate ad hoc Python process is not equivalent. Do not copy a live `.db` file as a backup, omit referenced blobs, or remove authority markers to bypass a failed guard.

Store encrypted backups off-host, restrict access and retain versions according to the deployment's recovery objectives. Verify manifest hashes and SQLite integrity in a separate recovery directory. The existing `backup.restore` refuses existing targets and verifies blob hashes, row counts and database integrity. Restoration still requires the host's authority reconciliation; archived authority markers do not establish current authority. Restore testing is deployment-specific and was not performed against production during publication.

## Updates and rollback

1. Record the deployed commit, configuration version, schema, dependency versions and current backup before an update.
2. Fetch changes into a separate branch/worktree. Review the diff and source/component rules; do not develop on the clean local `main` mirror.
3. Run `tools/verify_sources.py`, root tool tests, `tools/superagent.py check`, `tools/smoke_fixture.py` and any tests affected by your change. Root CI covers these bounded checks, not all business features.
4. Use a normal PR to integrate. Source publication and merging do not deploy a server. Select an explicitly approved release for host-specific deployment.
5. If an update fails, retain logs, state and uncertain receipts. Switch back to the previously verified code/configuration only after checking schema compatibility. Use a new PR/revert for source rollback; do not force-push shared history.

Never discard new business state or replay uncertain external actions as part of a code rollback. A data restore is a separate controlled recovery, not an automatic side effect of `git checkout`.

## Troubleshooting

| Symptom | Action |
|---|---|
| Missing `httpx` / `yaml` or old Python | Install the pinned requirements into the selected 3.11+ venv; pass `--python` if needed |
| `prepare` refuses an existing path | Inspect `frontend/.local/backend`; preserve the existing path and resolve its ownership before changing it |
| `disposable /tmp root required` | For fixture mode, create a fresh `/tmp/mimi-fixture.*` directory |
| State-root ownership error | Use a fresh empty directory; do not erase another environment's marker |
| Address already in use | Stop your previous fixture or choose an unused port in `18260`–`18269` |
| `401 AUTH_REQUIRED` | Configure the trusted host session; for fixtures only use the local test cookie |
| `403 INVALID_HOST` / `INVALID_ORIGIN` | Use the exact loopback origin; keep the boundary checks |
| Health ready, feature unavailable | Inspect that feature's host binding/provider and receipt; readiness does not probe backends |
| Memory current-authority error | Inspect the host's recovery/authority state; do not delete guard files or bypass the error |

## Further references

- [Core architecture](../backend/docs/architecture/LEAN_CORE.md) and [Core module](../backend/core/README.md)
- [Original state/evidence index](../backend/docs/program/NEXT.md)
- [Public import validation](PUBLICATION.md)

## macOS Mimi preparation

Use `mac/release.py` as the common entry point. A package contains the paired source, app, setup scripts and a build manifest; the Python runtime and pinned kernel are installed separately. A shell-only app or ZIP is not a complete installation. The final build must use C0's reviewed, sanitized export, not a private preparation copy.

```sh
python3 mac/release.py prepare --source /absolute/reviewed-export --output /absolute/new-package
python3 /absolute/new-package/mac/release.py verify --package /absolute/new-package
mkdir -p "$HOME/Applications"
python3 /absolute/new-package/mac/release.py install --package /absolute/new-package --apps "$HOME/Applications" --setup --python /absolute/python3.13
python3 /absolute/new-package/mac/release.py verify --package /absolute/new-package --runtime "$HOME/Library/Application Support/Mimi/runtime/bin/python3"
```

Setup requires Python 3.11–3.13, pip, network for dependencies and the digest-verified pinned kernel. If the exact pinned archive is available locally, pass `--kernel-archive /absolute/archive.tar.gz`; the existing harness still checks its fixed SHA-256. Setup refuses existing state. A failed setup can leave a partial private directory: preserve and diagnose it before retrying in a fresh directory. Never rerun setup over existing data. Default home is `~/Library/Application Support/Mimi`. For isolated Finder acceptance, prepare with `--test-home /absolute/short-test-home` and install with the matching `--home`; this uses an independent bundle identifier and nonpersistent WebKit storage. Long data paths can exceed the Unix socket limit.

`release-manifest.json` records the actual paired-source tree hash, kernel pin, executable hash, architecture, binary minimum macOS version, bundle ID and direct requirements. `verify` checks source and tool hashes, bundle signature, and reports the selected runtime and its dependencies using the same validated private tool paths used by the app. The current local build is ad hoc signed and not notarized or Developer ID signed. Signature verification is not Gatekeeper acceptance. First configuration uses existing onboarding validation; later changes apply after an explicit Restart. Stop warns that active work can be interrupted; closing the window leaves the service running. Logs and reconnect are in the menu. Local login, file selection, downloads and notifications require physical acceptance; a headless request is not UI proof.

For optional tools on macOS, [Homebrew](https://docs.brew.sh/Installation) provides `brew install node@22 poppler ffmpeg` ([Node 22](https://formulae.brew.sh/formula/node@22), [Poppler](https://formulae.brew.sh/formula/poppler), [FFmpeg](https://formulae.brew.sh/formula/ffmpeg)). Installation discovers known executable locations and records verified absolute paths, versions and hashes in the private Mimi home. Finder launches use only individually validated private tool slots plus system paths; shell PATH and global HOME are unchanged. The Tools menu displays missing tools and can select Node. If Node is missing, the app explains that interactive cards are unavailable. Reconfigure a missing or changed executable and restart when needed. Hermes browser automation additionally needs an appropriate browser backend, such as [agent-browser](https://agent-browser.dev/installation): `brew install agent-browser` followed by `agent-browser install`. This downloads a browser; an existing Chrome app alone is not proof that the backend works. The optional flight provider has its own `backend/adapters/flight_compare/requirements-provider.txt` and separate Python environment; if that file is included in the reviewed export, the following prepares that provider's dependencies and browser (network required):

```sh
MIMI_SOURCE="$HOME/Applications/Mimi.app/Contents/Resources/source"
/absolute/python3.13 -m venv "$HOME/Library/Application Support/Mimi/optional-flight"
"$HOME/Library/Application Support/Mimi/optional-flight/bin/python3" -m pip install -r "$MIMI_SOURCE/backend/adapters/flight_compare/requirements-provider.txt"
"$HOME/Library/Application Support/Mimi/optional-flight/bin/python3" -m playwright install chromium
```

This follows [Playwright's browser instructions](https://playwright.dev/python/docs/browsers); host binding and product integration remain separate and require validation. Optional environments are not part of the Mimi state backup.

### Tool configuration and checks

The app's **Tools** menu shows configured and missing tools and lets you select Node. For optional PDF/media/browser tools, use the installed helper; these commands operate only on the specified private Mimi home:

```sh
MIMI_HOME="$HOME/Library/Application Support/Mimi"
MIMI_APP="$HOME/Applications/Mimi.app"
MIMI_PY="$MIMI_HOME/runtime/bin/python3"
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" discover
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" status
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" configure --tool node=/absolute/path/to/node --tool pdftotext=/absolute/path/to/pdftotext --tool pdfinfo=/absolute/path/to/pdfinfo
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" install-ffmpeg
"$MIMI_PY" /absolute/package/mac/verify_tools.py --home "$MIMI_HOME" --source "$MIMI_APP/Contents/Resources/source"
```

FFmpeg installation is optional, downloads an arm64 macOS wheel with a fixed SHA-256 and installs it under the private home; it does not supply `ffprobe`. For an existing ffprobe or browser tool, register `--tool ffprobe=/absolute/path` or `--tool agent-browser=/absolute/path`. Tools must be executable; version and SHA-256 are recorded, and a changed or missing executable is excluded until reconfigured. A dependency discovered in another application's cache can disappear after updates. Tool configuration and optional binaries are outside `state` and are not included in the state backup; same-home upgrades and rollback retain them. Reinstall or re-register tools separately when needed. A successful tool probe is not a physical UI acceptance.

### Local maintenance and upgrades

Use the Mimi application menu **Stop Mimi** to stop its service; closing its window leaves the service running. Stop may interrupt active work. The following commands operate on the standard default home and an installed app; adjust the two paths together for an isolated home. The app must contain the matching maintenance module and the private runtime must already be installed.

```sh
MIMI_HOME="$HOME/Library/Application Support/Mimi"
MIMI_APP="$HOME/Applications/Mimi.app"
MIMI_SOURCE="$MIMI_APP/Contents/Resources/source"
MIMI_PY="$MIMI_HOME/runtime/bin/python3"
export PYTHONPATH="$MIMI_SOURCE/backend:$MIMI_SOURCE/backend/core"
export PYTHONDONTWRITEBYTECODE=1
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" diagnose
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" stop
mkdir -m 700 "$HOME/Mimi Private Backups"
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" backup --output "$HOME/Mimi Private Backups/before-upgrade.tar.gz"
```

Use a new backup filename each time and protect the private backup directory: the archive includes configuration, keys and state, and is not encrypted. Backup checks the instance identity, listener and open files and refuses a running or unverified service, links and special files. It includes the owned state including kernel and custom content, but does not copy the Python runtime or external workspace. Back up workspace files separately. A crash can leave sockets that require owner investigation; do not delete them automatically.

With the service stopped and a verified backup, prepare the new package with `mac/release.py prepare` and run `python3 /absolute/new-package/mac/release.py install --package /absolute/new-package --apps "$HOME/Applications"` without `--setup`. The installer checks the current runtime's Python version, direct pinned dependencies, the installed kernel's declared dependencies, pip consistency and kernel pin before replacing the app; mismatches stop the upgrade and preserve data. It retains the previous app alongside the new one and does not replace the data directory or runtime. Start the new app and verify its workflows. To roll back, stop the service and run `python3 /absolute/new-package/mac/release.py rollback --previous /absolute/path/to/Mimi.previous-IDENTIFIER.app --apps "$HOME/Applications"`; the retained previous path is printed by install. Rollback also checks its source's kernel and dependencies against the existing runtime and retains the displaced app. If state rollback is needed, with the service stopped run:

```sh
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" restore --archive "$HOME/Mimi Private Backups/before-upgrade.tar.gz" --replace
```

Restore validates the private archive, path types and per-file hashes before replacing anything and retains the prior state and configuration alongside them. **Current restore accepts only the original home path**: moving state requires a verified Core authority and Native path migration that is not implemented. A fresh installation at the original path must separately provision a compatible runtime. These commands have not established recovery from an interrupted restore or all database corruption cases.

Cross-home and cross-user restore are unsupported. `portable-preflight` only inspects an archive; it does not restore or activate data.

The installer restores the old app on a caught replacement error. An interrupted process or power loss between directory renames has no automatic transaction journal; retain and inspect `Mimi.previous-…` and the data directory before manual recovery. Exception rollback is not proof of power-loss recovery.
