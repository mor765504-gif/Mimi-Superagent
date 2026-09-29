# P6 local release boundary

`SkillReleaseService` runs **inside the existing Core writer process**, using its
Store connection and lock. Store now applies `schema_v13.sql` in the normal
v1–v14 migration chain. The `skills_release` operation runs only on the optional
owner-only `ASSISTHUB_CORE_HOST_SOCKET`; the worker socket rejects it.
`CoreServer(release_factory=...)` supplies the verified record/scenario/confirmation/
publisher dependencies. Without this factory the route fails closed with
`SERVICE_UNAVAILABLE`; no runtime publisher or fixture is silently installed.

Host sequence: `save` (P5 records + three trusted scenario observations), `stage`,
`approve` (authenticated user confirmation bound to payload, provenance and validation digests),
`execute` (persist intent, publish outside transaction, persist observed receipt).
`stage(..., operation='revoke')` requires separate explicit approval and restores
the previous approved, nonwithdrawn, nonrevoked-source version, or removes current.
Use a new `request_generation` to request approval again after failure/expiry/cancel.
Versions, approval records and append-only execution receipts are retained.

The default action executor intentionally refuses this new type: its interface
runs inside a transaction. Call the service through the **host-only**
`CoreClient(host_socket).skills_release(...)` route. Generic `approve_action` alone cannot authorize this executor. Never expose
`ConfirmationPort.verify`, scenario observation submission, or publisher methods
as model-callable tools. The host supplies authenticated confirmation events; the
model supplies neither identity nor confirmation credentials. Show readable skill,
version and target summaries to the user, not internal action/material handles.

## Integration ports

- `skills.ExecutionPort`: synchronous injectable local P2 seam, `skill_draft` only;
  statuses `ok/partial/unknown/failed`, evidence and nullable usage references.
  P2 must map its statuses and use the user-selected OpenRouter runtime. This
  package imports no `adapters.intelligence` and calls no API or public search.
- `ReadingRecordsPort`: P5 verified record IDs, active grants and source revisions.
  Rechecked before execution. P5 calls `revoke_source` on revocation.
- `ScenarioPort`: actual trusted harness observations (`trigger/skip/stop`) plus
  evidence for positive/negative/missing-capability fixtures. Model opinions do
  not constitute observations. The package supplies fixture ports, not a model
  behavioral validator or automatic approval.
- `ConfirmationPort`: trusted user-confirmation verifier, fail closed by host.
- `LocalPublisher` + `DiscoveryPort`: a narrow filesystem writer and target
  Hermes reload/list/view port. Default is no runtime wiring; tests observe actual
  temporary artifacts through a fake discovery implementation.
- `discovery_status`: host must consult this guard before loading a release.
  `unknown` and `needs_review` must suppress use until resolved. Source revocation
  preserves historical success receipts and creates separate review records.

## Filesystem and failure contract

Provision a dedicated publisher OS identity, and a different unprivileged school
identity. Root/ancestors must not be owned or writable by school; no symlinked
ancestors, group/other write or permissive ACLs. Host provisioning must exclude
ACL grants (the local guard checks POSIX ownership/modes). School has no publisher
RPC or write tool. Read-only Hermes discovery does not itself enforce permissions.
The local tests check rejection of shared UID, unsafe directory modes and symlink
escape; **no actual school OS account or Hermes runtime was provisioned/tested**.

Artifacts are immutable version directories containing SKILL.md, manifest.json,
provenance.json and references/. Stage and fsync each version, rename it, set it
read-only, then atomically replace the per-target current symlink. Multi-profile
switching is not a filesystem transaction: any uncertain/partial switch yields
`unknown` and keeps target locks. Repeated execute returns the durable receipt;
`recover` performs readback only, never repeats writes. All service instances share
a Core-process executor mutex; recovery refuses while any publisher is still active.
The Store writer lock excludes an old Core process after restart. Publisher calls
must be synchronous and must not leave a background writer after returning.
Recovery to success requires
all actual target versions/hashes to match. Mixed results require trusted operator
reconciliation; there is no automatic retry/rollback of an uncertain side effect.

Legacy `cancel_action` does not understand in-flight P6 execution. Host routing
must allow cancellation only before execution claim, and direct subsequent users
to receipt/recovery or a new approved revoke. P6 receipts survive such legacy
cancellation, but existing generic UI can temporarily show a misleading expired
state. Fixing that route requires files outside this package and remains an
integration gate, not a claimed runtime acceptance.

Code rollback: revert the P6 commit and disable its future host route. Do not drop
its tables, remove versions or delete receipts. Artifact rollback uses an approved
revoke. This package provides no SSH, deployment, credential or skill_manage path.
