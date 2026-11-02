# U07 attempt5 — C0 Linux test harness / I0 integration contract

Fixed supplied lab `336f59208180da5a3a29b1defdef2101dd0f799c`, backend
`9696186e806775b7ca03746ff00e36e13dcccbb6`, existing lab PR6. These are C0's
input labels, not independently verified Git heads. No backend product delta.
This supplements `I0-native-bridge-a4.md` only for isolated test identity setup.
Do not reinterpret the retained a4 account-membership preflight failure as a
product failure. C0 retains that original Linux log as private evidence.

## Exact C0 execution command

Run from the supplied candidate copy on Linux, using existing service metadata
and Python 3.11+. Replace the uppercase values; do not enter credentials or
production host details. Both units must be explicit canonical `.service` IDs.

```sh
sudo env HERMES_USER=EXISTING_HERMES_SERVICE_USER \
  CORE_USER=EXISTING_CORE_SERVICE_USER \
  HERMES_UNIT=EXISTING_HERMES_UNIT.service \
  CORE_UNIT=EXISTING_CORE_UNIT.service \
  HERMES_GROUP=EXPECTED_HERMES_PRIMARY_GROUP \
  CORE_GROUP=EXPECTED_CORE_PRIMARY_GROUP \
  STOP_FILE=/ABS/C0_HOME/.control-plane/failover/STOP_REQUESTED \
  PYTHON=/ABS/PYTHON_3_11_OR_NEWER \
  bash /ABS/U07/tests/features/connections/stage_cross_uid_linux_a4.sh
```

`HERMES_GROUP`/`CORE_GROUP` are expected **primary** groups, defaulting to each
account's primary group when omitted. They are checked against systemd's Group
(empty Group means the account primary group) and all four `/proc/PID/status`
Gid values. They do not supply supplementary privileges. Shared group remains
the existing `assisthub-notify`; it must occur in each actual process's Groups
or primary Gid. No new memberships are established.

The only systemctl command is read-only `systemctl show --no-pager --all
--property=Id,LoadState,ActiveState,MainPID,User,Group,SupplementaryGroups -- UNIT`.
The proof validates exact Id, loaded/active state, nonzero MainPID > 1, expected
User/Group, all real/effective/saved/filesystem Uid/Gid values and actual Groups.
It brackets each snapshot with repeated unit metadata, proc identity and proc
starttime reads. Missing, malformed, mismatched or changing metadata fails closed.
No PID supplied by the caller and no arbitrary supplementary group list is used.

Preflight occurs before staging. The coordinator then makes a fresh verified
snapshot before children run, rechecks it before/after server startup, before/
after each client, and after server shutdown. Any PID, starttime, configured
identity or runtime group change invalidates the run; rerun with a fresh stage.
`subprocess` drops each isolated child's supplementary groups, primary GID and
UID to the verified runtime values before exec. Child UID/GID checks and actual
reported group comparisons remain mandatory. Root only stages, launches and
collects; the bridge must run as the existing non-root Hermes UID.

Without either unit variable the original account-membership mode remains;
both accounts must have the shared group in `os.getgrouplist`. Supplying just one
unit is an error. Do not use account mode to infer systemd's runtime memberships.

Every execution uses a fresh `/tmp/u07-a4.XXXXXX` directory (existing script name
and prefix retained). It installs only a new isolated config, IPC namespace and
test tools; original data and evidence stay intact. Config remains private
Hermes `0700/0600`; IPC remains Hermes/shared `02710`, socket `0660`.

Expected evidence: `evidence/receipt.json`, `server.log`, `allowed.log`,
`denied.log`; receipt includes exact child commands/exits, fixed file hashes,
verified runtime snapshots, source mode and completed identity checkpoints.
Core client must observe the Hermes UID via genuine Linux `SO_PEERCRED`, connect/
disconnect/read back, and exit 0. Hermes UID used as a client must be rejected
with `wecom_bridge_peer_denied`, including a forged Core UID payload, although
that UID owns the socket and has the shared group. Namespace access never grants
peer authorization. Every child and server must exit 0, and shutdown must unlink
only the fresh endpoint. A failed identity checkpoint cannot produce PASS.

## I0 ownership and evidence boundary

No Core/Hermes product change, schema registration, shared root, middleware or
migration edit is required for this harness repair. I0 retains the exact a4
product contract: Hermes-private config, explicit `[CoreUID]` allowed clients,
independent `[HermesUID]` trusted server list, existing shared GID, and separate
private config/shared IPC directories. I0 owns shared auth/mounting/registration,
current host grants and actual source bindings. Existing native lifecycle and
Bili installed-method/grant contracts in `I0-native-bridge-a4.md` remain intact.
Do not change production identity assignments, services or product bridge to
make this test pass; no account/group/service mutation or SSH is authorized.

Local a5 metadata fixtures prove harness validation only; they are not Linux or
provider evidence. The Linux protocol harness still uses a **fixture native
adapter**. Genuine C0 Linux cross-UID execution, subsequent independent Luna High
review and I0's final real composed candidate remain separate gates. Full native
lifecycle, current consumer/grant/readback and final acceptance are not proven by
the isolated protocol proof. No self-final acceptance or STATE edit.

Rollback: restore only these two harness scripts from `a5-baseline/` or apply a
scoped inverse of `harness-a5.diff`; retain prior reports/logs and all data. Stop
only this run's isolated children before optional scoped stage cleanup. Never
remove old evidence, production endpoints, accounts or services.
