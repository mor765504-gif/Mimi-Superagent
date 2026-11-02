# U05 memory mount and concrete integration

`feature.py:register(app)` supplies these **new lab adapter routes**, not invented Core HTTP endpoints:

| Method | Lab path | Existing upstream operation |
|---|---|---|
| GET | `/api/features/mimi_memory/scopes` | Trusted host grant projection only |
| GET | `/api/features/mimi_memory/snapshot?scope=…` | `CoreClient.memory('get_memory_snapshot', {}, selector=…)` |
| POST | `/api/features/mimi_memory/remember` | `CoreClient.memory('upsert_context', args, selector=…)` |
| POST | `/api/features/mimi_memory/forget` | `CoreClient.memory('withdraw_context', args, selector=…)` |

I0 injects `app.services['mimi_memory'] = MemoryBackend.socket(host_socket_path, grants)`.
Import `MemoryBackend` from this feature module using the host's feature loader.
Core's existing **host** socket must grant the same opaque selectors via `memory_bindings`.
No socket connection or database access occurs during feature registration.

Each trusted grant has exactly:

```python
dict(principal='trusted-host-principal', profile='trusted-host-profile',
     owner_ref='actual-core-owner', scope='actual-readable-scope',
     selector='actual-host-memory-selector', read=True, write=True)
```

These values are examples of field shape, never defaults or browser-authorized identities.
U07/I0 provide `request.auth` and deployment-owned grants; U05 checks principal + profile,
then resolves the requested scope to that grant. The selector/owner cannot appear in browser
mutation JSON. Core remains the sole persistence, permission and recovery authority.
The callable client constructor also supports an existing host-configured Core client;
the socket classmethod is the concrete production adapter, tested against a real local host.

Remember JSON: `{scope, subject_key, summary, request_key, expected_version, expected_scope_revision}`.
Forget JSON omits `summary`. New explicit memories use `expected_version: 0`; deletions use
the last displayed fact's version and snapshot revision. Scope revision is a decimal string.
Writes return `{receipt, snapshot, readback, request_key}`. `snapshot: null` with
`readback: 'unavailable'` preserves a durable receipt. `receipt.applied: null` explicitly
means unknown command outcome; it is never rendered as success. Exact retries retain the
subject and request key in the mounted client. Core's revision fence can return
`version_conflict` for a duplicate old revision; no duplicate mutation or silent overwrite
is claimed. The UI presents the returned authoritative snapshot and preserves the draft.

The browser default export owns `memory`, `add-mem`, `del-mem`, `memory:refresh`, and
`memory:remember`. `add-mem` preserves the native `记住：` composer interaction. Only that
explicitly armed composer submission becomes a Core command; ordinary chat is U01-owned.
The feature uses the original `settingsPanel` renderer and native DOM/classes, decorates
the existing memory rows with actual IDs/version/time/scope, and keeps original buttons.
`memory:receipt` emits the actual adapter result for consumers; it is not a chat message.

No schema fragment or shared registration change is needed: the fixed Core already has
scoped snapshots, tombstones, scope revision CAS, and guarded MemoryService dispatch.
No edit is requested to `service_host`, tool registry, migration registry or root packages.

## Provider and request-assembly boundary

The backend patch revalidates all readable scopes in `system_prompt_block()`, clearing old
prompt state if current authority cannot be read. An acknowledged write whose readback
failed quarantines prompt injection until explicit recall reconciles missing scopes or
provider reinitialization. Existing provider assertions remain intact.

The real isolated socket test crosses lab adapter → Core host → Core store/recovery guard
and independently opened native provider → native Hermes MemoryManager →
`agent.system_prompt._memory_parts`. It proves the freshly assembled memory block drops
a withdrawn fact. It does **not** prove a previously cached full Hermes prompt is rebuilt.

C0 must compose the original PR361/368 owner candidates and confirm the actual target
Hermes host invokes fresh memory assembly on every next request. The locally available
Hermes runtime documents cached full prompts in `agent/system_prompt.py:build_system_prompt`;
provider currentness alone cannot invalidate a string already cached by the host.
U01/Hermes owner must ensure that boundary before final acceptance; do not mark full
outgoing-request or live-model deletion accepted from `_memory_parts` evidence alone.

## Reproduction and local verification

Run the commands in `tests/features/mimi_memory/REPORT.md`. The visual harness serves
unchanged read-only I0 shell assets on port 18350, this feature, a fixed **test** identity,
and a genuine temporary Core host socket/database. It is separate from the actual I0
registration/U07 session integration and never opens private stores or external models.

Rollback: C0 reverts the scoped source change normally. Existing Core data and permanent
tombstones remain authoritative; no domain data is deleted or reconstructed by rollback.
