# Memory recovery contract — B03 + B04

B03 is a leaf implementation, not an independently mergeable release. B03 and
B04 form one integration unit. The fixed starting baseline is
`6c76c411d952a0bed7c3adf5e00d66accdb6f515`; the leaf reuses the previously
reviewed `300787cb28dc3f013a9c6b467a0acd9b8b0e6f91` implementation.

## Trusted host interface

`MemoryAuthorityPort(store, control_path=...)` binds an exact live Store,
connection, original writer mutex, and writer-lock lifetime. Only the trusted
host calls `establish_current(authority_id=..., authority_epoch=...)`.
Authority continuity lives outside the snapshot/restore target. Snapshot
manifests, caller arguments, and recovered files never establish authority.

`MemoryRecoveryGuard(store, authority=..., control_path=...)` keeps separate
external target control. `initialize_live()` is explicit provisioning for the
bound current writer. Missing, malformed, revoked, mismatched, or old-epoch
control fails closed. A service without a guard fails closed.

`scope_fence(store=..., owner_ref=..., scope=...)` issues an opaque,
thread-bound decision while holding the original writer boundary.
`assert_current(decision)` revalidates before publication. Writes additionally
require that the target is the exclusive authority writer. Read decisions bind
complete subject/event commitments and scope revision, including withdrawals.
`expected_scope_revision` is an optional scope CAS on the existing finite
Memory write operations; owner and scope remain server configuration.

`snapshot_fence(recovery_id=..., expected_epoch=..., mode=..., deadline=...)`
accepts `reject` or `drain`, quiesces under that same boundary, and issues an
opaque ticket. `snapshot_manifest(ticket)` returns only continuity metadata.
`begin_restore(recovery_id=..., snapshot_manifest=...)` quarantines the target
with a fresh store epoch; no restored value grants permission.
`reconcile(ticket)` compares every scope against complete current authority.
`activate(receipt)` accepts only the exact issued current-epoch receipt.
`authority.handoff(target_store, store_epoch=...)` first retires the prior writer
and promotes only an exactly reconciled target. `status()` reports blockers;
it does not repair or provision control.

## Integration and acceptance boundary

B04 owns service host/server construction and teardown, named context tools,
admin context access, and backup/restore boundaries. It must inject the guard
before exposing any socket and cover every supported current-context release
path. Startup must not silently convert restored or unknown data into current
authority. Public memory IPC remains denied; host selectors remain immutable
trusted configuration. No schema or protocol version changes are required.

The combined candidate must prove normal legal reads/writes over real AF_UNIX,
concurrent writer exclusion, recovery quarantine, withdrawal, old-epoch refusal,
and a legal successor. B03 direct-component and test-host-wired socket results
alone do not certify B04 or production. Rollback preserves data and all external
controls; never run guardless code against a recovered target.

## B04 trusted host lifecycle

B04 construction starts at `42d0b6aa3fb091e4596bf76d4232c2b5ed80838f`; the
B03 source/test baselines above remain historical evidence, not retested labels.

`CoreServer` validates continuity before constructing a Store, then binds
`MemoryAuthorityPort` and `MemoryRecoveryGuard` before constructing either socket.
It passes the same guard to `CoreServiceHost.memory` and `StudentAdminService`.
Server `ToolContext.memory` is a host-bound operation closure on that same
MemoryService; named Context operations never use `reader`/`command` as a
fallback. Standalone ToolContext and StudentAdminService instances without this
port/guard refuse Context access. Owner/scope stay in trusted host bindings.
Admin composite effects still use one Store transaction; failed later links
roll back Context too. If a write commits and publication proof subsequently
fails, its receipt retains the actual applied/reason fields and suppresses
unproved Context (`context` or `phase_context`, with `revision=None`).

Default external leaves are `<db>.memory-authority.json` and
`<db>.memory-control.json`. They are outside blob/package targets, regular
host-owned files, without symlink/hardlink aliases or group/other write access.
Unsafe parents/leaves, missing peers outside the recovery exception below, malformed/unknown control shapes, revoked
states and mismatched epochs refuse startup without rewriting data/control.
These checks protect the cooperating host boundary, not hostile same-UID code.

### Recovery-target availability (option B, 2026-10-19)

A valid target control in `QUARANTINED`, `RECONCILING`, or
`READY_TO_ACTIVATE` permits **Core** startup and both configured sockets. It
does not permit Memory activation. Every supported Memory read/write and named
Context read/write fails closed with `memory_recovery_quarantined`: Memory IPC
returns `SERVICE_UNAVAILABLE`, and named Context tools return structured
`status=unavailable` with that error, never an empty successful result. Public
Memory IPC retains its host-channel restriction. Admin Context accesses use the
same closed guard. Ping includes Memory status; source-health/system-overview
outputs include the blocker in coverage gaps. Other domains remain available.

This exception requires the exact target store binding, nonempty recovery ID
and store epoch, and a recognized recovery-control shape. A four-field initial
restore marker legitimately has no authority peer yet. An explicitly selected
authority must exist; any existing authority must retain its valid shape and
target binding, and any authority identity in the control must match it.
`READY_TO_ACTIVATE` requires that matching identity. Missing target control,
illegal states/shapes, unsafe paths, authority mismatch and schema rejection
still refuse startup. Recovery startup requires the current schema and never
migrates or converts the database journal mode.

The recovery host neither adopts nor rewrites the DB, marker or authority at
startup, Memory/Context requests, or shutdown. Its guard remains closed for the
entire instance lifetime, even if control files change. Only completion of the
trusted restore/reconcile/exclusive-handoff/activate sequence followed by a
legal successor startup can serve current Memory. The adoption environment flag
does not lift this quarantine. Other-domain writes retain their normal Store
semantics; they are not permission to write Memory/Context or control files.

A new database is provisioned automatically. Restart reuses the existing identity
and store epoch; it does not rewrite controls. For an **original, trusted**
existing database with neither control leaf, the executable host adoption route
is `ASSISTHUB_MEMORY_ADOPT_CURRENT=1`. This is an operator assertion of currentness,
not a restore repair flag. It never replaces one missing/corrupt peer, a
quarantine marker, revoked control, or stale continuity. Remove the flag after
adoption. Stop revokes the exact writer lifetime before draining sockets; old
service/decision references cannot revive when the database is reopened.

The school runtime (`adapters.secretary_school.core_runtime`) constructs this
same `CoreServer`; it has no separate legacy exemption. For rollout of an
original school database created before these controls existed:

1. Stop the prior runtime and keep the database/blobs offline. Verify these are
   the original trusted current bytes, not a restored copy, and neither control
   leaf exists. Preserve the database/blobs and any existing external controls.
2. Set `ASSISTHUB_MEMORY_ADOPT_CURRENT=1` in the trusted runtime process
   environment for its first startup. Keep the existing school configuration;
   adoption is not a caller argument, grant, or provider environment-file value.
3. Verify startup succeeds and both host-owned control leaves exist with matching
   authority/store bindings and READY state. Stop, remove the flag from the
   process environment, then restart and verify continuity without adoption.

An existing school DB without controls otherwise refuses construction with
`memory_trusted_adoption_required`; the CLI wraps setup errors as exit 78
`runtime_setup_unavailable`. A genuinely absent database is provisioned by the
host without the flag. A missing peer outside the recovery exception, or invalid continuity must
be investigated through the recovery contract, never by deleting controls or
using adoption to bypass them. No deployment was performed for this change.

For a legitimately reconciled/handoff-activated successor at a different DB
path, retain the **original external authority file**. The trusted Python
constructor accepts `memory_authority_path=...`; the executable accepts the
absolute `ASSISTHUB_MEMORY_AUTHORITY_PATH`. The successor's target control stays
its own default sibling. These paths do not come from operation JSON or a
manifest. Active Memory startup still requires matching READY control and authority binding;
this option does not activate/quarantine-repair a target. Handoff rewrites the
original external authority's store binding only after retiring the old writer,
so the old source cannot restart as current.

## Backup and B14 handoff

`backup.snapshot` automatically finds the actual in-process host guard and holds
its `snapshot_fence` across database/blob copying and publication proof. A trusted
caller may pass `recovery_guard=...`; source database/blob bindings are checked.
It refuses existing controls (including symlink leaves) located in the
destination, including custom guard authority/control paths. A temporary offline
seed under the destination with neither control leaf is allowed; no control
is copied into the package. A directly named
controlled database with no bound guard refuses this snapshot entry point.
An inode alias of an in-process live source is also refused, never downgraded to
the offline API. B14's separate inactive-runtime/exclusive-lock seed-view offline
backup path remains a lower-level offline consumer,
not a cross-process live guard port. Uncontrolled lower-level offline snapshots
remain supported. Do not remove B14's offline runtime/lock checks.

The package is still exactly `{core.db, manifest.json, blobs}` and the manifest
still has exactly `{contract_version, schema_version, created_at, blobs,
row_counts}`. No Memory metadata is added. Snapshot output uses standalone
journal mode; restore reads the immutable package without creating WAL/SHM files.
A snapshot exception never certifies a package; failed/partial output must not be
promoted by its mere presence. The actual B14 `_inspect` consumer is exercised by
a host-snapshot compatibility test; this is not CLI restore/activation wiring.

Before publishing restored SQLite data, `backup.restore` exclusively publishes
and fsyncs this **target DB sibling**, never a package member:

- Filename: `<target_db_path>.memory-control.json` (append the suffix to the full
  database filename, e.g. `core.db.memory-control.json`).
- JSON exact initial shape: `{"store_id":"<absolute resolved target DB path>",
  "store_epoch":"<fresh uuid4 hex>","recovery_id":"<fresh uuid4 hex>",
  "state":"QUARANTINED"}`. Both identifiers are host-generated, not manifest
  permissions. The file is owned by the restoring UID with mode `0600`.
- Publication order: verify staged DB/blobs → exclusive marker link → marker
  directory fsync → exclusive DB link → DB directory fsync. Existing database,
  blob target, authority/control leaf, or concurrent marker is never overwritten.
- Failure before marker publication cleans only this attempt's staging/blob
  files. Once published, the marker is retained even if directory fsync or DB
  publication fails. Thus a crash may leave a marker with no database, or a
  database with its quarantine marker; neither permits adoption or active Memory.
  A valid published target may start Core with Memory/Context fail-closed as above.
  A DB already published remains a successful restore if later fsync/staging
  cleanup fails; success means restored bytes, **not** current/live Memory.
- B14 inventory/uninstall/rollback must recognize the sibling as control owned
  by this restore, preserve it with any published target, and never delete a
  concurrent/pre-existing marker. Cleanup of a failed attempt's retained marker
  requires exclusive offline ownership, proof that no DB was published and
  identity/inode verification. Blind retry or recursive cleanup is unsafe.
- Only a trusted host's `begin_restore` ticket, complete current-authority
  reconciliation, exclusive `authority.handoff`, then exact issued receipt
  `activate` can make the restored target writable/current. Preserve withdrawal
  tombstones and all external controls. B14 has not yet adopted these ownership,
  cleanup or activation responsibilities merely because the package passes its
  existing inspector. In particular, `restore_core_lark_isolated` currently
  relinks the staged DB into a second final root. B14 must publish/fsync a
  quarantine sibling bound to that FINAL database path **before** that relink
  (or restore directly to the final path). Its stage ownership list also omits
  the new sibling: cleanup leaves the stage marker behind and reports
  `cleanup_required`. Moving only SQLite/blobs drops the
  marker and would permit a trusted-adoption flag to misclassify those bytes.
  Inventory both stage/final controls with separate ownership; do not simply
  copy a marker whose `store_id` still names the stage. This consumer gap is
  outside B04's allowed writes and blocks claiming end-to-end CLI protection.

B04's real AF_UNIX/CLI acceptance must be rerun where socket bind is permitted.
Socket construction doubles in `test_memory_host.py` prove host ordering and
actual Store/guard/tool/admin/backup integration only, not transport acceptance.
Rollback reverts code through integration authority, preserves data and external
controls, and leaves restored Memory quarantined until a legal successor. Never run guardless release
code against restored data.
