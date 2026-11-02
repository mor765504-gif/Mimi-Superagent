# Gateway-owned managed orchestration

Candidate implementation for Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`.
Disabled unless the existing profile config enables it. No CLI worker, new service,
new database, provider default, or permission bypass is introduced.

Keep this package importable as `mimi_orchestration` on the gateway's existing
PYTHONPATH **before SessionDB opens**. Install the four adjacent version-checked
`patch_hermes_orchestration_{schema,native,input,gateway}.py` scripts into an
isolated copy of the pinned Hermes source; preserve existing deployment patches.
The native script's Python entry is `patch(root)`; the other three expose
`apply_patch(root)`. Every script also accepts the source root on its CLI. This
repository change does not install/restart a production service.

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

## Verification

With the project test interpreter, set `HERMES_SOURCE` to the pristine pinned
checkout and `HERMES_PATCHED_ROOT` to its disposable copy containing the existing
and new patches. Run:

```sh
python -m pytest deploy/hermes/plugins/mimi_orchestration/tests \
  deploy/hermes/test_patch_hermes_orchestration_{schema,native,input,gateway}.py -q
```

The gateway integration test uses actual GatewayRunner, SessionDB, AIAgent child
construction, native async delegation and request/input hooks. Its provider
responses and credential resolution are fixtures; tool ingress is driven by the
test. It tests a separate-process crash/restart, automatic pending-task launch
without a new user turn, and retention of an unknown prior attempt. It does not
prove real model planning, real provider success, external message delivery or
production deployment. Actual provider results and release evidence belong in
the dated delivery report, not in this configuration guide.
