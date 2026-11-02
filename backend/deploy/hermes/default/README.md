# Default profile: P8 subscription tools

> **2026-10-01 (user decision, convergence):** the three write tools `record_subscription`,
> `record_subscription_observation` and `manage_subscription_reminder` are suspended from the
> Core MCP surface (`ALLOWED_TOOLS`); only `get_subscriptions` is exposed. The text below is the
> original P8 wiring note and no longer describes the exposed set.

At baseline `e949810`, the main secretary profile already receives these tools
through the existing Core MCP server:

- `get_subscriptions`
- `record_subscription`
- `record_subscription_observation`
- `manage_subscription_reminder`

Repository evidence:

1. [Subscription specs](../../../core/assisthub_core/subscriptions/tools.py) define
   exactly those four names.
2. [Core exposed tools](../../../core/assisthub_core/tools/__init__.py) append them;
   [MCP server](../../../core/assisthub_core/tools/mcp_server.py) appends their specs
   to `tools/list` and accepts `tools/call` for exposed names.
3. [Core registry](../../../core/assisthub_core/tools/registry.py) implements the read
   and all three commands. The stdio bridge forwards calls to that single writer.
4. [Main configuration sample](../../../core/hermes_config.sample.yaml) registers
   `mcp_servers.assisthub-core` and enables `mcp-assisthub-core` under
   `platform_toolsets.feishu`. It has no Core MCP `tools.include`/`tools.exclude`
   filter, so all four are included. Server-key spelling determines the toolset;
   use the actual configured key rather than creating a second server.
5. [Persona profile mapping](../persona/profiles.json) selects `default`'s persona;
   `include_entry_ids` filters persona text, not tools. Its capability reference
   points to `state/vps:state/apps/hermes/default/config.yaml`.

The locally cached `origin/state/vps` commit `a810b967c7824b3c95ab57d2fea0a093f6a5a4ec`
(2026-09-30 14:40:55 +08:00) also registers `assisthub-core`, enables its Feishu
toolset, and has no per-server tool filter. This is dated repository evidence;
P8-WIRE did not inspect the running gateway or access production.

No whitelist change is needed for those configurations. The
[link-intake sample](../link-intake/config.sample.yaml)'s `include: [get_context]`
belongs to a different profile and must remain restricted.

If the deployment owner finds an additional allowlist in the live **default**
configuration, append the four names to that server's existing list, retaining
the other names. The YAML path is `mcp_servers.<actual-core-server-key>.tools.include`,
not a top-level `tools.include`. For the tracked server key, the additions are:

```yaml
mcp_servers:
  assisthub-core:
    tools:
      include:
        # Keep every existing entry and append:
        - get_subscriptions
        - record_subscription
        - record_subscription_observation
        - manage_subscription_reminder
```

This is a conditional list patch, not a replacement profile. Remove these four
names from any `tools.exclude` list as well. Preserve command, args, environment,
other servers, and platform toolsets. If no filter exists, leave it absent.
No credentials belong in this document or in a committed configuration. A real
configuration change needs the default gateway's MCP session reloaded; this
documentation alone requires no gateway restart.

Local verification used the actual MCP stdio `tools/list` response and compared
the four names with `IMPLEMENTED_TOOLS`. It establishes repository reachability,
not live Hermes invocation or phone receipt.
