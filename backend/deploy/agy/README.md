# agy gateway: Gemini 3.8 Flash via Google AI Pro

`agy` (Google Antigravity CLI, pinned **1.2.17**) is used only as an inference transport.
Hermes/DS stays the only harness. agy owns no Gmail, MCP, shell, memory or tools.

```text
┌─ 18082 agy-kr-in ─────→ KR_TEST   AssistHub → agy gateway (Gemini inference)
┤
│                                   Google Remote Control ← AGY remote daemon (Remote Workbench)
└─ 18083 agy-remote-in ─→ KR_TEST
```

- **Gateway** (`adapters/agy_gateway`): runs as `assisthub-agy`, which alone owns the Google
  login (Secret Service keyring) and `~/.gemini`. Clients can only start a session with an
  allowlisted model and a JSON schema, send turns, and close the session. They cannot supply
  argv, cwd, tools, agent or environment. Prompts go to agy on stdin, never in argv.
- **Agent** (`agent.md`): `tools: [finish]`, agy's built-in tool for submitting `--json-schema` output (with `tools: []` agy never returns `structured_output`). No `--dangerously-skip-permissions` (the gateway refuses
  to start if it appears in argv).
- **Tool calls**: when the runner offers tools, `AgyClient` asks for an envelope
  `{kind: tool_call|final, tool_call, final}`. A `tool_call` becomes the runner's `tool_calls`;
  the runner validates and executes it, as for every other provider.
- **Warm session**: one execution keeps one agy process. Later turns send only the tool
  results. A final answer closes the session.
- **Fallback**: agy quota, not logged in, or region refusal fall back to DS
  (`LUNA_FALLBACK_MODEL`) for that execution only. Timeouts and lost turns stay `uncertain`
  and are never replayed.
- **Korea upstream**: with `region_proxy` set, every agy process uses it from its first
  request; agy never talks to Google from Hong Kong. A location refusal is reported as
  `region` and falls back to DS for that execution.

## Install (VPS, root)

The login was done by hand: user `assisthub-agy` with home `/var/lib/assisthub-agy`, linger,
gnome-keyring, and `agy` logged in over SSH OAuth.

```bash
groupadd --system assisthub-agy-clients
usermod -aG assisthub-agy-clients assisthub          # each AssistHub account that calls models
install -d -m 0700 -o assisthub-agy -g assisthub-agy /var/lib/assisthub-agy/empty /var/lib/assisthub-agy/schemas
install -d -m 0700 -o assisthub-agy -g assisthub-agy /var/lib/assisthub-agy/.gemini/config/agents/assisthub-inference
install -m 0600 -o assisthub-agy -g assisthub-agy deploy/agy/agent.md \
  /var/lib/assisthub-agy/.gemini/config/agents/assisthub-inference/agent.md
install -d -m 0755 /etc/assisthub-agy
install -m 0644 deploy/agy/gateway.json.example /etc/assisthub-agy/gateway.json   # root-owned; edit binary path
cp deploy/tmpfiles.d/assisthub-agy.conf /etc/tmpfiles.d/ && systemd-tmpfiles --create assisthub-agy.conf
install -d -o assisthub-agy -g assisthub-agy /var/lib/assisthub-agy/.config/systemd/user
install -m 0644 -o assisthub-agy deploy/systemd/assisthub-agy.service /var/lib/assisthub-agy/.config/systemd/user/
```

## Verify the real protocol first (selftest)

Verified live on 2026-10-06 (agy 1.2.17, `deploy/gha/agy-stream-discover.sh`, `agy-probe.sh`):

- stdin line: `{"event": "user", "message": {"role": "user", "content": "<prompt>"}}`
  (`content` may also be a list of `{"type": "text", "text": ...}` parts);
- terminal event: `{"event": "result", "result": {"status": "SUCCESS"|"ERROR", "response",
  "error", "structured_output", "usage": {input_tokens, output_tokens, thinking_tokens, ...}}}`;
- with `--json-schema`, `structured_output` holds the validated object;
- a one-line answer costs about 12k input tokens of agy's own system prompt;
- `--agent assisthub-inference` (installed by `deploy/gha/agy-agent-install.sh`) replaces agy's
  system prompt (about 2k instead of 12k input tokens). `init` still lists agy's whole tool
  registry, but the model gets only `finish`: asked to use `list_dir`, it ran no tool step
  (checked with `tools: []` and `tools: [finish]`, `deploy/gha/agy-finish-probe.sh`).

Run this before enabling the service (add `--via-proxy` to start agy through `region_proxy`):

```bash
machinectl shell assisthub-agy@ /bin/bash -c 'cd /opt/assisthub-lean/current && \
  PYTHONPATH=core:. python3 -m adapters.agy_gateway selftest \
  --config /etc/assisthub-agy/gateway.json --model gemini-3.8-flash-medium'
```

It prints every raw agy event and the gateway's reply. A `reply: {"ok": true, ...}` with
`{"ok": true}` as the answer means the protocol matches. If not, adjust `argv` /
`input_line` in `/etc/assisthub-agy/gateway.json`; if the result field names differ, adjust
`adapters/agy_gateway/protocol.py`. The selftest output contains only the test prompt.

Then start the service:

```bash
machinectl shell assisthub-agy@ /bin/bash -c 'systemctl --user daemon-reload && systemctl --user enable --now assisthub-agy'
```

## Korea upstream (`region_proxy`)

From Hong Kong only agy is region-restricted. Gmail, Drive, Gemini and the other Google
services work directly, so do **not** add Google domains to any shared sing-box rule.
Instead give agy its own loopback inbound whose traffic all exits through the existing
`KR_TEST` outbound. Only the gateway uses it, for every agy request.

Add to the sing-box config (not in this repository; back it up, `sing-box check`, then
restart, which briefly interrupts proxied SSH/subscription users):

```jsonc
// inbounds
{"type": "http", "tag": "agy-kr-in", "listen": "127.0.0.1", "listen_port": 18082}
// route.rules — put it first so no domain rule can send it elsewhere
{"inbound": ["agy-kr-in"], "outbound": "KR_TEST"}
```

`region_proxy` in `/etc/assisthub-agy/gateway.json` is `http://127.0.0.1:18082`. Installed
2026-10-05 by `deploy/gha/agy-kr-inbound.sh`; `agy-kr-verify.sh` shows egress KR through it.
agy honours `HTTPS_PROXY` (verified: a closed proxy port makes its eligibility check fail
with `proxyconnect`). From Hong Kong agy has refused inference with "... not eligible for
Gemini Code Assist for individuals because it is not currently available in your location",
but not on every request. Eligibility also depends on the Google account itself: an account
associated with Hong Kong (policies.google.com/country-association-form) is refused even
through Korea, and an eligible account was refused for hours after a few direct requests from
Hong Kong. So never run agy, its login or a selftest without the proxy; log in with
`machinectl shell assisthub-agy@ /usr/bin/env HTTPS_PROXY=... HTTP_PROXY=... ALL_PROXY=... agy`.

## AGY Remote Workbench (Remote Control)

A headless AGY agent session connected to Google Remote Control, enabling direct control from iPad or browser without modifying the existing AssistHub inference gateway.

- **Dual-inbound topology**:
  - `18082` (`agy-kr-in`): dedicated strictly to AssistHub Gemini inference (`adapters/agy_gateway`).
  - `18083` (`agy-remote-in`): dedicated strictly to the AGY Remote Control daemon.
  - Keeps inference and interactive workbench traffic, logs, rate limits, and failure domains separated.
- **Reverse connection**: Remote Control initiates an outbound connection to Google; no new public listening ports (`0.0.0.0` or `::`) are opened on the VPS.
- **Workspace confinement**:
  - Isolation level: `UID_ISOLATION_ONLY` enforced via Linux POSIX DAC permissions for dedicated service user `assisthub-agy`. No kernel namespace or chroot sandbox is configured.
  - Daemon working directory: defaults to user `$HOME` (`/var/lib/assisthub-agy`) unless explicitly overridden with a systemd `WorkingDirectory=` drop-in.
  - AssistHub production releases (`/opt/assisthub-lean/current`) remain root-owned and read-only.
  - Core database (`/var/lib/assisthub-core`) is inaccessible to `assisthub-agy` (mode 0700 `assisthub-core:assisthub-core`).
- **Systemd persistence**:
  - Automatically discovers the user service generated by `agy remote-control start`.
  - Injects drop-in `10-proxy.conf` so the `18083` proxy environment persists across reboots and service restarts.

### Deployment scripts (deploy/gha/)

1. `deploy/gha/agy-remote-inbound.sh`: Adds `127.0.0.1:18083` -> `KR_TEST` inbound to sing-box config. Backs up config, checks syntax via `sing-box check`, and performs atomic replace with detached fallback restart.
2. `deploy/gha/agy-remote-control-install.sh`: Read-only CLI inspection (`agy --version`, `--help`), starts Remote Control under `assisthub-agy` with `18083` proxy in `/var/lib/assisthub-agy/workspaces/assisthub`, inspects generated user service, and adds proxy drop-in.
3. `deploy/gha/agy-remote-control-verify.sh`: Read-only verification enforcing tri-state `PASS | FAIL | UNKNOWN` status across network egress, inference gateway health, daemon PID/UID/environment, socket PID/UID correlation across TCP/UDP and IPv4/IPv6, sensitive file boundaries, daemon cwd, Git workspace state, and journald audit logs. Any `FAIL` or `UNKNOWN` causes a non-zero exit.
4. `deploy/gha/agy-remote-control-stop.sh`: Independently stops and unregisters Remote Control and removes proxy drop-in without touching `18082` inference.

## Switching a consumer (PR B, not this PR)

```dotenv
INTELLIGENCE_PROVIDER=agy
INTELLIGENCE_MODEL=gemini-3.8-flash-medium      # research deep: gemini-3.8-flash-high
INTELLIGENCE_FALLBACK_MODEL=deepseek/deepseek-v4-flash
AGY_SOCKET=/run/assisthub-agy/agy.sock
OPENROUTER_API_KEY=...                          # fallback only; private env file, never Git
```

Legacy `LUNA_*` names keep working; setting both spellings to different values is an error.

## Acceptance (UNACCEPTED until run on the VPS)

- [ ] `agy --version` = 1.2.17 and the gateway refuses to start on any other version
- [x] selftest returns `ok` with `gemini-3.8-flash-medium`, direct and `--via-proxy` (2026-10-06)
- [x] `--agent assisthub-inference` answers with `gemini-3.8-flash-medium` and `-high` via Korea
  on the AI Pro account (2026-10-06)
- [x] under that agent the model cannot run tools (one `list_dir` probe, 2026-10-06)
- [ ] `sudo -u assisthub cat /var/lib/assisthub-agy/...` fails: callers cannot read the token/config
- [ ] a real quota response is classified `quota` (not just the offline fake)
- [ ] keyring unlocks after a reboot without a human
- [x] `agy-kr-in` exits via KR while direct egress stays HK (2026-10-05)
- [x] the gateway uses `region_proxy` from the first request (offline test; live once enabled)
- [x] `agy-remote-in` (`18083`) exits via KR while direct egress stays HK (2026-10-08)
- [x] `18082` inference is unaffected when `18083` is added or modified (2026-10-08)
- [x] `agy remote-control status` = running under `assisthub-agy` (2026-10-08, active continuously)
- [ ] `mimi-vps` appears in Remote Control dashboard (requires user browser/device check at antigravity.google.com; AWAITING_USER_UI)
- [x] user service persists `18083` proxy environment via drop-in across restarts (2026-10-08)
- [x] no public (`0.0.0.0` / `::`) listeners opened by Remote Control (verified PID/UID socket correlation, 2026-10-09)
- [x] `assisthub-agy` cannot read `/var/lib/assisthub-core` or write to production release (UID_ISOLATION_ONLY, 2026-10-09)
- [x] Remote Control workspace confined to `/var/lib/assisthub-agy/workspaces/assisthub` (branch `dev/agy-remote-workbench`, WorkingDirectory drop-in active, verified 2026-10-09)

## Rollback

### Inference Gateway Rollback

`systemctl --user disable --now assisthub-agy` as `assisthub-agy`. No consumer uses agy until
PR B changes its env file, so stopping the gateway affects nothing else. The Google login stays
in the keyring; `agy` `/logout` removes it.

### Remote Control Rollback

Run `deploy/gha/agy-remote-control-stop.sh`. It stops the daemon, unregisters user services, and
cleans up drop-ins. The `18082` inference gateway continues running undisturbed. To revert the
sing-box inbound, restore `/etc/sing-box/config.json` from the backup created by `agy-remote-inbound.sh`.

