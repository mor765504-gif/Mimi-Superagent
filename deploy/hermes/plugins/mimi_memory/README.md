# mimi_memory (R2, offline bridge)

Native Hermes `MemoryProvider` bridge using `adapters.capability_contracts`
`MemoryProjection` (`capability/v1`). Baseline: `8d0b8b9d`; Hermes source pin
verified locally: `c07501ec411b5364e5b12b7258c25a6a4c758545`.
No real Core transport, local memory files, migrations, threads or paid services.
Default construction is unavailable with `core_context_v17_not_wired`.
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

`MimiMemoryProvider(port_factory=None)` accepts a host factory with signature
`factory(binding: dict, scope: str) -> CoreContextPort`. The factory receives a
copy of the validated binding and creates a transport context bound to that
owner and one allowed scope. It is not called by availability or identity checks.
`CoreContextPort` is a Protocol, with no socket/DB implementation:

```python
get_context(include_historical=False) -> list[dict]
get_memory_snapshot() -> dict
upsert_context(subject_key, summary, domain=None, lifecycle="active",
               importance="medium", valid_until=None, request_key=None,
               expected_version=None, source="hermes", source_ref=None) -> dict
close_context(subject_key, request_key=None) -> dict
withdraw_context(subject_key, *, expected_version, request_key=None) -> dict
```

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

## Offline acceptance

From the repository root, without `-t .`:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:.:deploy/hermes/plugins/mimi_memory ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/plugins/mimi_memory/tests -v
```

All test HOME directories are `TemporaryDirectory` fixtures. Fixed Hermes source
is imported without accessing real HOME state. The native loader follows a
temporary plugin symlink to the repository source; code is not copied elsewhere.
Discovery probes only this provider, excluding third-party imports/credentials.
No skips are permitted. Coverage includes all 15 ticket assertions, per-subject
conflicts, event-based scope revisions, withdrawal CAS races, expiry, read-only
factory checks, file-read boundaries, snapshot limits and malformed/foreign receipts.

## I0 wiring, gates and remaining limitations

- I0 owns real v17 context operations, I0-B withdrawal/tombstone enforcement and
  `CoreContextPort` through CoreClient/socket, never direct DB. The native
  registration/default constructor must receive the real factory during I0
  integration; this package deliberately registers an unwired provider.
- I0 owns profile host bindings, `memory.provider: mimi_memory`, `memory` toolset,
  school `preflight.py`, and C0's decision on `school_ingress` allowing
  `mimi_memory_*`. Verify builtin `memory` behavior with `memory_enabled: false`.
- Existing legacy context callers keep I0-A's `legacy` owner / `shared` scope.
  Old-row migration, including `google_sources/watch.py` and
  `share_intake/contracts.py` consumers, belongs to I0 after authorization.
- AUTH-5 must identify allowed shared scopes and separately approve any legacy
  import. AUTH-6 gates deployment. Nothing here enables either operation.
- R5 resolves the former row-maximum revision and read-before-withdraw race
  limitations in the bounded offline components: Core supplies an event-based
  scope revision and enforces withdrawal CAS inside its single-writer transaction.
  I0 must carry the snapshot envelope and required `expected_version` through
  real transport; this package does not supply that wiring.
- Cross-process request replay recovery is not established. Local revision checks
  may reject a replay after restart; I0 should provide an owner/scope-bound receipt
  lookup if durable replay acknowledgements are required. Do not automatically
  retry unknown writes. If post-write readback fails, preserve the write receipt
  with `revision: null` and clear the stale prompt; no success is inferred for
  snapshot refresh. There is no automatic background refresh/recovery or polling
  of other sessions' changes.
- Live socket transport, production persistence, real-account owner isolation,
  deployed Hermes/Lark delivery, binding filesystem ACLs and production
  acceptance remain unverified.

Rollback: remove this plugin directory. For an authorized future deployment,
restore `memory.provider: ""`; do not delete any Core memory rows.
