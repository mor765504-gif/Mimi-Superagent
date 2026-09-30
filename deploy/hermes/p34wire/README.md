# P34-WIRE launch fragments (host integration still required)

`secretary-p3.fragment.yaml` adds P3 to secretary; `frugal-p34.fragment.yaml`
adds P3/P4 to frugal. These use JSON syntax, which is valid YAML, like the existing
school template. Merge each `mcp_servers` entry into the chosen profile and append
its exact `mcp-*` toolset to the existing platform allowlist. **Do not replace an
existing profile or its toolsets with a fragment.** Existing flight/school tools and
plugins must be preserved. No terminal, generic web tool or Core admin MCP is added.

The fragments are not directly usable in production: `assisthub_p34_host` is an
explicit, NOT PROVIDED host dependency. `host_bootstrap.sample.py` documents the
factory shape and deliberately raises until its host resolver is implemented.
It is not a working authenticated gateway/plugin or a network transport. Existing
`frugal_ingress` supports flight-compare only and does not fill this P3/P4 gap.

The factory `module:callable` receives keyword arguments `socket_path`, `scope`,
and `env` (only selected-provider P2 keys). It returns
`adapters.resources.mcp_bootstrap.StdioBinding(handler, trusted_ingress)` with the
canonical P3/P4 handler class. `trusted_ingress()` is called for each parsed stdio
message with **no model arguments**; it must resolve the current authenticated
event/scope and stable idempotency key out of band, or return `None`. No fixed env
message ID, JSON-RPC ID, model JSON key, or generated UUID provides authentication.
Absent callback/factory fails startup; callback returning `None` leaves mutations
closed. Core scopes remain host-owned. Profile `--scope` is not authorization.

The host must still supply P2 trusted context/cancellation and durable usage sink,
P3 GitHub HTTP and DNS/redirect-safe known-URL text ports, P4 source/metadata,
download/resolver/temp and document upload/send/readback ports, plus worker-socket
access and Core profile/chat bindings. P4's current service uses deterministic
identity merging; optional P2 entity resolution needs an explicit host/source
binding. This package does not wire it automatically. See the sample contracts.

Root exports only the selected provider configuration from its existing env into
a new private staging file, then installs it as `/etc/assisthub-mcp/luna.env`.
Keep `/etc/assisthub-core/luna.env` and its directory unchanged. Give only the NEW
directory `root:hermes 0750` and env `root:hermes 0640`. Do not add Hermes to the
Core credential group or load this env into the whole Hermes gateway.

`python -m adapters.intelligence.stdio_env export --source SOURCE --output NEW`
reads literal `KEY=value` lines (optional matching outer quotes, full-line
comments); it executes no shell syntax, escapes or substitutions. Root source may
contain other keys. Export filters those and inactive-provider keys, defaults a
missing source `LUNA_PROVIDER` to existing OpenRouter behavior, and emits the
explicit selector. Output must not already exist and is created mode `0600`.
Shell dotenv expressions/inline comments are not interpreted.

The launcher `...stdio_env launch --env-file FILE --server public-research|ebook-acquire
--bootstrap MODULE:FACTORY --host-path DIR --socket SOCKET --scope secretary|frugal`
rejects symlinks, nonregular files, group writes/world access, extra/inactive keys,
invalid model/provider settings and missing required fields. It then `execve`s the
same Python into the MCP with selected P2 keys and a fixed runtime environment;
ambient gateway credentials, session IDs, proxies and Python injection variables
are not copied. `DIR` and the release/Python must be trusted, root-owned and not
Hermes-writable. Validate OS ACLs separately; mode-bit checks are not an ACL audit.

P4 requires Python >=3.9 and existing `pypdf==6.14.2` from
`adapters/ebook_acquire/requirements.txt` (version unchanged). Its startup fails
clearly on missing/different pypdf, before serving MCP. Bare `-m` now exits with
`host_bootstrap_required` instead of silently succeeding; an uninstalled factory
reports `host_bootstrap_unavailable`. Error boundaries suppress private host details.

P3 exposes only the existing three MCP orchestration/read tools. Its P2 public
registry is `search_repositories` (public GitHub) and `fetch_public_text` (known
URL), depending on provided ports. There is no generic web search transport or
provider plugin. Every research result reports
`capabilities.web_search={availability: unavailable, reason: web_search_unavailable}`.
With no execution transport, `WebAdapter(None)` returns Core-compatible
`status=unknown`, top-level `availability=unavailable`, fixed reason/gap and no
usage. A successful known-URL/GitHub investigation retains its existing status;
the capability marker does not unconditionally downgrade it.

The local handoff `.private/p34wire/RETURN.md` records actual tests, socket blockers,
proposed install/restart steps and rollback. No production actions were performed.
