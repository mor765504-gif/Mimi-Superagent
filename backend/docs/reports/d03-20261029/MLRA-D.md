# MLRA-D — Linux CI runner migration audit

Original D0.3 run; deadline 2026-10-29T16:44:45Z. Requested execution setting: Terra, medium, priority; observed model, effort and tier: **UNKNOWN**. This is a cross-machine C0 handoff, not a deployment or host acceptance.

## Evidence and scope

- **OBSERVED (inherited source investigation):** isolated archive identified as `0d51edf00b04a4eb325f19853d90efbd6fec7a19`; commit time 2026-10-28T23:17:43+08:00 (2026-10-28T15:17:43Z). Investigation observation time is **UNKNOWN**; commit time is not a live observation time. The inherited investigation did not probe production or verify Git.
- **OBSERVED (local source comparison):** new baseline `fd380c685582e9cec85594aa19df72f2e7e929d8`. The named CI workflows, required-test script and `deploy/ci` have no path-level changes between the two commits. This scoped comparison does not establish whole-repository equivalence.
- **OBSERVED (shared C0 snapshot):** 2026-10-28T17:34:03Z. A GitHub Actions runner service was active/running on the sampled Linux host. This is a point-in-time service state, not proof of GitHub connectivity, registration, idle capacity, version or successful job execution. The snapshot does not establish a mapping from that service to the source labels.
- **UNVERIFIED:** current runner version, actual registration and consumers, target host and capacity, current branch protection and exact required checks, artifact retention, hosted quota, credentials availability, isolation and dependency supply. Missing facts remain **UNKNOWN**.

## Ownership, callers and dependencies

**OBSERVED (source):** C0 owns cross-machine coordination and integration; the operational service owner is **UNKNOWN**. By default, the relevant Linux jobs route via `self-hosted`, `Linux`, `X64`, `assisthub-ci`: `convergence-tests` required and Linux engineering matrix, `installed-student` installed Linux, and `public-extract` Linux matrix. A `github-hosted` dispatch input or `CI_RUNNER_MODE` variable, or a fork PR, routes these jobs to GitHub-hosted runners instead. Actual live consumers are **UNKNOWN**. `vps-run` and `org-sync` specify Mac runners; do not assume their migration.

The required job specifies Node 22, native build tools, `fs-ext`/`flock` for both spool copies, isolated Python 3.11 and listed requirements, plus a fixed UI26 checkout and read-only key. It checks clean Python startup and runs tests with `umask 0022`. The target must satisfy `deploy/ci/runner-hardening.conf` and separately verified generated production-isolation settings and production paths. The documented hardening is neither VM-level nor network isolation. No dependencies are inferred merely from other service names in the snapshot.

## Resource and disable impact

**OBSERVED (snapshot, host-wide):** 2 CPUs; load averages 2.20, 2.04, 2.18; memory 7,942 MiB total and 4,792 MiB available; swap 2,047 MiB total and 859 MiB used; root filesystem 31 GiB total, 3.6 GiB available, 89% used. These are shared-host point-in-time metrics, not runner attribution, a capacity test, or measured savings. Runner-specific sustained CPU, memory, disk and utilization are **UNKNOWN**.

**PROPOSED impact assessment:** disabling the runner before an equivalent route is proven can leave matching Linux jobs queued or unavailable and delay required checks. Actual affected jobs and branch protection are **UNVERIFIED**. Do not stop, migrate or delete production resources under this audit.

## Acceptance and rollback

**OBSERVED (historical evidence):** `deploy/ci/README.md` records a real PR on 2026-10-04 at `506868b0eb1a48d59840defcfca8c200526f7afe`: Linux required and Linux/macOS engineering passed. Hosted fallback routing was retained and lint-checked; quota- or billing-dependent hosted execution was **NOT_RUN**. This does not validate either current baseline or a new host.

**PROPOSED acceptance:** C0 first verifies current branch protection, exact check names, runner identity, target isolation and capacity, dependency and key availability, and a migration window. On an explicitly authorized target and fixed candidate, run a real PR and record runner identity, required and Linux engineering checks, installed-student's five checks, public-extract's ten checks, permitted skips, cross-platform dependencies and restricted synthetic diagnostic artifacts. Verify Mac workflows remain unaffected. Preserve existing gates; do not replace them with renamed or weakened checks. Unrun checks are `NOT_RUN`. Migration and its acceptance are **NOT_RUN**; full host acceptance is **UNVERIFIED**.

**PROPOSED rollback:** the source README describes setting `CI_RUNNER_MODE=github-hosted`, cancelling queued jobs and retriggering, subject to actual hosted quota/billing; restore self-hosted routing by removing the variable or setting it to `self-hosted`. Any later runner removal requires separate authorization and identification of the exact CI service, while preserving production accounts, data and checkout. Reverting workflow code does not uninstall a service. None of these actions was performed.
