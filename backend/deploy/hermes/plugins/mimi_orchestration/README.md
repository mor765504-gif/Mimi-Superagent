# Gateway-owned managed orchestration

Candidate implementation for Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`.
Disabled unless the existing profile config enables it. Native Hermes remains the
unchanged default execution kind. A private host may now explicitly register CLI
process profiles through ProductRuntime; no extra scheduler/database, provider
default, automatic approval or permission bypass is introduced.

Keep this package importable as `mimi_orchestration` on the gateway's existing
PYTHONPATH **before SessionDB opens**. Install the four adjacent version-checked
`patch_hermes_orchestration_{schema,native,input,gateway}.py` scripts into an
isolated copy of the pinned Hermes source; preserve existing deployment patches.
The native script's Python entry is `patch(root)`; the other three expose
`apply_patch(root)`. Every script also accepts the source root on its CLI. This
repository change does not install/restart a production service.

Managed-child approval scopes and their ContextVars live in the installed
`mimi_orchestration.approval_runtime` module. Native child execution must not
import the repository-only `deploy` namespace. The full CLI distribution also
ships this leaf; both supported import names for `patch_hermes_approval` lazily
use the same runtime state. The patch script can still transform a source copy
before the plugin is installed.

The official `deploy/gha/mimi-vnext-deploy.sh` runs its staged-plugin preflight
before draining or stopping the gateway. A fresh `-I -S -B` interpreter executes
the ordinary managed-child path from the extracted plugin, with a controlled
callback and empty process registry. It checks child approval isolation, parent
state restoration and the finished/quiet receipt without a source checkout,
site-packages or a provider. The existing real DS A→C canary remains a separate
post-install check; the offline preflight does not certify live approvals or
provider success.

Register this directory through Hermes' normal plugin discovery and include
`mimi_orchestration` in the applicable existing platform tool allowlist. The six
`mimi_*` tools obtain authority from the native gateway turn, never tool JSON.
Example trusted profile config (choose actual authorized paths/capacities):

```yaml
mimi_orchestration:
  enabled: true
  accepting: true
  execution_profiles:
    inherit:
      source_profile: default
  environments:
    workspace:
      cwd: /authorized/workspace
  resource_capacities:
    workspace-slots: 2
delegation:
  max_concurrent_children: 2
```

The sample capacity is illustrative, not a runtime default. Model/provider,
reasoning, tier, native retries and tool permissions come from the existing
parent/profile. A null delegation model means inherit the current parent model.
The built-in named verifier `native_summary_equals` accepts only one completed
native result whose summary exactly equals the declared `result_rule.expected`;
it is a narrow literal-output check, not a general semantic quality verdict.
Other unregistered result rules remain explicitly unverified.

Cold startup reconstructs authorized parent agents using the original persisted
source/session/profile locators, current native ACLs and the gateway's existing
agent factory. It does not create a new C0 model turn. Locators contain no tokens,
agent objects or command lines. Model resolution happens off the host loop;
profile databases and per-call tier state remain separate. Unknown prior native
executions retain resources and are never relaunched merely because a host
restarted. Native result lookup does not require rebuilding a parent or contacting
a provider. Same-host writer takeover retains live bridge/input objects.

For rollback, first set `accepting: false`; existing accepted work continues to
reconcile and drain. Keep the plugin and schema available until native work is
quiet. Stopping gateway dispatch does not fabricate termination or delete tasks.
Do not disable/uninstall the only result collector while work is unresolved.

## Bounded whole-goal convergence

For a multi-node user goal with a finite acceptance denominator, C0 records every
required work/acceptance node and submits one final node with
`completion_barrier: true`. It must have a direct `result_verified` edge from
every other node in that submission and explicitly include earlier required
tasks if the goal spans submissions. The runtime rejects incomplete, optional,
draft, quorum or partial barrier edges. A barrier uses the existing all-fan-in
DAG and named host verifier, not a second ledger, execution loop or permission.

This protects the declared denominator, not requirements that C0 never recorded.
C0 must reconcile the original user goal and all current requirements at each
batch boundary, retain accepted evidence, and repair omissions through the
existing versioned contract. Worker exit, empty local queue, a partial summary,
or an external wait is not a whole-goal completion event. A blocked requirement
must not hold independent authorized ready work; no budget, deadline, user hold,
revocation, or unknown-effect reconciliation may be bypassed for convergence.
Use the current barrier result and its acceptance evidence for full completion;
partial reports remain partial. The existing partial/flexible fan-in paths
remain available for non-final work. This change does not automatically create
barriers for older plans or grant a new model turn.

## Verification

With the project test interpreter, set `HERMES_SOURCE` to the pristine pinned
checkout and `HERMES_PATCHED_ROOT` to its disposable copy containing the existing
and new patches. Run:

```sh
python -m pytest deploy/hermes/plugins/mimi_orchestration/tests \
  deploy/hermes/test_patch_hermes_orchestration_{schema,native,input,gateway}.py -q
```

The packaging regression needs no native checkout. From the repository root:

```sh
PYTHONPATH=backend:backend/deploy/hermes/plugins python -m pytest -q \
  backend/deploy/hermes/plugins/mimi_orchestration/tests/test_approval_runtime.py \
  backend/deploy/gha/tests/test_mimi_vnext_preflight.py
```

It covers ordinary and interactive child execution from an isolated installation,
both legacy patch import names, successful and exceptional scope
cleanup, foreign-lineage rejection, standalone patch idempotency, missing
runtime files, the original lazy `deploy` import, `.pth` pollution and accidental
database access. The service-user launcher test forwards the real command under
the test UID; production PAM configuration and cross-UID access need the actual
deployment environment.

The gateway integration test uses actual GatewayRunner, SessionDB, AIAgent child
construction, native async delegation and request/input hooks. Its provider
responses and credential resolution are fixtures; tool ingress is driven by the
test. It tests a separate-process crash/restart, automatic pending-task launch
without a new user turn, and retention of an unknown prior attempt. It does not
prove real model planning, real provider success, external message delivery or
production deployment. Actual provider results and release evidence belong in
the dated delivery report, not in this configuration guide.

## Opt-in execution gateway (PR #15)

ProductRuntime optionally reads its private `STATE_ROOT/execution-gateway.json`.
The file must be owned by the current user, regular (not a symlink), mode 0600,
and contain version 1 plus `processes` and/or `inference`. Missing config retains
native-only operation. This publication does not create configuration or enable
any external command on an existing installation.

Each process entry has an explicit fixed absolute `argv`, `env`, `kind`
(`tool_exec` or `agent_task`), timeout (seconds), output_limit (bytes), codec,
resource_key and capacity. Its cwd is the configured product workspace, not a
model argument. `input_mode` is `goal` (UTF-8 stdin) or `json` (goal/context_refs/
task_id); the executable must consume that protocol. Goal-only executors reject
context refs; all current process adapters reject recovered/late instructions
they cannot prove consumed. There is no automatic whole-task retry.

Example for a bounded echo diagnostic, replacing the executable path with a
trusted installed interpreter, not for an autonomous provider:

```json
{
  "version": 1,
  "processes": {
    "echo": {
      "kind": "tool_exec",
      "argv": ["/absolute/pinned/python3", "-I", "-c", "import sys; print(sys.stdin.read())"],
      "env": {},
      "timeout": 10,
      "output_limit": 4096,
      "codec": "text",
      "resource_key": "process-slots",
      "capacity": 1
    }
  }
}
```

This projects `exec:echo` into existing execution_profiles. Submit it using the
unchanged `mimi_submit_plan` with environment_ref `work`, context_refs `[]`, and
resource_claims including `process-slots: 1`. Existing result_rule validation,
task IDs, dependencies, stop/status and authorized UI progress readback apply.
The private argv/env never enters that projection. Config/binary fingerprints
are pinned per attempt; missing/changed profiles do not fall back to Hermes.

For agent_task, a separate explicit private HOME (not the host user's HOME) and
structured codec are mandatory. Codecs include `codex_jsonl`, `claude_json`,
`gemini_json`, and wrapper `json` (`{"ok":true,"summary":"..."}`). These parse
terminal results; they do not certify a locally installed CLI version. A trusted
host owns exact CLI flags/model/effort/tier and credential configuration. Nothing
here chooses a model, suppresses approvals, or grants an external CLI the C0 role.

`inference` entries contain `socket`, `model`, `owner_uid`, `timeout`. The host's
`runner._mimi_inference_ports[name].infer(trusted_context, prompt, schema)` uses
the existing AGY infer_once protocol, fresh connections, kernel peer-UID checks
and the same current Core permission binding. It is a trusted host API, not an
automatically exposed model tool or replacement for the primary provider. Its
context must identify an admitted principal/scope/native session/profile. AGY's
service, account, credentials and restrictions are not changed.

Process groups manage cancellation; they are **not an OS sandbox**. Host wrappers
must supply any required filesystem/network/descendant isolation and provider
credential separation. A private HOME reduces accidental config sharing but does
not prevent reads outside it. A local CLI may send data to its remote provider;
this feature is not zero-access/private inference. The adapter reports
sandbox_verified=false and live_input/resume=false. It returns bounded final
receipts, not a claim of complete inner-tool auditing or full progress streaming.

Cold unknown executions remain UNKNOWN with reservations held; no PID-only
reattachment or blind replay. Same-host writer takeover retains live handles.
Host shutdown stops owned subprocesses; mere scheduler takeover does not. Result
exit status, verifier success and process-group quiet are independent facts.
Existing short native tool/MCP paths are not intercepted by this delivery.

### Required upstream result inputs

Current dependency results now enter the existing immutable task inbox with their
task/revision/attempt/result identities, receipt and result reference. A summary
is copied only from the matching native completion event. An artifact reference
without a summary is explicitly `reference_only`; this does not assert that the
artifact body was read. The source task must still belong to the same principal
and scope, and its result must satisfy the dependency's current revision/gate.

These inputs are required in the same InputAdapter request/response evidence as
an amendment. Scheduling, persistence and a child claiming it read a result are
insufficient: actual final request inclusion and an observed response are needed
before tools or a result can acknowledge that basis. This is structural evidence
of delivery, not a guarantee of semantic understanding or result correctness;
the declared result verifier remains separate. Upstream amendments invalidate the
old basis. The internal `dependency:` message namespace cannot be supplied by
public append/amend commands, and pre-upgrade collisions fail closed.

The current process adapter cannot acknowledge required inputs. A process task
with required dependencies or amendments therefore waits with `WAIT_CAPABILITY`
and `executor_required_input_unsupported` **before** reserving resources. It does
not block independent process jobs. A process result can still supply a native
Hermes downstream task through the existing InputAdapter. No new process input
protocol, claimed model consumption, database or scheduler is introduced.
