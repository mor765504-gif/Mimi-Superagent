# Mimi CLI installed memory foundation

Run from the checkout with Python 3.11+:

```sh
python -m deploy.mimi_cli install --root /absolute/synthetic-root --config /absolute/desired.json
python -m deploy.mimi_cli doctor --root /absolute/synthetic-root
python -m deploy.mimi_cli status --root /absolute/synthetic-root
python -m deploy.mimi_cli uninstall --root /absolute/synthetic-root --inventory /absolute/ownership.json
```

Desired config v1 is documented by `deploy/mimi.example.json`. JSON uses stdlib;
unknown desired fields, duplicate keys, literal credential fields, invalid grants
and ambiguous scope→selector assignments refuse. Credentials remain absolute
`{file,key}` references; the installer does not resolve them or copy credentials.
Google accounts separately reference nonsecret OAuth metadata
`{scopes,expires_at,revoked}`. Current metadata remains **unverified**, never OAuth
success. Missing, revoked, insufficient-scope and expired metadata are explicit
failures. Install and observation never extend expiry.

Install creates private directories, config projections, an application payload
and an inert user unit plan. Its source is the executing CLI's distribution root,
so a rerun from the installed CLI works without the checkout. It packages only:

- `core/assisthub_core` Python and SQL code, excluding tests/caches/hidden paths.
- Two required Core import assets: `travel/airport_timezones.json` and its
  `AIRPORT_DATA_LICENSE.txt`, copied unchanged.
- The three Python files of `adapters/capability_contracts`, required by the native
  memory provider; no adapter fixtures, accounts or other domain deployment code.
- Eight CLI module files declared by `payload.CLI_FILES`, excluding tests.
- Four unmodified native memory plugin files declared by `payload.PLUGIN_FILES`,
  in `app/deploy/hermes/plugins/mimi_memory` for the installed CLI and in the
  native profile's `plugins/mimi_memory` for actual Hermes discovery.

Core, capability and plugin bytes are copied verbatim; there are no source patches,
checkout symlinks, whole-repository copies, persona overlays, sessions, .env files,
real profiles or credential harvesting. The external pinned Hermes interpreter/
source is reused read-only, not copied into the payload. Other domain assets and
release packaging remain later gates; this is the installed memory foundation.

Owned projections:

- `config/desired.json`: validated desired config v1 snapshot.
- `config/hermes-projection.json`: owned profile/timezone/model fields and
  `memory.provider=mimi_memory`; unrelated fields, including nested model fields,
  survive. Credential pointers remain in this projection only.
- `config/core-memory.json`: exact `{memory_bindings}` envelope mapping each opaque
  selector to `{owner_ref,scope,read,write}`. Accepted Core main/serve reads it via
  `ASSISTHUB_CORE_MEMORY_CONFIG` before opening Store.
- `profiles/<profile>/mimi_memory.json`: host identity/home/read_scopes/write_scopes;
  unrelated host fields survive.
- `profiles/<profile>/mimi_memory_transport.json`: exact `{socket_path,selectors}`
  with scope→`{selector,read,write}`.
- `profiles/<profile>/config.yaml`: **JSON content**, a YAML subset consumed by the
  pinned native Hermes reader; owned timezone, model.provider/model.default and
  memory.provider. No YAML dependency or embedded credentials. Unrelated JSON
  fields survive. Existing non-JSON native YAML refuses before writes rather than
  being silently overwritten.
- `units/mimi-core.service`: inert user service plan using the installed Core
  module, payload PYTHONPATH, explicit public/host sockets and trusted mapping.

Complete selector tables and binding scope lists are installer-owned; removed
grants cannot linger. Exact-envelope files containing unowned fields refuse
rather than silently delete them. Every payload/config/unit write uses per-file
revision CAS, cooperating writer locks, fsync and same-directory temp+replace.
A revision change refuses; this is not a multi-file transaction. Partial failure
leaves `rollback-install.json`, a path/revision inventory, not a data recovery
manifest. An idempotent successful retry removes it. Lock sidecars remain private;
unchanged reruns do not rewrite payload/config/unit bytes or mtimes. Roots and
managed directories must be private; user symlink paths refuse. Darwin's system
`/tmp` alias alone is normalized to `/private/tmp`.

Install does not initialize/migrate a database, start Core/Hermes, invoke systemd,
call providers or send messages. Default effects are `planned`; `--executor fake`
explicitly simulates daemon reload and unit enable. `--fake-fail daemon-reload`
exercises the failure inventory. These effects never establish Linux acceptance.
Installing config selects the native backend; an actual native session still has
to load/initialize it against a running Core service. The local installed consumer
checks do that explicitly with synthetic HOME/HERMES_HOME, the pinned native
loader and the actual installed `python -m assisthub_core.server` subprocess.

To run the installed Core locally, use PYTHONPATH `<root>/app/core:<root>/app`,
set ASSISTHUB_DB_PATH=`<root>/data/core.sqlite3`, ASSISTHUB_BLOB_DIR=`<root>/data/blobs`,
ASSISTHUB_CORE_SOCKET=`<root>/run/core.sock`, ASSISTHUB_CORE_HOST_SOCKET=
`<root>/run/host.sock` and ASSISTHUB_CORE_MEMORY_CONFIG=`<root>/config/core-memory.json`,
then run `python -m assisthub_core.server`. Both sockets are explicit and separate.
Native Hermes uses HERMES_HOME=`<root>/profiles/<profile>` and the existing pinned
Hermes source/interpreter with `<root>/app/core:<root>/app` on its module path.
Keep HOME synthetic for these probes. No OS service installation is implied.

Doctor/status freshly read schema_meta, actual socket pings, mapping/config drift
and read-grant memory identity via get_memory_snapshot. They emit no memory facts,
credential content or remote error text. Core's host socket is owner-only; the
public socket can retain its owner/service-group access. Missing/stale sockets,
incompatible schema and invalid bindings remain degraded. Native config/plugin
presence is observed separately from an exercised native session. Existing
credentials/current metadata remain unverified; no OAuth/provider/Lark live
success. Write grants are not exercised by doctor. Linux service and global reader
rollout remain unsupported/unverified; status never reuses cached service health.
Output is JSON; exits: 0 prepared/healthy, 1 unknown/degraded, 2 operation/install
failure. `prepared` does not mean a service or native session is running.

A selector is routing, not permission. Accepted Core validates host mappings before
Store, resolves host identity/grants and refuses caller-supplied owner/scope.
Supported host/API/capability controls are the boundary. 0600 and common UID do not
isolate a hostile same-UID process. The installed local probes exercise native
remember/correct/forget, next-turn prompt refresh, stale CAS, missing/invalid
startup/profile mappings, read-only grants, public-socket and cross-scope denials;
fresh independent acceptance belongs to C1 after source freeze.

D09 remains reader-first: minimum reader 1.1 only for capability_outcome-bearing
responses; omission response1.0/source1.0/socketv1/capability/v1 unchanged. No writer
cutover, shared version bump or global release acceptance occurs here.

Domain manifests, public extraction, Linux/systemd, release update and recovery
remain deferred. D08 recovery needs writer-fenced snapshots, declared consumer
state and current-authority reconciliation/quarantine; existing expiries must not
be extended. Accepted D14 fc71bf7c fixes the existing locked Lark state.json format:
normal briefs[date] or date:targethash, brief_tests[chat_id], and
brief_last_success[chat_id] only after nonblank message_id and revision. Pending
records keep their original card/revision/chat/UUID, timezone-aware first_attempt_at
and retry_deadline, with 0 < deadline-first <= 1 hour. Missing/future/rollback timing
or now/last >= deadline refuses; retries change only outcome/at/receipt. Future
backup/restore must retain exact times and quarantine unknown pending, with no
startup resend or restore TTL extension. Missing legacy bodies remain
unknown/reconcile, never regenerated/resend. Prior-date unknown is retained and
does not block a new daily identity. Recovery can use this frozen format later;
this package does not implement it or change the consumer.
This package creates no generic persistence, restored-egress authority or receipt
replay. C1 owns reverts; never overwrite an older business database or remove user
data while reversing generated code/config projections.

## Inventory-bound uninstall

The module CLI removes only the receipt's owned local code/config/unit projections.
It preserves all business DB/blobs/materials/receipts/spool, external referenced
credentials, profile state and unrelated files by default. For JSON projections,
only exact captured owned leaves/objects are removed; unrelated fields, including
nested runtime settings, remain. Exact payload/unit bytes must match captured
SHA256 revisions. A changed owned field, unsafe/symlink path, active install/Core
writer or unresolved Core socket refuses. Unowned projection changes before the
operation are allowed; changes during preflight/effects are revision conflicts.
Directories and lock inodes remain; uninstall never recursively deletes the root.

An explicit host-trusted ownership inventory is required outside the install root.
The accepted installer saves only partial-failure inventory, not a successful
ownership receipt. The five-path uninstall package cannot change that installer.
From an independent trusted distribution matching the installed bytes, an
administrator can capture immediately after successful installation:

```python
import json
from pathlib import Path
from deploy.mimi_cli.config import load_config
from deploy.mimi_cli.uninstall import capture_inventory

root = Path('/absolute/synthetic-root')
receipt = capture_inventory(root, load_config('/absolute/desired.json'))
target = Path('/absolute/ownership.json')  # outside root; trusted private location
target.write_text(json.dumps(receipt), encoding='utf-8')
target.chmod(0o600)
```

Capture rejects edited/missing payload, mismatched owned projections, unresolved
partial installs and source inside the installed root. It records only generated
ownership, never unrelated runtime content or credential values. Do not backfill
old ownership by hashing possibly edited installed source. C1's follow-up hook must
capture/refresh the receipt at successful install/update; absence today is an
explicit refusal, not inferred authority. An installed CLI can consume the external
receipt and finishes its command before removing its own modules. Multi-file
removal is not transactional; a late failure requires operator review. A retained
projection already stripped of owned fields cannot be silently readopted/retried
with an old receipt.

Runtime effects are an explicit plan, or `--executor fake` calls the existing test
executor for stop/disable/remove of mimi-core.service and daemon reload. No
systemctl is invoked. Default local removal returns `effects=planned` and
`runtime_stop=not_executed`; fake returns simulated, never a Linux stop claim.
Actual absent sockets and the existing Core `data/core.sqlite3.lock` flock are
checked/held before removal. Only that known Core/install fence is established;
independent adapter writers and real Linux service readback remain later gates.
The Core lock may be created as empty fencing metadata when absent, and is kept.

`--wipe-data` requires a separate `--confirm-wipe-data` flag. Confirming without
requesting wipe also refuses. Synthetic confirmed wipe considers only data/,
materials/, receipts/ and spool/ inside root; it rejects symlinks/nonregular entries
and concurrent changes. It keeps lock files/inodes, directories, external consumers,
profile state and unrelated paths. This is a bounded local wipe, not a complete
domain data erasure or recovery policy. Default uninstall never scans or wipes
those data trees. Real external writer/OS service acceptance is still open.
