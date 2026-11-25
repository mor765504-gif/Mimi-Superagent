# mimi_memory (R5 behavior, I0 host transport)

Native Hermes `MemoryProvider` bridge using `adapters.capability_contracts`
`MemoryProjection` (`capability/v1`). Hermes source pin:
`c07501ec411b5364e5b12b7258c25a6a4c758545`.
The native registration and default constructor use a concrete CoreClient factory
over the existing privileged AF_UNIX host socket. Memory content stays in Core;
the plugin creates no local fact store, migrations or background threads.
It persists only hashed replay identity and original row CAS metadata in HOME
when a write carries a scope revision (see replay behavior below).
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
The provider never changes binding permissions or contents; deployment owns them.
Its separate replay metadata file and lock are created with mode `0600`.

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
replay_status(idempotency_key, payload_digest) -> dict  # state: recorded/conflict/unknown
upsert_context(subject_key, summary, domain=None, lifecycle="active",
               importance="medium", valid_until=None, request_key=None,
               expected_version=None, source="hermes", source_ref=None,
               expected_scope_revision=None) -> dict
close_context(subject_key, request_key=None, *, expected_version=None) -> dict
withdraw_context(subject_key, *, expected_version, request_key=None,
                 expected_scope_revision=None) -> dict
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
with exactly `{selector, operation, args}`. The finite operations are the six
port methods above (including the R3A read-only replay lookup). Unknown operations/selectors/fields, owner/scope arguments,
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
revisions before selected whole facts. An oversized metadata header fails closed.
The current host `on_turn_start` message ranks facts across all read scopes:
normalized Latin words/entity names, overlapping Chinese character pairs and
exact path/file tokens supply deterministic lexical relevance; importance then
breaks ties, followed by scope, subject and version. Repeated terms do not boost
the score. This is a lexical selector, not semantic retrieval or a confidence
estimate. Lifecycle and access recency are not relevance/confidence signals.
No omitted fact is closed, evicted or rewritten.

The query belongs to this bound provider instance and current session. Every
session switch, reset and rewind clears it. `prefetch` and `queue_prefetch` stay
inert; they cannot overwrite the current query or put a second fact body into
Hermes' per-turn `ext_prefetch_cache`. Facts continue through the existing
per-request system-prompt refresh, including a tool's same-turn withdrawal.
There is no selection cache keyed only by revision: expiry may change the valid
fact set without changing that revision.

Each selected record includes scope, subject, summary, source, version and
importance within the same 2000-character total budget. For a native user
message locator the prompt shows `"evidence_hint":"recall"`. Use its scope and
subject for targeted recall. Other source references keep their original
representation. Explicit ordinary recall and the host selection report retain
the full source reference. The JSON
header includes `selection.partial`, selected count and `omitted.budget` count.
Host code can call `selection_report()` for the current detailed selected and
omitted references, lexical scores and selection/omission reasons. The report
contains no summaries or query text, is not persisted, and is not a model tool.
Its subject/source metadata remains scoped and is revalidated on every access;
an unavailable scope or unknown write readback yields an empty `unavailable`
report instead of stale references. `complete` means every fact in the current
authorized snapshot fits, not that all possible knowledge was retrieved.
Only budget omissions are reported: Core has already removed expired and
historical facts, so the selector does not invent per-row expiry reasons.

Write receipt handling refreshes the affected scope and rebuilds the prompt, so
same-session remember/correct/forget changes appear in the next-turn prompt.
If post-write refresh fails, the receipt is retained with `revision: null`, the
affected observed scope is dropped and the prompt is cleared to prevent stale
content on the next turn. Recall synchronously refreshes all permitted read scopes and rebuilds the prompt.
Both `on_turn_start` and `system_prompt_block` refresh the complete read set;
any unavailable or malformed scope clears the entire observed set and prompt.
A later successful read can recover. Reset reloads the snapshot; ordinary session
switches cannot bypass refresh at the next request.

Pinned Hermes caches its full system prompt per session. The repository patch
`deploy/hermes/patch_hermes_memory_prompt.py` rebuilds the full system prompt at
`build_api_messages` for Mimi sessions, clearing both prompt caches first. It
retains the caller's system-message override. This covers ordinary turns, resumed
stored prompts and intra-turn request assembly. Other providers retain native
caching. Apply this patch only as part of an authorized runtime installation:

```sh
python3 deploy/hermes/patch_hermes_memory_prompt.py /path/to/hermes-agent
```

The patch checks exact anchors, resulting syntax and its complete payload when
reapplied. Tests compile the patched pinned function without editing the installed
checkout, run native request assembly/cache handling and ChatCompletions conversion,
and inspect the complete request body. This does not erase user/assistant history
that independently contains a fact, or establish native incremental server context
invalidation; the boundary here is the memory snapshot in a full request.

Tools: `mimi_memory_recall(scope, evidence_subject?)`,
`mimi_memory_remember(scope, subject_key, summary, expected_revision?, source_quote?)`,
`mimi_memory_forget(scope, subject_key, expected_revision)`.
Tool parameters pass through `strip_model_supplied_bindings` before use. Only
schema fields are consumed; model owner/home/profile/request keys cannot bind a
port. Out-of-scope calls do not read or write the port. Writes require the latest
scope revision for corrections and withdrawals, compare the subject's observed
version too, and pass `expected_version` on upsert (`0` when new) and withdrawal.
Core reasons such as `version_conflict`, `withdrawn`, `unchanged`, and
`already_recorded` are preserved without retry. Receipts include revision and
active/corrected/withdrawn validity. Read/receipt owner/scope are checked.

The native UI26 host can attach a reference to the current user's persisted,
authorized message. On remember it checks the summary against that message, or
the optional verbatim `source_quote` (up to 500 characters) when the summary is
paraphrased. It binds the located span and summary to the source. Core stores
the reference in its existing `source_ref` field. If no authorized match is
available, the memory can still be saved with a null reference. Correcting a
summary obtains a new reference or clears the previous one.

Ordinary recall and the system prompt contain no additional source excerpt.
Passing an exact `evidence_subject` requests source verification for one active
fact in the selected scope. The host checks access to the original message,
and the provider rereads the current fact after resolution. A successful result
returns the fact version, a bounded excerpt, the original matched words and
`verification: excerpt_matched`. This describes what the user said. The
caller must separately evaluate whether those words support its interpretation.
An unavailable source, a changed or withdrawn fact, and an old unanchored memory
return `evidence.status: unavailable` without an excerpt. A source reference or
verification claim supplied by the model cannot authorize this lookup.

Trusted host `request_key` kwargs take precedence over the fallback digest of
session/tool/scope/subject/summary/expected revision. The host must reuse that key
across process restarts (fallback keys also work when the session ID is retained).
Before local revision/CAS fences, the provider queries bound Core `replay_status`.
`recorded` returns `applied: false`, `reason: already_recorded`, `success: true` and
performs no write; `conflict` rejects; `unknown` continues through normal CAS.
Unavailable/malformed lookup never dispatches a write. Core write receipts with
`already_recorded` also count as success, while retaining `applied: false`.
The lookup does not provide an original context, so its success result has
`context: null`. Withdrawal still wins over any old remember replay.

The digest matches R3A's complete normalized request: compact sorted ASCII JSON,
UTF-8, SHA-256 lowercase hex, operation, all fixed payload fields, host owner/scope,
original row `expected_version` and original `expected_scope_revision`. Remember
sends `source="hermes:mimi_memory"` and its issued source reference. A changed
reference under the same explicit request key conflicts. Null references keep
the original request and replay digests. The public digest helper is intentionally
limited to the provider's fixed remember/forget payload vocabulary.

A restarted provider cannot derive an old row CAS from the current scope revision.
Before dispatching a revision-bearing write it therefore atomically reserves the
original CAS in `$HERMES_HOME/mimi_memory_replay.json`, under a sibling `.lock`.
Entries contain only a hash of owner/scope/request key, a canonical intent digest
and original row version. No summary, subject, raw key, binding, receipt or fact is
stored. The file is locked, merged and replaced atomically, with file/directory
fsync; symlinked metadata/locks are refused. Failed reservation prevents dispatch.
A first remember without a scope revision always uses version zero and needs no
sidecar. This file is transport metadata, never a success authority: only Core's
current durable replay lookup can acknowledge a replay. Missing old metadata
cannot reconstruct pre-upgrade correction/forget CAS; these requests fail closed.
Keep the metadata with the same HOME while outstanding host keys may be replayed.

Inherited pinned ABC hooks are inert: `prefetch` returns `""`, `on_pre_compress`
returns `""`, `backup_paths` returns `[]`; `sync_turn`, `queue_prefetch`,
`on_session_end`, `on_memory_write`, `on_delegation`, and `shutdown` do nothing.
No background review/extraction or legacy `MEMORY.md`/`USER.md` read is performed.
The provider still advertises checkpoint API v1 through the pinned ABC. No
compression checkpoint or automatic transcript-to-fact extraction is introduced;
a future v2 implementation needs an agreed durable working-state object and
withdrawal contract before it can enable checkpoint-required compression.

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
- R3B requires the companion R3A Core replay API, full payload commitments and
  `expected_scope_revision` write argument. Install both together; the baseline
  Core cannot acknowledge the new operation. The legacy Core replay test is an
  `expectedFailure` only when that API is absent, and is a normal test after R3A.
- There is no background polling or automatic retry of unknown writes. Prompt
  reads refresh synchronously; explicit replays consult Core. Post-write readback
  failure retains the receipt with `revision: null` and clears the stale prompt.
- The Hermes patch is supplied here but has not been applied to any real profile.
  Unix-socket tests must run on a host permitting AF_UNIX bind. Offline full-request
  tests use the frozen fake Core contract; they do not replace that socket gate.
- Synthetic real socket/native-loader acceptance is local evidence only.
  Profile activation, deployed/live socket transport, production persistence,
  real-account owner isolation, deployed Hermes/Lark delivery, binding filesystem
  ACLs and production acceptance remain unverified.

Rollback: remove this plugin directory. For an authorized future deployment,
restore `memory.provider: ""`; do not delete any Core memory rows.
