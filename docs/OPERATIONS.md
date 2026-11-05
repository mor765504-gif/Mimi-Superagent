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

A usable app requires a reviewed paired source export, a private Python 3.11–3.13 runtime and the pinned kernel. Build `mac/build.sh /absolute/output /absolute/export`, provision a new data directory with `mac/setup_runtime.sh /absolute/export [kernel-source] [python]`, then install with `python3 mac/install.py /absolute/output/Mimi.app /absolute/apps-directory`. Installation retains the previous app. A shell built without source is not a complete package. Setup needs dependency and kernel downloads unless supplied locally; it refuses to overwrite existing state.

The default data directory is `~/Library/Application Support/Mimi`. `MIMI_HOME` must be an absolute path when launching the binary and applies to both setup and app. For Finder-based isolated acceptance, build with a third argument: `mac/build.sh /absolute/output /absolute/export /absolute/test-home`. This embeds that test home, gives the bundle a separate identifier and uses nonpersistent web storage. Do not use a test bundle as the normal installation.

The first launch asks for provider, model, key and an existing workspace; settings use the runtime's one-time validation and private storage. Existing provider, model and workspace can be edited; leave a valid key blank to retain it. Updates preserve a recovery copy and take effect after an explicit restart; the running service is not silently stopped. Open Logs, Start, Reconnect and explicit Restart are in the menus. Closing the window leaves the owned service running; restart warns that running tasks may be interrupted. Reconnection checks the saved process start identity and listener ownership, not health alone. Data and accepted jobs remain in the data directory, but job recovery after a crash or explicit restart requires separate physical acceptance.

The assembled local build is ad hoc signed and passes strict code-signature verification; it has no Developer ID and is unnotarized, so Gatekeeper distribution acceptance is not established. The app signs into the verified owned local service before opening the workspace. File picker, download destination and native notification bridge require physical testing with permission and a real workflow. Readiness does not prove provider or task completion.

Keep isolated test-home paths short enough for the Unix socket path (the macOS limit applies); an overly long data path causes startup to fail.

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

With the service stopped and a verified backup, build the updated app from its matching reviewed export (`mac/build.sh /absolute/output /absolute/export`) and install it with `python3 mac/install.py /absolute/output/Mimi.app "$HOME/Applications"`. The installer retains the old app alongside the new one; the existing data directory and Python runtime are not replaced. Start the new app and verify its own workflows. For rollback, stop the service, retain the current app, and install the retained previous app using the same installer. If state rollback is needed, with the service stopped run:

```sh
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" restore --archive "$HOME/Mimi Private Backups/before-upgrade.tar.gz" --replace
```

Restore validates the private archive, path types and per-file hashes before replacing anything and retains the prior state and configuration alongside them. **Current restore accepts only the original home path**: moving state requires a verified Core authority and Native path migration that is not implemented. A fresh installation at the original path must separately provision a compatible runtime. These commands have not established recovery from an interrupted restore or all database corruption cases.
