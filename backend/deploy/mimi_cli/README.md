# Mimi CLI entries

This component has two entry families with different configuration formats and
ownership. Current integration, acceptance and deployment status lives only in
[root NEXT](../../docs/program/NEXT.md). Source availability and local fixture
checks do not establish final real-provider, native UI or production acceptance.

## Headless backend operation port (first isolated slice)

This local operator CLI is not a new scheduler, generic host-op tunnel, or UI
backend. It invokes only **currently authorized, reviewed Core named tools**
through the existing native Core socket and binding. The wider backend
capability inventory remains separate from this first callable subset.

```sh
# Source inventory only; does not assert runtime availability
python -m deploy.mimi_cli backend catalog

# The state root belongs to a RUNNING private Mimi ProductRuntime
python -m deploy.mimi_cli backend list --state-root "$STATE_ROOT"

# Exact named call, preserving Core authority, effects and result envelope
python -m deploy.mimi_cli backend call get_tasks --state-root "$STATE_ROOT"
printf '%s\n' '{"title":"Example task"}' |
  python -m deploy.mimi_cli backend call record_task \
    --state-root "$STATE_ROOT" --args-file -
```

This command family uses the existing `authority/native-binding.json` from
`ProductRuntime` and requires a locally owner-owned private state directory,
authority directory, and binding file. Its binding is a bearer capability:
never give it to browser input or a model-controlled process. `list` rechecks
the host's current tool-authority catalogue; Core separately revalidates each
`call`. `catalog` marks host-only UI26/enterprise and native session/execution
families as **not exposed**, not as absent or accepted.

Output is a JSON envelope. Exit 0 means an accepted/empty Core tool result,
1 means unknown/unavailable business outcome, 2 is an explicit local refusal,
3 means the runtime could not be reached. A successful source inventory or
synthetic unit test is not a live Core, installed, provider, or product receipt.
For ownership, remaining work and the CLI-before-UI acceptance graph, read
[the CLI-first plan](../../docs/plans/2026-11-18-mimi-backend-cli-first.md).

## Mimi-owned product setup and runtime

Use the product runtime's Python environment with the paired backend and frontend
available. From a source checkout, put the repository root, `core/` and `frontend/`
on `PYTHONPATH`; a release may instead map the backend under `backend/`.
The runtime requires the pinned kernel's dependencies as well as the product's
requirements. The harness does not create a Python environment or install them.

```sh
python -m deploy.mimi_cli.mimi_harness setup --state-root "$STATE_ROOT" --frontend-root "$FRONTEND_ROOT" --config "$PRODUCT_CONFIG"
python -m deploy.mimi_cli.mimi_harness status --state-root "$STATE_ROOT" --frontend-root "$FRONTEND_ROOT" --config "$PRODUCT_CONFIG"
python -m deploy.mimi_cli.mimi_harness start --state-root "$STATE_ROOT" --frontend-root "$FRONTEND_ROOT" --config "$PRODUCT_CONFIG" --port 18260
```

Set those variables to absolute paths: a private owned state directory, the paired
frontend containing `server/app.py`, and the private product JSON configuration.
This product JSON is not the foundation CLI's desired-config schema.
`setup` verifies the official pinned kernel archive digest, prepares isolated
kernel/tools, generates private local authority files and writes the initial
product configuration. Optional `--kernel-source "$KERNEL_SOURCE"` additionally
checks extracted bytes against the pinned source. Existing config/kernel/authority
destinations refuse; setup is not an upgrade or repair command.

New product configurations select the existing official DeepSeek route and
`deepseek-flash`, with `default` and `ai-daily` profiles. Credentials and workspace
are completed through the local setup page. Newly generated configurations enable
the adopted GenUI v1.1 entry:

```json
{
  "genui_flags": {
    "incremental_rendering": true,
    "local_streaming_interaction": true,
    "motion": true
  }
}
```

Onboarding retains these fields. Ordinary `start` forwards the saved values through
ProductRuntime to the frontend's `/api/context`; it does not rewrite old product
configurations to enable them. Existing explicit false values remain disabled.
Legacy missing keys remain false, and only literal JSON `true` enables a flag.
The local streaming interaction also requires incremental rendering and its
runtime capability prerequisites; reduced-motion preference takes priority over
motion animation. These flags do not alter payload protocols or grant authority.

`start` serves the local setup page until provider configuration is complete,
then a relaunch starts the owned Core/native-kernel/UI composition. Use the private
local-password file shown by the entry to sign in. `status` observes setup and
configuration presence; its `runtime_ready=false` is deliberate and is not a live
runtime health verdict. Runtime readiness requires successful startup and practical
checks. Core retains canonical database authority; profiles, provider credentials
and local authority files remain private runtime state.

Existing installations move to the official route only through explicit migration:

```sh
python -m deploy.mimi_cli.mimi_harness migrate-official --state-root "$STATE_ROOT" --config "$PRODUCT_CONFIG" --credential-file "$OFFICIAL_CREDENTIAL_FILE" --expected-provider "$CURRENT_PROVIDER" --expected-model "$CURRENT_MODEL" --profiles default ai-daily
```

Migration checks the expected current provider/model, retains private recovery
copies and projects only the selected supported profiles. Supported BYOK choices
remain available; startup does not silently migrate them. A failed projection can
leave durable migration intent and recovery files for explicit reconciliation or
rollback. Keep the prior config, credential references and profile backups until
that reconciliation completes; do not infer provider success from configuration.
Neither this command nor setup is a full-product backup, restore or uninstall.

## Installed foundation CLI

Run from a trusted checkout or its installed distribution with Python 3.11+:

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
so a rerun from the installed CLI works without the checkout. Exact payload
allowlists and config-selected domain assets are defined in `payload.py`; the
foundation includes:

- `core/assisthub_core` Python and SQL code, excluding tests/caches/hidden paths.
- Two required Core import assets: `travel/airport_timezones.json` and its
  `AIRPORT_DATA_LICENSE.txt`, copied unchanged.
- The declared Python files of `adapters/capability_contracts`, required by the native
  memory provider; no adapter fixtures, accounts or other domain deployment code.
- CLI module files declared by `payload.CLI_FILES`, excluding tests.
- Unmodified native memory plugin files declared by `payload.PLUGIN_FILES`,
  in `app/deploy/hermes/plugins/mimi_memory` for the installed CLI and in the
  native profile's `plugins/mimi_memory` for actual Hermes discovery.

Core, capability and plugin bytes are copied verbatim; there are no source patches,
checkout symlinks, whole-repository copies, persona overlays, sessions, .env files,
real profiles or credential harvesting. The external pinned Hermes interpreter/
source is reused read-only, not copied into the payload. Config-selected domain
payloads retain their own supported contracts; their
presence alone does not prove runtime acceptance. Release packaging and native
product entry acceptance remain separate from foundation installation.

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
fresh independent acceptance belongs to root on the fixed final candidate.

D09 remains reader-first: minimum reader 1.1 only for capability_outcome-bearing
responses; omission response1.0/source1.0/socketv1/capability/v1 unchanged. No writer
cutover, shared version bump or global release acceptance occurs here.

The foundation also exposes `update`, `backup` and `restore`; consult their
`--help` for required scope arguments. Update uses a backup directory and bounded
health/readback contracts; `--synthetic-core` is an explicit local test scope.
Offline `backup --core-only` / `restore --core-only --offline` and `--core-lark`
cover their declared bytes and consumers, not a running full-product recovery.
Full operations remain gated by capability checks; unavailable consumers or
activation must remain blocked/unverified. Do not treat an offline restore as
permission to activate or resend. Linux/systemd and real external-writer
acceptance remain separate. Recovery needs writer-fenced snapshots, declared consumer
state and current-authority reconciliation/quarantine; existing expiries must not
be extended. Accepted D14 fc71bf7c fixes the existing locked Lark state.json format:
normal briefs[date] or date:targethash, brief_tests[chat_id], and
brief_last_success[chat_id] only after nonblank message_id and revision. Pending
records keep their original card/revision/chat/UUID, timezone-aware first_attempt_at
and retry_deadline, with 0 < deadline-first <= 1 hour. Missing/future/rollback timing
or now/last >= deadline refuses; retries change only outcome/at/receipt.
Backup/restore must retain exact times and quarantine unknown pending, with no
startup resend or restore TTL extension. Missing legacy bodies remain
unknown/reconcile, never regenerated/resend. Prior-date unknown is retained and
does not block a new daily identity. The bounded Core+Lark recovery entry uses
its declared reconciliation/quarantine scope; it does not change that consumer
format or authorize old-effect replay.
This package creates no generic persistence, restored-egress authority or receipt
replay. Root owns reverts; never overwrite an older business database or remove user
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

A host-trusted ownership inventory is required outside the install root.
Successful install publishes the sibling `<root-name>.ownership.json` receipt;
successful update refreshes it only after its verification gates. Pass that
sibling explicitly with uninstall `--inventory`; omission refuses. Publication verifies
applied projections and revisions under the install fence. Partial-failure
`rollback-install.json` is a separate failure journal, not successful ownership or
a data recovery manifest. Keep both kinds of evidence for reconciliation.

The installer revalidates prior authenticated ownership rather than blessing
possibly edited installed bytes. Receipt conflicts, missing trusted ownership or
unresolved partial installs require explicit reconciliation; do not backfill old
ownership by hashing possibly edited source. Capture rejects edited/missing
payload, mismatched owned projections, unresolved partial installs and source
inside the installed root. It records generated ownership, never unrelated
runtime content or credential values. An installed CLI can consume the external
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
