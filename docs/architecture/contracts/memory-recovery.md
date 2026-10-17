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
