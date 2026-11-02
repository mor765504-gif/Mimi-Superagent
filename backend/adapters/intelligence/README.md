# Disposable intelligence execution

DS owns conversation state; Luna performs disposable intelligence work; builders
alone modify the system. This package exposes only host-selected read tools and
structured results. It does not launch Codex/Claude builders, expose shell or file
mutation tools, edit repositories, deploy services, or change Hermes models.

## Subscription route

The existing `make_port` / `execute` entry points accept `LUNA_PROVIDER=codex`.
The host must explicitly configure the model and a **dedicated** OAuth file:

```dotenv
LUNA_PROVIDER=codex
LUNA_MODEL=gpt-6-luna
LUNA_REASONING_EFFORT=high
LUNA_CODEX_AUTH_FILE=/private/host/path/luna-codex.json
LUNA_FALLBACK_MODEL=deepseek/deepseek-v4-flash
LUNA_FALLBACK_REASONING_EFFORT=low
# OPENROUTER_API_KEY is supplied in the same private env file, never in Git.
# Optional LUNA_CODEX_PROXY is scoped to subscription requests and token refresh.
```

The OAuth file contains `access_token` and `refresh_token` from a separate login;
keep it owner-only, in a directory writable by its execution identity. Refresh
uses a file lock and atomic owner-only replacement. Never copy/share Hermes's
refresh token: independent refresh owners can invalidate each other's login.
The isolated launcher keeps credentials/configuration host-owned and excludes
ambient Hermes, Lark, shell and repository credentials.

Every execution starts with Luna High. Explicit subscription quota errors and
HTTP 401/403/404 fall back immediately; unavailable credentials before inference
also allow fallback. HTTP 502/503 use the existing bounded retries before DS (or
fall back if Retry-After exceeds the allowed wait). Ordinary 429 uses existing
retry/backoff and is not mistaken for quota exhaustion. Invalid requests,
refusals, uncertain execution/transport timeouts and failed usage accounting do
not trigger another provider request. Cancellation and the existing total call
budget apply before each attempt, including fallback.

Once an execution falls back, its remaining tool/repair rounds use DS. The client
factory retains no route state, cooldown, quota cache or monitor. The next
execution starts with Luna again, including concurrent users of the same client.
Each provider attempt has its own usage record/reference; if DS also fails, the
result retains the Luna fallback reason plus the terminal error. Subscription
cost stays unknown rather than being reported as a zero-priced API request.

Codex output items are collected from SSE `response.output_item.done` events as
well as the terminal response. Encrypted reasoning and function-call items are
continued only within the current Luna execution, never passed to DS or stored
as business state. The subscription endpoint does not accept a server-side
`max_output_tokens` cap: a response whose reported output usage exceeds the
host budget is rejected as partial before tools run, but this cannot cap provider
spending or validate a missing usage count. See the [OpenAI reasoning guide](https://developers.openai.com/api/docs/guides/reasoning).
DS fallback gets the explicit host schema in its prompt as well as
`response_format`, because a provider can ignore that parameter; output remains
subject to the same strict validation and one bounded repair.

## Google AI Pro route (agy)

`LUNA_PROVIDER=agy` (or `INTELLIGENCE_PROVIDER=agy`) sends inference to the local
[agy gateway](../../deploy/agy/README.md) over `AGY_SOCKET`. Models are limited to
`gemini-3.8-flash-medium` / `-high`. Tool calls come back as a structured envelope and
are executed by this runner only. One execution keeps one warm agy session. Quota,
login and region refusals fall back to `LUNA_FALLBACK_MODEL` exactly like the Codex
route; usage is recorded as `google-agy`, `subscription`, cost unknown. No consumer
uses it yet.

## Actual consumer wiring (inspected 2026-10-01)

| Consumer | Entry / configuration | Effect of this patch |
|---|---|---|
| Default `public-research` MCP | `p34_host.launcher` → private `/etc/assisthub-mcp/luna.env` → `default_research` → `SignedResearch` → `EventExecution` → `make_port` → `execute` | **Active since 2026-10-01 17:18 +08**: `codex / gpt-6-luna / high`, DS fallback `deepseek/deepseek-v4-flash` (low). Public read tools only. |
| Default `ebook-acquire` MCP | Same env loader → `default_ebooks` → `SignedEbooks` | Loads the provider env but currently does **not** construct an intelligence port. No new model consumer added. |
| Secretary school book-note / skill-draft | `SchoolBroker.runner` → `make_port`; runtime's `provider_env_file` currently points to `/etc/assisthub-core/luna-closeout.env` | Uses the shared factory if separately configured; not activated by changing the MCP env. Skill drafts are data, not autonomous publication. Existing school preflight remains OpenRouter-specific. |
| Flight source extraction | Host-injected `make_port('flight_compare')` | Pure extraction port; no new production wiring or tool grants. |
| `inspect_github` | Deterministic GitHub adapter | Does not itself call Luna. |
| Hermes main conversation (five profiles) | Existing profile model/provider configuration | Unchanged: OpenRouter DeepSeek. |

Production state (2026-10-01, [activation record](../../docs/evidence/2026-10-01-luna-codex-execution.md)):
the reviewed code runs as MCP release `8600c41e4bec-luna-8997614` (`p34-code`),
with a dedicated OAuth file that has completed a real refresh and the
`public-research` env set as above. Only that consumer changed; school, flight,
ebook and the five Hermes main models did not. Deployed-consumer checks passed
(normal Luna, injected quota → DS, next request Luna again); a real user
Lark → DS → research → reply run, and real quota exhaustion, are not yet accepted.
Roll back by restoring the backed-up `luna.env` and `p34-code` pointer, then a
graceful gateway reload; retain OAuth file, usage and research results.
