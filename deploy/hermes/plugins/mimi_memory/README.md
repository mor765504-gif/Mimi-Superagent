# mimi_memory (R5 behavior, I0 host transport)

Native Hermes `MemoryProvider` bridge using `adapters.capability_contracts`
`MemoryProjection` (`capability/v1`). Hermes source pin:
`c07501ec411b5364e5b12b7258c25a6a4c758545`.
The native registration and default constructor use a concrete CoreClient factory
over the existing privileged AF_UNIX host socket. Memory content stays in Core;
the plugin creates no local memory files, migrations or background threads.
No profile configuration is changed or enabled by this package.

## Host binding and D006 port

The host writes `$HERMES_HOME/mimi_memory.json` and makes it read-only to the agent.
Synthetic example (not an enabled deployment configuration):

```json
{
  "owner_ref": "synthetic-owner",
  "owner_user_id": "synthetic-user",
  "profile": "default",
  "home": "/absolute/independent/home",
  "read_scopes": ["shared:preferences", "work:default"],
  "write_scopes": ["shared:preferences", "work:default"]
}
```

Scopes allow explicitly authorized `shared:<name>` and only `work:<this profile>`.
Read scopes must be nonempty; empty write scopes permit read-only use. HOME itself
and the binding cannot be symlinks; nested HOME directories, mismatched HOME,
gateway user or profile identity fail closed. Another HOME is detected by an
ancestor's `mimi_memory.json` or `config.yaml` (only existence checks).
The provider never chmods or writes files; deployment owns binding permissions.

`MimiMemoryProvider(port_factory=None)` defaults to `socket_port_factory` and
accepts an injected host factory with signature
`factory(binding: dict, scope: str) -> CoreContextPort`. The factory receives a
copy of the validated binding and creates a transport context bound to that
owner and one allowed scope. It is not called by availability or identity checks.
Default availability validates all local transport mappings/grants without
connecting. `CoreContextPort` is a Protocol implemented by `SocketCoreContextPort`:

```python
get_context(include_historical=False) -> list[dict]
get_memory_snapshot() -> dict
upsert_context(subject_key, summary, domain=None, lifecycle="active",
               importance="medium", valid_until=None, request_key=None,
               expected_version=None, source="hermes", source_ref=None) -> dict
close_context(subject_key, request_key=None, *, expected_version=None) -> dict
withdraw_context(subject_key, *, expected_version, request_key=None) -> dict
```

## Trusted transport configuration

The host separately writes `$HERMES_HOME/mimi_memory_transport.json`, read-only
to the agent, alongside the identity binding above. Both files are host authority,
never model arguments. Matching synthetic transport configuration:

```json
{
  "socket_path": "/absolute/temporary/core-host.sock",
  "selectors": {
    "shared:preferences": {"selector": "opaque-preferences", "read": true, "write": true},
    "work:default": {"selector": "opaque-work", "read": true, "write": true}
  }
}
```

The absolute socket path and exact scope mapping are mandatory. Unknown fields,
symlinked configuration, absent mappings, nonboolean grants or a missing requested
read/write grant fail closed before any connection. Empty binding `write_scopes`
permits read-only use. Local grants limit the port; Core independently enforces
its own grants. A model-facing `scope` selects one bound mapping and supplies no
owner or new permission. The server's actual owner/scope envelope must match the
validated identity binding or initialization/refresh fails closed.

Trusted Core host construction supplies `memory_bindings`; it has no environment
identity fallback and is unconfigured by default:

```python
CoreServer(db_path, blob_dir, public_socket_path,
    host_socket_path="/absolute/temporary/core-host.sock",
    memory_bindings={
        "opaque-preferences": {"owner_ref": "synthetic-owner",
            "scope": "shared:preferences", "read": True, "write": True},
        "opaque-work": {"owner_ref": "synthetic-owner",
            "scope": "work:default", "read": True, "write": True},
    })
```

All server grants are validated before Store/database creation. Each requires
exactly `owner_ref`, `scope`, `read`, `write`, with a nonblank selector and binding,
strict boolean grants and at least one granted operation class. The independent
host socket has mode `0600`; the service-group public socket rejects every memory
operation, even reads. There is no generic memory MCP tool or model multi-scope
service registration.

`CoreClient.memory(operation, args=None, *, selector)` sends socket-v1 `op=memory`
with exactly `{selector, operation, args}`. The finite operations are the five
port methods above. Unknown operations/selectors/fields, owner/scope arguments,
untrusted clocks and malformed argument types are rejected before data I/O.
Missing selectors return `SERVICE_UNAVAILABLE`; denied channel/grants return
`SERVICE_REJECTED`; malformed requests return `BAD_REQUEST`. Writes call
`Store.command` once inside Core's single-writer transaction. Reads use Core-owned
read-only connections; snapshot rows and event revision come from one SELECT.
The host UTC clock supplies write timestamps and snapshot expiry evaluation.
Upsert CAS permits zero only for creation, with a nonzero expected version
refusing an absent subject. Withdrawal requires a positive strict integer CAS;
close accepts an optional positive CAS. No client opens the database.

D006 supersedes the original owner/scope-in-args and `close_context(mode=...)`
proposal. Owner/scope are never operation arguments. Forget uses
`withdraw_context`, not historical close, with the observed subject version as
required CAS (`expected_version`). Fake storage uses the actual row fields,
per-row `version`, and owner/scope-bound request keys. A withdrawn row rejects
every upsert; there is no reopen/import path.

`get_memory_snapshot` returns an owner/scope envelope with `scope_revision`,
`facts` and `tombstones`. Core reads rows and revision in one SQLite SELECT;
facts exclude historical, withdrawn and expired content. Tombstones contain only
`subject_key`, `version` and `updated_at`. The revision is the decimal string of
the maximum `context_events.id` for that owner/scope (empty scope: `"0"`), not the
maximum row version. Applied creates, corrections, closes and withdrawals
advance it, including changes to lower-version subjects; no-op/rejected writes
do not. Expiry filters facts at read time without creating an event revision.

## Hermes interfaces and behavior

The real pinned ABC has exactly four abstract members: `name`, `is_available`,
`initialize`, `get_tool_schemas`. `name == "mimi_memory"`; implemented interfaces:

```python
is_available() -> bool
unavailable_reason() -> str
initialize(session_id: str, **kwargs) -> None
get_tool_schemas() -> list[dict]
handle_tool_call(tool_name: str, args: dict, **kwargs) -> str  # JSON
system_prompt_block() -> str
on_turn_start(turn_number: int, message: str, **kwargs) -> None
on_session_switch(new_session_id: str, *, parent_session_id="",
                  reset=False, rewound=False, **kwargs) -> None
identity_signature() -> dict
```

Pinned `agent/agent_init.py::_memory_provider_init_kwargs` supplies `session_id`,
`platform`, `hermes_home`, `agent_context` (`primary`/`subagent`/`cron`), CLI warning
and status callbacks, optional `session_title`/`session_title_source`, `cwd`,
`agent_identity`/`agent_workspace`, and gateway `user_id`, `user_id_alt`,
`user_name`, `chat_id`, `chat_name`, `chat_type`, `thread_id`, `gateway_session_key`.
The ABC additionally documents `flush` and `parent_session_id`.
Every non-primary context is read-only. A foreign turn author or bot cannot write.

Initialization reads each permitted read scope once through
`get_memory_snapshot`. The prompt is at most 2000 characters, with all scope
revisions before truncated facts. An oversized metadata header fails closed.
Write receipt handling refreshes the affected scope and rebuilds the prompt, so
same-session remember/correct/forget changes appear in the next-turn prompt.
If post-write refresh fails, the receipt is retained with `revision: null`, the
affected observed scope is dropped and the prompt is cleared to prevent stale
content on the next turn. Recall refreshes the separate observed view without
rebuilding the prompt. `on_turn_start` checks authorship, without polling Core.
Reset reloads the snapshot; ordinary session switches retain the current prompt.

Tools: `mimi_memory_recall(scope)`,
`mimi_memory_remember(scope, subject_key, summary, expected_revision?)`,
`mimi_memory_forget(scope, subject_key, expected_revision)`.
Tool parameters pass through `strip_model_supplied_bindings` before use. Only
schema fields are consumed; model owner/home/profile/request keys cannot bind a
port. Out-of-scope calls do not read or write the port. Writes require the latest
scope revision for corrections and withdrawals, compare the subject's observed
version too, and pass `expected_version` on upsert (`0` when new) and withdrawal.
Core reasons such as `version_conflict`, `withdrawn`, `unchanged`, and
`already_recorded` are preserved without retry. Receipts include revision and
active/corrected/withdrawn validity. Read/receipt owner/scope are checked.

Trusted host `request_key` kwargs take precedence over the fallback digest of
session/tool/scope/subject/summary/expected revision. A same-session exact replay
passes the original write payload to Core; a changed intent under the same key
is rejected locally. Withdrawal replay returns `already_recorded` for the same
subject/CAS payload. Remember uses `source="hermes:mimi_memory"`; current Core
events do not record that source, so Core rejects its replay with
`idempotency_conflict` rather than acknowledging an unprovable payload.
Request payload caching is in memory, not a persisted delivery ledger.

Inherited pinned ABC hooks are inert: `prefetch` returns `""`, `on_pre_compress`
returns `""`, `backup_paths` returns `[]`; `sync_turn`, `queue_prefetch`,
`on_session_end`, `on_memory_write`, `on_delegation`, and `shutdown` do nothing.
No background review/extraction or legacy `MEMORY.md`/`USER.md` read is performed.

The genuine `plugins.memory` loader discovers bundled providers, then
`$HERMES_HOME/plugins/<name>/`, opt-in project plugins, then entry points.
It checks the first 8 KiB of `__init__.py` for `MemoryProvider` or
`register_memory_provider`. Our init contains only `register(ctx)` and registers
with `_ProviderCollector`. Generic PluginContext registration is inert.
Hermes permits one external provider. Its tools also require the `memory` toolset
or an already-present builtin memory tool; a disabled `memory` toolset blocks them.

## Synthetic acceptance

From the repository root, without `-t .`:

```sh
test_home=$(mktemp -d /tmp/mimi-memory-home.XXXXXX)
umask 0022
HOME="$test_home" HERMES_HOME="$test_home" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:.:deploy/hermes/plugins/mimi_memory /Users/run176504/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/plugins/mimi_memory/tests -v
HOME="$test_home" HERMES_HOME="$test_home" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. /tmp/assisthub-wave-r-20261007/required-venv/bin/python -m unittest core.tests.test_memory_transport -v
```

All test HOME directories are `TemporaryDirectory` fixtures. Fixed Hermes source
is imported without accessing real HOME state. The native loader follows a
temporary plugin symlink to the repository source; code is not copied elsewhere.
Discovery probes only this provider, excluding third-party imports/credentials.
No skips are permitted. Coverage includes all 15 ticket assertions, per-subject
conflicts, event-based scope revisions, withdrawal CAS races, expiry, read-only
factory checks, file-read boundaries, snapshot limits and malformed/foreign receipts.

The transport tests use genuine CoreServer/CoreClient sockets and the pinned
Hermes ABC/loader, with isolated HOME/HERMES_HOME and temporary database/socket
directories. Third-party provider discovery is excluded. They cover native
remember/correct/forget prompt updates, failed refresh, non-primary/read-only
contexts, grant/configuration refusals, isolation, CAS and private tombstones.

## Gates and remaining limitations

- Profile activation, `memory.provider: mimi_memory`, the `memory` toolset,
  school preflight/ingress and builtin-memory settings require separate rollout
  authority. This package changes none of those configurations or real profiles.
- Existing legacy context callers retain `legacy` owner / `shared` scope.
  No legacy-row import or identity inference is performed.
- AUTH-5 must identify allowed shared scopes and separately approve any legacy
  import. AUTH-6 gates deployment. Nothing here enables either operation.
- R5's event-based revision, snapshot envelope and withdrawal CAS now cross the
  real socket unchanged. Unrepresented nondefault-source upsert replay remains
  `idempotency_conflict`; no context-event schema expansion is introduced.
- Cross-process request replay recovery is not established. Local revision checks
  may reject a replay after restart. There is no durable receipt lookup or new
  replay ledger in this package. Do not automatically
  retry unknown writes. If post-write readback fails, preserve the write receipt
  with `revision: null` and clear the stale prompt; no success is inferred for
  snapshot refresh. There is no automatic background refresh/recovery or polling
  of other sessions' changes.
- Synthetic real socket/native-loader acceptance is local evidence only.
  Profile activation, deployed/live socket transport, production persistence,
  real-account owner isolation, deployed Hermes/Lark delivery, binding filesystem
  ACLs and production acceptance remain unverified.

Rollback: remove this plugin directory. For an authorized future deployment,
restore `memory.provider: ""`; do not delete any Core memory rows.
