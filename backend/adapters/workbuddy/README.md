# WorkBuddy W0 — offline adapter

Optional capability, fake verification only. Baseline: `a3b04b6684c5bc1ebcbf7da2d5ff8e6e881443c8`.
No network, paid API, application registration, browser OAuth, desktop credentials,
Core wiring or deployment was exercised. AUTH-4 and VW remain unverified.

## Host binding and protocol boundary

`WorkBuddyBinding(client_id, redirect_uri, explicit_scopes, token_store_ref,
credential_ref, authorize_url, token_url, endpoints, pkce_supported)` is exclusively
host-owned. An empty redirect disables client operations. The host must keep the
optional capability disabled until application approval and verified bindings exist.
There is no environment or filesystem credential discovery. `secret_reader(ref)`
and `TokenStorePort` are the only credential sources; only OAuth-issued token
records may be supplied. The host must not inject unofficial desktop tokens.

The only indexed platform message route is `POST /openapi/v2/localassistant/message`;
this module does not hardcode even that route. Authorization, token, query, history,
artifact and cancellation routes and provider field names have **not** been verified.
Every wire binding is injected as `Endpoint(method, url, encode, decode)` under the
internal keys `token/status/history/task/artifacts/send/cancel`. For `token`,
`Endpoint.url` must equal `binding.token_url`. Codecs are trusted host code, never
model arguments. They translate the internal shapes below to/from the actual
platform contract. Synthetic tests deliberately use invented paths and fields.

`transport.request(method, url, *, headers, data) -> TransportResponse(status_code,
body)` is synchronous and injectable; this package supplies no network transport.
The host transport must restrict destinations to reviewed endpoints, prevent
credential-bearing redirects, and avoid logging secrets, codes or request bodies.
Host decoders must allowlist public fields and never return raw credential-bearing
responses. The client additionally redacts token fields and known credential values,
returns sanitized failure gaps and does not expose provider exception text.

Internal codec inputs/outputs (these are **not claimed platform field names**):

| Operation | Input | Decoded output |
|---|---|---|
| token | OAuth grant/client parameters, optionally PKCE verifier | `access_token`, optional `refresh_token/expires_in/scope`, or `error` |
| status | empty object | allowlisted public status metadata or `gap` |
| history | `cursor` | public history/cursor or `gap` |
| task | `provider_job_id` | capability/v1 job `state`, optional `local_permission_required`, or `gap` |
| artifacts | `provider_job_id` | `artifact_refs` (host-resolved readback references) or `gap` |
| send | `text/target/workdir_ref` | `message_id`, optional sanitized `usage`, or `gap` |
| cancel | `provider_job_id` | acknowledgement or `gap`; acknowledgement is not a terminal state |

The host decoder distinguishes `device_offline`, `query_unsupported`,
`app_not_approved`, `task_not_found`, and `local_permission_required`. Missing
bindings return `endpoint_unconfigured`. Unrecognized responses stay unknown.
The host must derive artifact references from actual artifact readback, not merely
an unverified expected name or a provider success assertion.

## OAuth and minimal scopes

`begin_authorization(binding, *, scopes=None, state_store, clock,
rng=secrets.token_bytes, allow_invokable=False, ttl=600) -> AuthorizationRequest`
uses at least 32 random bytes, one-time state, the configured redirect, creation time
and a ten-minute default TTL. The standard candidate authorization parameters are
centralized in `_oauth_parameters`: `response_type/client_id/redirect_uri/scope/state`.
PKCE S256 parameters appear only when `pkce_supported=True`.
**以平台正式契约为准，AUTH-4 前核对** all parameter names, PKCE support, token client
authentication encoding and granted-scope/expiry semantics. Host token codecs can
map client authentication to the verified wire format.

Default authorization requests only `user.localassistant.readable` (READ).
Upgrading requests only `user.localassistant.invokable` (INVOKE), in a separate
flow with host `allow_invokable=True`. Combined and cloud task scopes are rejected.
Read operations require READ; dispatch/cancel require INVOKE. Extra grants are
recorded but never authorize unrelated operations. Missing granted-scope evidence
in a new grant authorizes neither operation. Refresh omission of scope retains the
previous grant, subject to AUTH-4 confirming OAuth semantics.

`complete_authorization(binding, callback_url, *, state_store, transport,
token_store, secret_reader, clock) -> CapabilityResult` rejects missing, mismatched,
expired, replayed and ambiguous state and mismatched scheme/host/explicit port/path
before exchanging code. State consumption is atomic, including rejected callbacks.
Callback errors return `needs_authorization`. Credentials remain in the token store;
the public result contains only grant/expiry metadata. `expires_at` comes from
`clock() + expires_in`; missing expiry remains `None` (unknown), with no assumed
token lifetime. HTTP authorization failures then require the user to authorize.

`TokenManager.access_token(scope)` is a private host facility, never a model tool.
Refresh uses a manager `threading.Lock` and token-store exclusive lock, persisting
refresh-token rotation before returning. An `invalid_grant` (including HTTP 400)
persists revocation; subsequent/restarted managers do not repeat refresh. The host
store must make exclusion and atomic saves effective across all processes sharing
that credential reference. Other exchange failures produce one failure per call;
there is no retry loop or automatic browser authorization.

## Approved dispatch and durable jobs

Public client operations return `CapabilityResult`:
`get_assistant_status()`, `list_history(cursor=None)`, `get_task(provider_job_id)`,
`list_artifacts(provider_job_id)`.

`send_message(approved, text, *, target, workdir_ref, approval_port, job_store,
client, clock, usage_sink=None) -> CapabilityResult` accepts only plain nonblank
strings and an approval handle containing exactly `action_id/body_hash/expires_at`.
Structured command/shell/exec/script and model-supplied host fields are rejected.
`message_body_hash(text, target, workdir_ref, expires_at, *, adapter_version='workbuddy/v1')`
returns Core-compatible `sha256:` canonical JSON hashing over those five fields.
`expires_at` and `clock()` use Unix seconds; preserve numeric representation in the
staged payload and map Core's timezone-aware expiry into the verification receipt.
Changing text, target, directory, version or expiry requires fresh approval.
`approval_port.verify(action_id, body_hash)` supplies host-only `approved`,
`binding_hash`, `expires_at`, `kind` (`explicit` or explicitly configured `standing`)
and `expected_artifact_refs`. Verification is repeated after potentially slow token
refresh and locking. This is P2 host standing permission, never inferred from text.

`WorkBuddyActions(*, approval_port, job_store, client, clock, usage_sink=None)` wraps
that dispatch function and provides `poll(attempt_id)` and
`request_cancel(attempt_id)`, both returning `CapabilityResult`.

The store persists an `Attempt` containing the shared **ProviderJob**, phase,
expected artifacts, cancellation intent and usage receipt/pending usage metadata.
The job store must implement durable atomic saves, unique action lookup,
`action_lock(action_id)` and `attempt_lock(attempt_id)` across all callers/processes.
It must retain attempts after restart, including prepared records without receipts.
All send, poll and cancel state transitions use the same attempt lock.

Before send, phase is `prepared`, provider ID is absent and job state is `unknown`.
A returned message ID becomes `accepted`, represented as capability `running`.
Timeout, missing receipt, 5xx or interrupted dispatch remains unknown. Repeat calls
return an existing attempt even after its dispatch approval expires; expiry cannot
cause a new dispatch. **Even failed jobs are never automatically resubmitted**.
`may_resubmit` is consumed only with a ProviderJob; absent receipts never become
host-confirmed non-submission. A repeat execution requires a newly approved action.

Polling queries the same provider ID and reports success only after provider terminal
success and artifact readback reconciliation. Missing expected artifacts produce
`partial` + `artifact_missing`, retaining job state running. Unsupported/not-found
queries remain unknown and never trigger dispatch. Local permission waits retain
running + `local_permission_required` and say **请在本机确认**. There is no local
permission-response method or operation binding.

Cancellation persists intent and calls the host cancel binding; it does not mark
cancelled. Only a later provider terminal poll can do that. Transport-raised
`asyncio.CancelledError` propagates without changing polled state. Async hosts must
supply their own runner; native coroutine interruption during synchronous I/O and
real process termination have not been exercised.

`usage_sink.record_once(attempt_id, record) -> usage_ref` must be idempotent in durable
storage. Missing provider usage records `{status: 'unknown', usage: None}`, not zero.
Pending usage is saved with the receipt and can be recovered by polling after a sink
failure/restart; each attempt is recorded once. Absent/failed sinks produce explicit
gaps. Unknown/uncertain submissions remain usage-unknown. Directory metadata is
always `isolation='declared_only'`; this adapter makes no technical isolation claim.

## Fake evidence and integration handoff

Run from the worktree root (no extra dependencies):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/workbuddy/tests -t . -v
```

Initial RED collected 29 tests: `Ran 29 tests in 0.058s`, `FAILED (errors=35)`
(unimplemented modules). Additional regression RED covered HTTP 400 invalid_grant,
approval expiry during refresh, disabled redirect, sink failure, Core hash format
restart usage recovery and receipt recovery after approval expiry. Final code GREEN:
41 tests, zero failures/errors/skips.
Evidence proves synthetic adapter behavior only, including an unchanged-Core
canonical-hash smoke and thread/store-lock fake concurrency.

I0 / I0-B must wire:

- `workbuddy_message` P2 approval/explicit standing and executor dispatch outside the
  Core transaction; map receipts and expiry without changing their body binding.
- JobStore ports to Core jobs and UsageSink `record_once` semantics; no M2 imports.
  Supply cross-process locks, durable state/attempt storage and private token storage.
- Reviewed official endpoints/codecs, fixed HTTPS callback, secret loader references,
  restricted service credentials/token files; configurations default off.
- MCP/registry/NAMED_TOOLS expose read status and ActionRequest creation only, never
  direct send, bearer tokens or permission answers. Deployment/ingest fences belong
  to I0-B. No shared files or dependency locks were changed; no contract change needed.

AUTH-4 still needs platform application approval, verified official contracts, READ
OAuth/read acceptance, separate INVOKE approval and a user-created test directory.
VW must verify actual task artifacts, local permission and actual file scope on the
user device. PKCE, endpoint fields, idempotency, permission-wait representation,
actual token lifetime and allowed application scopes remain unverified. In-memory
fakes do not prove database durability, process locks or production recovery.

Rollback: remove `adapters/workbuddy/`; no schema, shared configuration or deployment
changes. Workers do not commit or publish this package; the coordinator integrates it.
