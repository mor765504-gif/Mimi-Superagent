# AssistHub self-hosted CI

`convergence-tests` preserves the required Linux suites and engineering Linux/macOS
matrix. Same-repository PRs and existing main/area/claude pushes default to:

| Runner | Required labels | Service |
| --- | --- | --- |
| `assisthub-vps-linux-x64` | `self-hosted`, `Linux`, `X64`, `assisthub-ci` | systemd, dedicated `assisthub-ci` account |
| `assisthub-mac-arm64` | `self-hosted`, `macOS`, `ARM64`, `assisthub-ci` | launchd user service |

Linux installation: `/opt/assisthub-ci`; Mac: `/Users/Shared/assisthub-ci`.
The runner binaries were downloaded from GitHub's repository runner-downloads API
and checked against its SHA-256 digests. Initial version: 2.337.0; automatic updates
remain enabled. Registration uses short-lived repository registration tokens in
memory/environment, not command arguments, logs, or Git. Runner credential files
remain in the owner-only installation directories; never archive these in Git.

## Routing and fallback

- Actions → convergence-tests → Run workflow → `runner_mode=github-hosted` runs
  the preserved suites on `ubuntu-latest` and `macos-latest` for an outage or a
  clean-environment check. Select the branch to test.
- For subsequent automatic events, set repository Actions variable `CI_RUNNER_MODE`
  to `github-hosted`. Delete it (or set `self-hosted`) to restore self-hosted routing.
  The emergency repository variable takes precedence over the dispatch choice.
- Offline runners cause matching jobs to queue; fallback is **manual**, not
  automatic. Changing the variable does not migrate an already queued job: cancel
  it and dispatch a fresh run. GitHub-hosted execution still needs available quota
  or billing; this migration does not change billing settings.
- Fork PRs use GitHub-hosted runners. Persistent runners are for trusted repository
  code only. This workflow condition is not a security boundary against collaborators
  who can edit workflows; do not grant untrusted users write access to this repository.
- Push and PR events use the same source-repository/branch concurrency group and
  `cancel-in-progress: true`; newer runs supersede older work, including queued work.
- Existing feature branches must incorporate this workflow change to stop using
  their old GitHub-hosted configuration. Main merging alone does not rewrite them.
- The independent `vps-run` deployment workflow runs on `assisthub-mac-arm64` (no hosted
  minutes). It keeps its deploy key and ssh config in `$RUNNER_TEMP`, never `~/.ssh`. Its
  `cancel-in-progress: false` avoids interrupting production deployment mid-script.

## Host operation and isolation

Linux service: `actions.runner.mor765504-gif-assisthub.assisthub-vps-linux-x64.service`.
Use `systemctl status/start/stop` for this service only. It is enabled at boot.
The dedicated account has no sudo or Docker group membership. The installed
systemd drop-ins include [runner-hardening.conf](runner-hardening.conf): 1.5 CPUs with a 10 ms quota period,
2 GiB maximum memory, low CPU/I/O priority, read-only system, private temporary
files, no privilege escalation, and writes limited to the runner, tool cache and
its own home. An installation-generated `production-isolation.conf` masks existing
production `/opt` installations, AssistHub data and secret directories, and Docker/
PostgreSQL sockets. Reassess isolation when adding production paths. This is host
hardening, not a VM-grade sandbox or a network isolation boundary.

Mac service: `actions.runner.mor765504-gif-assisthub.assisthub-mac-arm64`.
From the Mac installation directory, use `./svc.sh status/start/stop`.
This is GitHub's launchd **user** service: it resumes after that user logs in;
it cannot serve work while the Mac sleeps, is offline, or the user is logged out.
It executes trusted tests as the current Mac user and is not isolated from that
user's files. It does not prevent sleep or change system power settings.

Each job creates a virtual environment under `RUNNER_TEMP`, preventing pip installs
from altering the system or production interpreter. Checkout uses
`persist-credentials: false`. GitHub handles runner temporary-directory cleanup.
On both self-hosted systems, the SHA-pinned Astral setup-uv action installs
relocatable Python 3.11 inside the runner tool cache. This avoids macOS's privileged
`/Users/runner/hostedtoolcache` requirement and Linux shared-library failures in
environment-scrubbed subprocesses. A clean-environment startup preflight protects
this requirement. Hosted execution retains setup-python. Test steps explicitly
use hosted-style `umask 0022` for synthetic permission fixtures; the service default
remains `0077` and the installation/credential modes remain `0700`/`0600`. The short
CPU quota period limits scheduling stalls in real subprocess/acknowledgement tests.
Python tool caches and checkouts persist; monitor free disk periodically.

Official service-management reference:
https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/configure-the-application

## Rollback

Set `CI_RUNNER_MODE=github-hosted` first and cancel/re-dispatch any queued runs.
Stop only the two named CI services, then remove the runners through repository
Settings → Actions → Runners and uninstall their service with `svc.sh uninstall`.
Do not remove production accounts/data or reset the existing repository checkout.
Reverting the workflow commit restores the original hosted routing, but does not
uninstall services. Keep the fallback within the account's actual billing limits.

## Acceptance — 2026-10-04

Tested workflow/code baseline: `506868b0eb1a48d59840defcfca8c200526f7afe`.
Later documentation commits do not replace this tested baseline.

[Real PR workflow run](https://github.com/mor765504-gif/assisthub/actions/runs/37198988967):

| Job | Actual runner | Result |
| --- | --- | --- |
| required | `assisthub-vps-linux-x64` | PASS: 14 suites, 1,860 passed, 24 existing allow-listed optional skips, zero failures |
| engineering (ubuntu-latest) | `assisthub-vps-linux-x64` | PASS: 207 passed, zero skips/failures |
| engineering (macos-latest) | `assisthub-mac-arm64` | PASS: 207 passed, zero skips/failures |

- GitHub API confirmed both runners online with the labels above. Both services
  were stopped/started and reconnected; Linux boot enablement and Mac `RunAtLoad`
  were verified. No host reboot or Mac sleep/wake test was performed.
- VPS filesystem isolation and effective CPU/memory limits were inspected in the
  running service; no sudo/Docker membership. Installation directories are 0700,
  runner credential files 0600, and registration tokens are absent from `.env`.
- Same-branch [duplicate push run](https://github.com/mor765504-gif/assisthub/actions/runs/37198985182)
  was cancelled while the PR run completed: concurrency cancellation exercised.
- actionlint and scoped diff/credential checks passed. Hosted fallback routing is
  retained and lint-checked; paid/quota-dependent hosted execution was not exercised.
- Initial setup exposed macOS system-path permissions, Linux Python shared-library
  dependencies in scrubbed environments, fixture umask assumptions, and CPU quota
  scheduling stalls. The final acceptance above uses the corrected environment;
  no product tests, assertions, optional-skip list, or product source were changed.
