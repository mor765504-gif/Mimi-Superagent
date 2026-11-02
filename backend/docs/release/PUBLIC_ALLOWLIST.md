# Finite payload extraction

This gate extracts the accepted installer distribution, not a public repository
or a complete release. The source authority is the tool distribution's literal
`deploy/mimi_cli/payload.py` declarations: `DISTRIBUTION_FILES`, `CLI_FILES`, and
`PLUGIN_FILES`. Source input cannot expand this finite set. No private manifest,
user profile, credential, persona, deployment evidence or whole source tree is
an extraction input.

The current set contains 194 unique source files: 179 distribution entries,
11 CLI modules and four native memory plugin entries. Distribution entries include
the finite Core Python/SQL sources, required airport data/license, Student and
Gateway Python modules, selected adapter dependencies, ten Moodle Gateway Node
sources, and existing dependency declarations/lock. Exact membership lives in the
accepted compiler rather than a second independently maintained path list.

Paths retain their distribution-relative layout (`core/assisthub_core`,
`deploy/mimi_cli`, `deploy/hermes/plugins/mimi_memory`, and the other explicitly
declared directories). The installer generates four additional plugin copies
under a new profile; extraction never reads an existing profile. Tests, this gate,
documentation, private overlays, credentials, external Hermes and `node_modules`
are not shipped by this extraction.

```sh
python .github/scripts/check_public_extract.py \
  --source /absolute/trusted-distribution \
  --destination /absolute/new-artifact --profile synthetic
```

Every declared source leaf and ancestor is preflighted before payload reads.
Symlinks, nonregular/missing files, traversal, source/destination overlap and an
existing destination refuse. Bytes are copied unchanged into private unpublished
staging, scanned and revision-checked before publication. Only that owned staging
is removed on failure; existing destinations are preserved. Host-trusted source
and cooperating writers are assumed, not isolation against hostile same-UID code.

The bounded artifact scan rejects missing/extra entries, symlinks and private
overlay names. Content rules detect private-key headers, supported token formats,
literal long credential assignments and developer-home paths. Reports identify
only file and reason, never a matched credential. These finite rules are not a
proof that arbitrary private information is absent. Accepted content that fails
them requires an owner decision; the tool does not redact or exempt it.

## Explicit offline installed CLI gate

```sh
python .github/scripts/check_public_extract.py \
  --source /absolute/trusted-distribution \
  --destination /absolute/new-artifact --profile synthetic \
  --cli-gate --work-root /absolute/new-private-work \
  --python /absolute/declared-python
```

Python 3.11+ and declared import prerequisites are TEST/HOST supplied. The existing
Student requirement declaration is included unchanged; the acceptance host supplies
`pypdf==6.14.2`, `markitdown==0.1.8`, and `httpx==0.28.1`. Nothing is installed or
downloaded by this tool. Optional `--node-bin` names an explicit host executable;
Node is unnecessary for the offline CLI gate. Native Gateway use separately needs
the accepted Node 22 runtime and lock-bound npm dependencies; the installer does
not provision or own those dependencies. External Hermes remains a separate host
prerequisite and acceptance gate.

The CLI gate runs outside the checkout with a new empty synthetic HOME and explicit
PYTHONPATH. It checks extracted and installed module origins, installs using the
existing compiler, and requires truthful degraded doctor/status with absent
credentials, database and sockets. It then seeds and closes an actual installed
Core SQLite/blob writer, backs up under the existing installer/Core fences,
verifies, restores exclusively to an isolated offline target and reads back the
row/blob. A second restore must protect the existing target. Installed owned code
and receipt stay unchanged before uninstall. Default uninstall retains DB/blobs,
materials, receipts, spool, unrelated runtime fields and an unowned host dependency
fixture. Child commands, outputs and numeric exits remain in the private work root.

Exit zero denotes only `finite_payload_extract` or `finite_payload_offline_cli`.
Every result keeps `full_ready=false`, `runtime_activated=false` and activation
blocked. No service, socket, provider, session, replay, network or privileged effect
starts. Missing credentials never become healthy. Full D08/domain recovery,
current authority/effect quarantine, actual UID isolation, native Hermes/Student
activation, OAuth, Linux/systemd, public publication and full RC remain open.
