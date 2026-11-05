# Operations guide

**English** · [简体中文](OPERATIONS.zh-CN.md) · [Overview](guide/OVERVIEW.en.md)

> Candidate only. [Evidence and known limitations](PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制): final combined source and package are not yet frozen or accepted. Commands below describe the current preparation tools, not an available download or a production deployment.

Mimi owns startup of its pinned Hermes kernel, Core and local workspace; a separate Hermes service or host factory is not required. The primary path below is the Mac arm64 preparation package. Use maintenance commands only when needed; no permanent maintenance process is installed.

## macOS Mimi preparation

Use `mac/release.py` as the common entry point. The current preparation targets macOS arm64; final hardware and OS compatibility remain unaccepted. Preparing from source requires Apple developer command-line tools providing `xcrun swiftc` and `codesign`; the reviewed source export must contain no Git metadata. A package contains the paired source, app, setup scripts and a build manifest; the Python runtime and pinned kernel are installed separately. A shell-only app or ZIP is not a complete installation. The final build must use the reviewed, sanitized export, not a private preparation copy.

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

### First configuration, login and use

Open the installed `Mimi.app`. On first launch, enter a provider (`openai`, `openrouter`, `anthropic`, `deepseek` or `google`), its model, API key and an **existing** workspace directory in the setup dialog. Save to start Mimi. The app uses its private local identity to log in to its loopback workspace; no browser developer tools or manual token are needed. If disconnected, use **Start Mimi** and **View > Reconnect**. In the workspace start a conversation, attach or select materials as appropriate, and inspect task progress, approval requests, results and receipts. Approval itself does not prove an external action completed. See the [product guide](guide/OVERVIEW.en.md) and [current acceptance](PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制).

Use **Configure Mimi** to change settings; leaving the key blank preserves it. Choose **Restart Mimi** to apply changes; active tasks may be interrupted. Setup needs network access for dependencies; the pinned kernel also needs network access unless the supported local archive option is supplied; provider calls, search and other online services need their respective network and credentials. Offline operation does not establish model or online feature availability. Selected material may be sent to configured services; zero-access inference is not established.

### Troubleshooting

- Setup incomplete: check the selected Python 3.11–3.13, pip, network and package verification; inspect the private log through the app's **Logs** menu. Preserve a partial home before retrying in a fresh directory.
- Configuration rejected: select a listed provider, enter its actual model and key, and choose an existing workspace directory. A saved configuration takes effect after restart.
- Workspace disconnected or login fails: use **Start Mimi**, then **View > Reconnect**; run `diagnose` below and inspect logs. Do not remove ownership markers or sockets to force recovery.
- Missing tool or unavailable feature: check **Tools**, configure the corresponding executable below, restart and check the feature's own result. A ready service or a successful tool probe does not prove a provider or external action succeeded.
- Restore rejected: stop the owned service, verify the archive and use its original home; cross-home migration is not supported. Preserve existing state and logs for diagnosis.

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
