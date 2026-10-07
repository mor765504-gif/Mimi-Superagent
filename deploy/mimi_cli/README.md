# Mimi CLI foundation

Run from the repository checkout with Python 3.11+:

```sh
python -m deploy.mimi_cli install --root /absolute/synthetic-root --config /absolute/desired.json
python -m deploy.mimi_cli doctor --root /absolute/synthetic-root
python -m deploy.mimi_cli status --root /absolute/synthetic-root
```

`deploy/mimi.example.json` documents desired config v1. JSON uses only stdlib;
unknown desired keys, duplicate keys, literal credential fields, invalid scopes
and ambiguous scope→selector assignments refuse. Credentials are absolute
`{file,key}` references; no credentials are embedded or resolved. Google accounts
reference nonsecret OAuth metadata `{scopes,expires_at,revoked}` separately from
credentials. Current metadata only means **unverified**, never OAuth success.
Missing, revoked, insufficient scopes and expired metadata are distinct failures.
The installer neither reads nor rewrites expiry metadata.

Install creates private directories, five JSON projections and an inert user
service unit plan under the supplied root. It does not initialize/migrate a DB,
provision application code, activate Hermes, install a unit into systemd, start
services, call providers or send messages. Default effects are `planned`.
`--executor fake` explicitly simulates only daemon reload and unit enable;
`--fake-fail daemon-reload` exercises the partial-install inventory. Fake effects
never establish Linux acceptance. A partial failure leaves `rollback-install.json`
with changed paths/revisions and failed effect; it is not a data recovery manifest.
An idempotent successful retry removes that inventory.

Owned files:

- `config/desired.json`: validated snapshot of desired config v1.
- `config/hermes-projection.json`: owned profile/timezone/model fields and
  `memory.provider=mimi_memory`; unrelated fields, including nested model fields,
  survive. This JSON is a projection input, not an activated native config.yaml.
- `config/core-memory.json`: exact `{memory_bindings}` envelope mapping each
  selector to `{owner_ref,scope,read,write}`. The service plan references it using
  `ASSISTHUB_CORE_MEMORY_CONFIG`.
- `profiles/<profile>/mimi_memory.json`: native host binding, exact configured
  identity/home/read_scopes/write_scopes; unrelated host fields survive.
- `profiles/<profile>/mimi_memory_transport.json`: exact
  `{socket_path,selectors}` with scope→`{selector,read,write}`.
- `units/mimi-core.service`: planned user unit referencing `app/core` under the
  install root; payload and activation remain later gates.

The complete selector tables are installer-owned and replaced together with the
binding scope lists, so removed grants cannot linger. Existing unrelated fields
in files whose runtime contract demands an exact envelope cause refusal rather
than silent deletion. Each projection uses a revision-CAS check, cooperating
writer lock, fsync and same-directory temp+atomic replace. A file revision change
refuses the update. This is per-file atomicity, not a multi-file transaction;
partial install inventory records the changes. Locks have persistent private
sidecar files; unchanged reruns do not rewrite projections or unit plans. Root
and managed directories must be private; symlink roots/ancestors/files refuse.
Darwin's system `/tmp` alias alone is normalized to `/private/tmp`.

Doctor/status make fresh read-only schema_meta and real socket ping observations,
validate installed projections and host/profile mapping alignment, and exercise
only read grants using get_memory_snapshot. They emit no memory content or
credential values. Core's host socket must be owner-only; its public socket may
use its existing owner/service-group access. A stale socket or absent mapping is
unavailable, not healthy. Write-only grants remain unverified. Referenced
credentials are checked for existence only, never opened. Linux service/native
activation/reader rollout remain explicitly unverified or unsupported until their
later gates. Output is JSON; exits: 0 prepared/healthy, 1 unknown/degraded,
2 invalid operation or install failure. `prepared` is construction, not activation.

I0 must wire main/serve→CoreServer(memory_bindings=...) using the strict validator
before Store opens. Configured missing/empty/invalid mappings must refuse, with
no fallback to model identity or credential authority. A selector grants nothing
on its own. Host files must be protected from model writes; same UID/0600 by
itself is not process authority separation. The local socket tests use the
existing constructor and do not prove installed main/native Hermes integration.
C1 owns the final installed native Hermes→host socket→Core and Linux gates.

D09 rollout is reader-first: readers supporting optional response 1.1 precede
outcome-emitting adapters; minimum reader 1.1 applies only when capability_outcome
is present. Omission remains response 1.0; source 1.0, socket v1 and capability/v1
are unchanged. No shared version bump or writer cutover occurs here.

Update, recovery, uninstall and domain capability manifests are deferred. Future
D08 recovery must use writer-fenced snapshots and declared domain manifests,
preserve original 24h/60min expiry, and quarantine/reconcile unknown effects
before activation. This foundation creates no generic persistence, automatic
receipt replay or restored-egress authority. Reverse this package by removing its
owned source files through C1; do not remove or overwrite user business data.
