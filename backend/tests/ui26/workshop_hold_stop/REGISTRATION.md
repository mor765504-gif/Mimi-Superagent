# U17 exact host registration (I0-owned entrypoint)

No root/service registry or shared contracts were edited. Apply in the unique
trusted engineering service host, using its existing Authority and private state
root, instead of the base P1 constructors:

```python
from engineering.parallel_control.ui26_workshop_hold import (
    WorkshopStore, WorkshopControlService, WorkshopControlClient,
)
store = WorkshopStore(existing_private_state_root, authority)
service = WorkshopControlService(store, store.root / 'control.sock', authority)
# Start only when the host normally starts its service. Do not replace a running
# writer or existing socket; use the host's normal drained restart procedure.
service.start()
client = WorkshopControlClient(service.socket_path, authority.bind_channel(bound_principal_ref))
```

The existing Supervisor and Authority remain the lifecycle authority. The UI host
loads the backend package through its existing Python runtime/package path and
installs the lab adapter:

```python
from server.shared.workshop_control import WorkshopControl, HostBinding
app.services['workshop_control'] = WorkshopControl({
    (verified_ui_principal, repo_id): HostBinding(
        client=client, supervisor=existing_supervisor,
        cancel_grant=existing_host_cancel_grant,
        confirm_exit=authority.confirm_exit,
    ),
})
```

The UI principal-to-P1 channel mapping must already be authorized by the host.
No browser token or user label can construct it. For U17 hold/resume, the P1
principal needs native task transition authority (e.g. the current C0 channel);
read-only P1 identities still cannot mutate. Other consumers retain their
existing P1 grants. Do not upgrade a reader into C0 to make a test green.

SQL core/assisthub_core/ui26_schema_workshop_hold_stop.sql is an additive P1
private-state fragment installed by WorkshopStore. It is stored at the allocated
pending-SQL path but is NOT a Core business migration. No schema version or
MIGRATIONS change is requested. Task state + metadata share Store.dispatch's
existing SQLite transaction and events. Rollback is normal scoped code revert;
leave additive metadata tables/domain data intact.

Local commands (backend working directory, existing Python >=3.10):
`python3.11 -m unittest discover -s core/tests -p test_ui26_workshop_hold_stop.py -v`

Lab full isolated route/process and browser tests are in U17's
`tests/features/workshop_hold_stop/`. They use only temp data and 18470/18479.
Target-machine execution and independently assigned Luna acceptance belong to
C0; these source changes do not authorize production restart or external send.
