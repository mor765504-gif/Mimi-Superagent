# sre — VPS operations

- `state/collect.py` — gathers host, services, deployments, configs (masked) and live health.
- `state/redact.py` — masking and the secret guard (nothing is pushed if any server secret value appears).
- `state/nodeprobe.py` — loopback self-test of every node in the u1 Shadowrocket subscription, sing-box as client.
- `state/publish.py` — writes the tree into branch `state/vps` and pushes (timer: every minute). `chats/` holds every Hermes session as Markdown plus memories and persona_state, with server secret values replaced by `<secret>`.
- `systemd/`, `install.sh` — deployment. Tests: `python3 -m unittest discover -s tests`.

Live patrol adds to the existing `problems` list, so the current Lark alert path reports changes and recovery:

- Core, drain and `hermes-gateway-*.service` must be active; failed units are reported once.
- Core's stored schema version must match `SCHEMA_VERSION` parsed from deployed `contracts.py`; unreadable versions report unknown.
- Read-only SQLite `quick_check` runs hourly, caching its result in `$SRE_STATE_HOME/quick_check.json` (default `/var/lib/sre-state/quick_check.json`). Check errors retry next minute and alert after three consecutive errors.

Overview and operating notes: [docs/areas/sre.md](../docs/areas/sre.md).
