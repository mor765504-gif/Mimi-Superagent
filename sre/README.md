# sre — VPS operations

- `state/collect.py` — gathers host, services, deployments, configs (masked) and live health.
- `state/redact.py` — masking and the secret guard (nothing is pushed if any server secret value appears).
- `state/nodeprobe.py` — loopback self-test of every node in the u1 Shadowrocket subscription, sing-box as client.
- `state/publish.py` — writes the tree into branch `state/vps` and pushes (timer: every minute). `chats/` holds every Hermes session as Markdown plus memories and persona_state, with server secret values replaced by `<secret>`.
- `agent/alerts.py` — when 维秘 pushes to Lark and the card it sends: a problem after 10 sustained minutes, recovery after 10 stable minutes (pushed problems only), transient unit states ignored, ordinary problems held for 20 minutes after any `state/` change (VPN nodes and the gateway are not), drift only in the 09:00 digest, which is skipped when nothing is open or drifting.
- `systemd/`, `install.sh` — deployment. Tests: `python3 -m unittest discover -s tests`.

Live patrol adds to the `problems` list that `agent/alerts.py` turns into Lark cards:

- Core, drain and `hermes-gateway-*.service` must be active; failed units are reported once.
- Core's stored schema version must match `SCHEMA_VERSION` parsed from deployed `contracts.py`; unreadable versions report unknown.
- Read-only SQLite `quick_check` runs hourly, caching its result in `$SRE_STATE_HOME/quick_check.json` (default `/var/lib/sre-state/quick_check.json`). Check errors retry next minute and alert after three consecutive errors.

Overview and operating notes: [docs/areas/sre.md](../docs/areas/sre.md).
