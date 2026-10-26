# Development-side parallel control

This package exposes P1–P7 without enabling autonomous dispatch, succession,
integration or effects. It stores engineering state separately from product data.
No import starts a service or calls a model. `config.example.json` is the host
adapter configuration template; it contains no credentials or runnable actions.
The host adapter consumes that template and explicitly supplies bindings. The CLI
requires `--state-root`; it never infers a private directory from the working tree.

From the repository root, using Python 3.11 or later:

```sh
python -m engineering.parallel_control.cli --state-root /PRIVATE/ABSOLUTE/PATH status
python -m engineering.parallel_control.cli --state-root /PRIVATE/ABSOLUTE/PATH capabilities
python -m engineering.parallel_control.cli --state-root /PRIVATE/ABSOLUTE/PATH rollback
python -m engineering.parallel_control.cli --state-root /PRIVATE/ABSOLUTE/PATH controlled-run --descriptor approved-operation.json
deploy/gha/controlled-run.sh /PRIVATE/ABSOLUTE/PATH approved-operation.json
```

`status` without a host binding returns `OBSERVE_ONLY`, all features off, and
`state=unbound`. It does not create a database or state directory. Bound status
uses the host client's named `snapshot` query and returns only revision, epoch and
counts. It omits tokens, configuration, task text, operation identities and raw
output references. `capabilities` is a static inventory and does not load host code.
Denied commands return nonzero and omit private exception details.

## Explicit task routing

The controller chooses `model_id`, `effort`, and `service_tier` for each task,
including review, acceptance and succession. `codex_binding()` requires all three
plus an explicit `sandbox` (`read-only` or `workspace-write`). There is no model
allowlist, fixed effort/tier, or model-name-to-permission mapping. Missing,
malformed, or mismatched binding fields fail before process launch; the binding
never chooses a fallback model or account. Host code must supply every field when
upgrading an existing Codex caller. Synthetic test bindings keep their existing
non-model behavior and may omit the new fields.

The factory passes the chosen model through `--model`, and the chosen effort and
tier as separate `-c model_reasoning_effort=...` and `-c service_tier=...` string
values. The complete argv must match the immutable binding. Existing configured
provider/account routing and the explicit environment allowlist remain intact.
The [Codex configuration reference](https://developers.openai.com/codex/config-reference)
defines effort and tier as model/client-dependent strings; validate actual host
support before a live run. A constructed argv proves requested settings only.
Trusted runtime observation is separate; absent observed values remain UNKNOWN.

Acceptance may use any explicitly chosen supported model. If test artifacts need
a writable workspace, pass `acceptance_source` outside that workspace together
with `sandbox='workspace-write'`; the source/workspace separation and exclusions
for ambient temporary write roots remain enforced by this binding contract.

Existing persisted Codex bindings without explicit tier/sandbox must be
reconciled through their original host before upgrading that host's active runs.
Do not edit an in-flight manifest, fabricate a missing selection or replay an
UNKNOWN attempt. This package does not modify the external Mac control-plane
`dispatch.sh` or `controller_failover.py`, discover model availability, or enable
autonomous succession. Live host acceptance remains separate.

## Host binding and approved effects

The CLI loads only `<state-root>/host_binding.py`, whose `bind(state_root)` returns
`cli.ControlHost`. That file must be a regular host-owned file with mode `0600`;
the canonical state directory must have mode `0700`. Symlinks are refused. Treat
this Python file as trusted host code. No request chooses an import, executable,
credential source or principal binding. Installation, service accounts and actual
host bindings remain separate authorization/acceptance work.

A host supplies `repo_id`, a named-query `client`, and, for rollback, the owning
`store` and its identical `authority`. For effects it supplies a P3 `EffectPort`
using that same authority, and explicitly sets `features={'controlled_effects':
True}`. Its optional `close` callback closes its own port/service/store handles;
it must not kill processes or delete state. The three autonomous feature flags
remain off; P8 does not install an autonomous control loop.

Only a descriptor basename under `<state-root>/approved/` is accepted. That
private directory and its regular `0600` files belong to the host. A descriptor
has exactly `principal_ref`, `controller_epoch`, and a v1 `operation` object. The
operation has P3's fixed kind/target/digest/version/grant/executor binding; it does
not carry `argv`, shell text, a boolean authorization assertion or a factory.
The host must place it there after approval. P3 rechecks host grants, epoch, target
version, idempotency and the physical target guard. The host's action binding
supplies fixed argv, preflight and authoritative readback. Success requires P3's
`SUCCEEDED` receipt; uncertain outcomes return nonzero and retain canonical state.
A known operation is reconciled rather than blindly relaunched.

The wrapper takes exactly two arguments and invokes this same guarded CLI. For
isolated interpreter selection, `PARALLEL_CONTROL_PYTHON` can name an executable;
it is a host shell setting, never a descriptor field. The wrapper resolves the
package from its own repository location and closes stdin through P3's executor.
There is no SSH, service operation or existing deployment script in P8's tests.

## Capability manifest and remaining entrypoints

All effect surfaces remain **ADVISORY**. Host-owned files and cooperative `flock`
do not isolate processes with the same UID or prevent direct credential use.
`capabilities` explicitly lists:

| Surface | Guarded | Connected by P8 | Mode |
| --- | --- | --- | --- |
| `controlled-run.sh` | yes | yes, standalone and off until host-bound | ADVISORY |
| `cli controlled-run` | yes | yes, off until host-bound | ADVISORY |
| `vps-run.yml` | no | no | ADVISORY |
| `deploy/gha/RUN` | no | no | ADVISORY |
| manual SSH | no | no | ADVISORY |
| direct local scripts | no | no | ADVISORY |

No existing workflow invokes `controlled-run.sh`. Connecting `vps-run.yml` and
other real entrypoints, fencing across hosts, credential isolation and physical
host acceptance remain release gates. A simulated guard test cannot certify them.

## Rollback and public APIs

`rollback` invokes P1's host-only durable `stop_controller_writes` API and disables
new P8 feature calls in that host instance. It preserves epoch, in-flight attempts,
claims and UNKNOWN operations; it does not reset product data, cancel workers or
resend effects. The same epoch cannot be re-enabled. Returning to a prior host
scheduling policy requires P4's reconciled successor activation after pending
effects are settled; switching policy must consume the preserved state. A live
sole writer must expose this through its own `ControlHost`; a second CLI process
cannot take over its `writer.lock`.

Package exports include the typed P1 client/store, P2 supervisor, P3 effects, P4
succession/context, P5 scheduler/capacity, P6 integration/reuse and P7
monitor/metrics/receipt verification. P5 and P6 types now originate in
`contracts.py` and remain available at their original module import locations.
One pre-existing conflict remains: P5 `ClockSample(monotonic)` and P6
`ClockSample(wall_time)` have different schemas. P5 moved to shared contracts;
P6's wall-clock sample stays in `evidence.py` until the contract owner approves a
name. No fields or scheduling/evidence behavior were changed to merge these types.

## Verification

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s engineering/parallel_control/tests -p 'test_cli.py' -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s engineering/parallel_control/tests -p 'test_entrypoints.py' -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python .github/scripts/run_required_tests.py engineering/parallel_control/tests
```

The existing required-suite runner already registers this directory and discovers
new modules. P8 tests also verify that empty suites and non-optional skips fail.
The entrypoint test uses temporary P1 state/socket, independent approved host
bindings, a shared P3 lock directory and fake drivers under `tempfile`; it exercises
wrapper/local exclusion and same-operation replay. No test is skipped for sandbox
restrictions. On a host permitting Unix socket bind, the required suite must pass
before acceptance. The current worker sandbox also denies macOS boot identity
`sysctl`; that is an environment failure, not proof of a product regression.
