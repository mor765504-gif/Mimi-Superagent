# sre — VPS operations

- `state/collect.py` — gathers host, services, deployments, configs (masked) and live health.
- `state/redact.py` — masking and the secret guard (nothing is pushed if any server secret value appears).
- `state/nodeprobe.py` — loopback self-test of every node in the u1 Shadowrocket subscription, sing-box as client.
- `state/publish.py` — writes the tree into branch `state/vps` and pushes (timer: every minute). `chats/` holds every Hermes session as Markdown plus memories and persona_state, with server secret values replaced by `<secret>`.
- `agent/alerts.py` — when 维秘 pushes to Lark and the card it sends: a problem after 10 sustained minutes, recovery after 10 stable minutes (pushed problems only), transient unit states ignored, ordinary problems held for 20 minutes after any `state/` change (VPN nodes and the gateway are not), drift only in the 09:00 digest, which is skipped when nothing is open or drifting.
- `systemd/`, `install.sh` — deployment. Regression command and overlay instructions are below.

Live patrol adds to the `problems` list that `agent/alerts.py` turns into Lark cards:

- Core, drain and `hermes-gateway-*.service` must be active; failed units are reported once.
- Core's stored schema version must match `SCHEMA_VERSION` parsed from deployed `contracts.py`; unreadable versions report unknown.
- Read-only SQLite `quick_check` runs hourly, caching its result in `$SRE_STATE_HOME/quick_check.json` (default `/var/lib/sre-state/quick_check.json`). Check errors retry next minute and alert after three consecutive errors.

Historical operating observations and rollback commands are preserved in the [dated area archive](../docs/history/guidance-20261111/nested/original/docs/areas/sre.md).

Offline agent overlay (no Core release or migration)

`sh sre/install.sh --agent-only` installs/replaces `/usr/local/lib/sre/agent/`,
only `state/{collect,nodeprobe,redact}.py` under `/usr/local/lib/sre/`, and
`/etc/systemd/system/sre-agent.service`, then
reloads systemd and restarts only the agent. It never clones GitHub, checks a
state deploy key, enables/restarts the state timer, replaces its `publish.py`,
or touches Core. All other existing `state/` files remain in place, including
the publisher invoked by `sre-state.service`. Run as root after
provisioning the notification environment and checking existing service drop-ins.
Do not run the full installer or `deploy/gha/convergence.sh` for this overlay.

The source overlay may contain only these files, retaining their relative paths:

- `sre/install.sh`, `sre/agent/*.py`, `sre/state/{collect,nodeprobe,redact}.py`,
  `sre/systemd/sre-agent.service`;
- `adapters/__init__.py`;
- `adapters/notify/{__init__,factory,outbox,lark}.py`;
- `adapters/lark_status/{__init__,lark}.py`.

The notification import closure uses only the Python standard library. The
installer deliberately omits Core, P34, Lark CLI/cards/views and Hermes code.
Python resolves `adapters` from the installed daemon's own script directory;
no release-wide `PYTHONPATH` or Core schema upgrade is needed. Python 3.11 or
newer is required. The overlay can sit alongside the old production release.

`sh sre/install.sh --agent-only --destdir /absolute/staging/root` exercises the
same directory layout without service operations. Staging is useful for package
inspection; for an existing host use the live installer so its backups capture
the actual previous installation. An inherited `DESTDIR` (even empty) is rejected
unless `--destdir` is explicitly supplied; the explicit option takes precedence.
Before replacing a changed payload, the scoped installer keeps the old agent
directory, just the three state import files, and the unit in a private
`/usr/local/lib/sre/rollback.*` directory and points `previous` to it. An identical
rerun preserves that pointer. `sh sre/install.sh --rollback-agent` restores it
and restarts the agent, while retaining both snapshots. State rollback restores
only those three files (removing any that were absent before installation);
it preserves the current publisher and every unrelated state file, including
updates made after the overlay. Failed source staging
leaves the existing installation intact. Notification env files, unit drop-ins,
spool data and `/var/lib/sre-agent` approval/audit state are outside these code
snapshots. A restart loses pending in-memory approvals; request a new code.

Provision `/etc/sre-agent/notify.env` (root-owned, mode 0600) with:

```ini
ASSISTHUB_NOTIFY_BACKEND=wecom
ASSISTHUB_WECOM_OUTBOX=/var/spool/assisthub/wecom-outbox
```

For WeCom, the daemon does not read `FEISHU_*` environment variables; backend
selection does not depend on Feishu. The approval path `scrub()` →
`collect.load_guard()` does read secret values from `/home/hermes/.hermes/.env`
and `/home/hermes/.hermes/profiles/*/.env`, including `FEISHU_APP_SECRET`, to
redact those values.
This is independent of backend selection. The daemon writes `to=owner`;
the gateway, not this service, needs
`ASSISTHUB_WECOM_OWNER_USERID`, `WECOM_BOT_ID` and `WECOM_SECRET` in its existing
configuration. The gateway's `wecom_outbox` consumer must already support the
v1 `sensitive` contract. Enqueue success is not delivery success. Approval
summaries mask known server secrets before entering the WeCom spool, while the
six-digit code remains deliverable. `sensitive=True` makes the consumer replace
the terminal `sent/failed` body with `{"redacted": true, "length": N}`.
At the end of installation, a missing `notify.env` or missing
`ASSISTHUB_NOTIFY_BACKEND` assignment prints a `WARNING`: the backend falls
back to Lark and approvals are disabled unless Lark credentials are configured.

For backend rollback keep the installed code and set
`ASSISTHUB_NOTIFY_BACKEND=lark`, with `FEISHU_APP_ID`, `FEISHU_APP_SECRET`,
`FEISHU_DOMAIN` (optional; default `lark`) and
`ASSISTHUB_NOTIFY_LARK_OWNER_CHAT_ID` in the same root-owned, mode 0600
`/etc/sre-agent/notify.env` loaded by the unit. This is where the agent's Lark
rollback `FEISHU_APP_SECRET` belongs; WeCom bot credentials remain in the gateway.
Restart the agent.
The existing Lark text/card transport remains installed. Code rollback is
separate and restores the old agent, three state import files and unit,
including any old defects.

Spool permissions

The unit explicitly retains `User=root`, `Group=root`, with `UMask=0007`.
This is required by its existing privileged L1 operations and socket ownership.
With normal root capabilities it can traverse the core-owned 2770 parent, write
`wecom-outbox/tmp` and `new`, and assign the envelope's group to the spool root's
group. No `setfacl` or supplemental group is needed for this identity. The
installer prints a reminder and does not change shared spool ownership or ACLs.
Check effective `User`, `Group`, capability limits and all drop-ins on deployment;
a non-root override is not a supported full-daemon configuration.

If the outbox is absent, the deployment session should provision it, preserving
`/var/spool/assisthub` as `assisthub-core:assisthub-core` mode 2770:

```sh
install -d -o assisthub-core -g assisthub-core -m 2770 \
  /var/spool/assisthub/wecom-outbox \
  /var/spool/assisthub/wecom-outbox/tmp \
  /var/spool/assisthub/wecom-outbox/new \
  /var/spool/assisthub/wecom-outbox/sent \
  /var/spool/assisthub/wecom-outbox/failed
```

Use that command only to provision missing directories; inspect existing
permissions and ACLs before changing them. The gateway user must also have
access to the parent and spool group. For a separately authorized non-root
producer, use `SupplementaryGroups=assisthub-core` (plus the actual outbox group
if different), or grant narrowly scoped ACLs using its actual account:

```sh
: "${SRE_RUN_USER:?set the actual producer account first}"
setfacl -m "u:${SRE_RUN_USER}:--x" /var/spool/assisthub
setfacl -m "u:${SRE_RUN_USER}:rwx" \
  /var/spool/assisthub/wecom-outbox \
  /var/spool/assisthub/wecom-outbox/tmp \
  /var/spool/assisthub/wecom-outbox/new
```

ACLs alone do not permit `fchown` to the spool group: that producer must also
belong to the actual outbox group. Pre-create `sent/failed` for the constructor.
These permissions do not grant the remaining root-only SRE operations.

From the repository root, run SRE regressions with:

```sh
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s sre/tests -v
```

The installed-layout tests copy code only under `sre/tests/`, invoke the real
installer with explicit `--destdir`, and import/start the installed daemon in an
isolated child with networking and host service operations disabled. They cover both
backends, no `FEISHU_*` environment reads on the WeCom path, approval envelope
redaction with a synthetic guard, minimal source packaging, idempotency,
rollback preserving `publish.py` and unrelated state files, rejection of inherited
`DESTDIR`, missing-backend warnings and failed staging. The synthetic guard
avoids reading host profile `.env` files in that test; production reads them
for redaction as described above. Consumer archive tests use
a fake adapter; they do not prove live WeCom delivery or Linux UID access.

## Private state mirror and authority

`state/vps` retains its specifically authorized private mirror scope, including Hermes session Markdown, memories and persona state. Only the VPS publisher writes this branch with its dedicated key. This exception does not authorize other private content or public export. Server secret values are replaced by `<secret>` in the authorized conversation exports. Configuration scanning rejects secret matches, retains salted HMAC change indicators and records refused filenames. Keep branch visibility and the original consumer scope.

Loopback node probes establish server-side paths only. L1 operations remain daemon allowlisted and approval-gated. Approval codes are delivered directly to the owner, single-use, ten-minute expiry, invalidated after three errors. L2 code/routing and L3 credential/network/data operations remain outside that agent's tool authority. Persona content cannot expand it. Retain action receipts, audit state and the rollback boundaries above. Dated deployment observations in the archive do not establish current service health.
