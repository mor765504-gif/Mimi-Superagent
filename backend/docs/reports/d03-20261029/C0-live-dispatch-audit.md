# D0.3 Mac dispatch audit — original run continuation

Observed process snapshot: `2026-10-28T20:09:26.658922+00:00`. This is a bounded observation, not a promise that completed workers remain active.

Original run: `d03-01a18354-8d49-7063-bea7-c282abf4b23d`. T0: `2026-10-28T16:44:45Z`; deadline: `2026-10-29T16:44:45Z`; `AUTO_RESUME=false`. Original desktop controller/worktree retained. Controller epoch remains UNKNOWN pending actual protected host binding. No new controller, clone, run ledger, deadline or worker worktree was created.

## Findings from the actual host

The active Mac launcher is the existing `~/.control-plane/bin/dispatch.sh`, launching independent headless `codex exec` with `features.multi_agent=false`. It does not invoke this repository's P1/P5 capacity policy or `choose_ready()`. Thus the repository's six-worker cap is a real source constraint but does not explain this observed execution path. Published GitHub issue reports are not evidence of a unique local cause.

A launcher lifetime test reproduced a separate local problem: a same-session background child disappeared after the launching tool session ended. A child started with Python `subprocess.Popen(..., start_new_session=True)` survived that boundary. The actual dispatch wrapper was changed to run the same existing shell turn in that detached session, retaining stdin closure, routing, output/log and registry locations. The bounded real worker crossed the launcher exit and returned `LIFETIME_OK`; a separate native resume probe returned `RESUME_OK`. These demonstrate launcher lifetime/resume, not scheduler admission or automatic desktop succession.

At `2026-10-28T18:14:28Z`, the run recorded 36 unique actual codex worker PIDs, 31 with work progress and five in startup. Those are historical observations, not current workers. At `2026-10-28T20:06:17Z`, host observation found zero live D03 codex exec processes; six strict-v2 receipts still said RUNNING although result files had returned. C0 reconciled those six to WORKER_DONE, retaining previous attempt IDs/results. A returned attempt does not establish package acceptance.

C0 then dispatched 31 next unproved package actions in the original existing worktrees. At the snapshot below, all 31 had distinct non-zombie codex executable PIDs and matching output paths, separate from wrapper PIDs. Subsequent bounded log review found work/tool output for 30; F01 was alive but retrying network startup and is not counted as working merely for having a PID. No duplicate was launched while it remained alive. MLRA-B/C/D/E/F had completed bounded report review and were awaiting C0 publication, so five repetitive audits were not launched to pad the worker count. MLRA-A owns only assembly of the already-reviewed report bundle.

## Process identities at the snapshot

| Responsibility | Actual codex PID | Detached process group | Observed process start, host local time |
|---|---:|---:|---|
| P00 | 9533 | 9530 | Thu Oct 29 04:08:51 2026 |
| S01 | 9547 | 9544 | Thu Oct 29 04:08:51 2026 |
| T01-P | 9561 | 9558 | Thu Oct 29 04:08:51 2026 |
| T01-H | 9616 | 9611 | Thu Oct 29 04:08:51 2026 |
| F01 | 9726 | 9723 | Thu Oct 29 04:08:51 2026 |
| F02-P | 9921 | 9918 | Thu Oct 29 04:08:51 2026 |
| F02-R | 10022 | 10019 | Thu Oct 29 04:08:52 2026 |
| F02-J | 10146 | 10120 | Thu Oct 29 04:08:52 2026 |
| F02-Q | 10341 | 10338 | Thu Oct 29 04:08:52 2026 |
| F03-D | 10555 | 10506 | Thu Oct 29 04:08:52 2026 |
| F03-Q | 10587 | 10584 | Thu Oct 29 04:08:53 2026 |
| M01-E | 10668 | 10641 | Thu Oct 29 04:08:53 2026 |
| M01-P | 10794 | 10766 | Thu Oct 29 04:08:53 2026 |
| M01-D | 10897 | 10891 | Thu Oct 29 04:08:53 2026 |
| M02-T | 11000 | 10997 | Thu Oct 29 04:08:54 2026 |
| M02-N | 11096 | 11077 | Thu Oct 29 04:08:54 2026 |
| M02-C | 11176 | 11173 | Thu Oct 29 04:08:54 2026 |
| M03-T | 11272 | 11268 | Thu Oct 29 04:08:54 2026 |
| M03-A | 11539 | 11523 | Thu Oct 29 04:08:55 2026 |
| SCH | 11675 | 11670 | Thu Oct 29 04:08:55 2026 |
| D-D01 | 11910 | 11897 | Thu Oct 29 04:08:56 2026 |
| L1 | 12132 | 12127 | Thu Oct 29 04:08:56 2026 |
| L2 | 12183 | 12180 | Thu Oct 29 04:08:57 2026 |
| BR01 | 12268 | 12260 | Thu Oct 29 04:08:57 2026 |
| BR02 | 12392 | 12373 | Thu Oct 29 04:08:57 2026 |
| BR03 | 12615 | 12605 | Thu Oct 29 04:08:58 2026 |
| BR04 | 12664 | 12661 | Thu Oct 29 04:08:58 2026 |
| I-D | 12804 | 12783 | Thu Oct 29 04:08:59 2026 |
| I-B | 13044 | 13028 | Thu Oct 29 04:08:59 2026 |
| I-U | 13142 | 13118 | Thu Oct 29 04:09:00 2026 |
| MLRA-A | 13263 | 13250 | Thu Oct 29 04:09:00 2026 |

The private original process audit retains output paths and routing metadata. Counting requires executable argv, matching output/attempt, non-zombie state and observed progress; registration, heartbeat and historical PID alone do not qualify. Start identity is retained to avoid PID-reuse confusion. This observation does not prove 40-model capacity.

## Routing and remaining control gaps

All 31 requested `gpt-6.1-terra`, `xhigh`, `service_tier=default` (Fast off). Effective requested argv was checked; actual server service tier remains UNKNOWN. Previous attempts and budget history are preserved. Native sub-agent orchestration was not used.

P00's staged admission helper currently has 11 passing synthetic tests for capacity including C0, disjoint claims, canonical path/resource conflicts, dependency fragments, duplicate/old epoch and deadline behavior. It has not been installed in the live dispatcher. Trusted desktop binding/bootstrap, protected transfer, actual launch/ack serialization and stale-epoch receipt refusal remain unaccepted until exercised on the real host. UNKNOWN effects must be reconciled before replay. The deadline stops new dispatch/retry and requires safe draining, not killing workers.

A versioned preparation checkpoint was generated as a view of the existing run. Context compaction occurred; this is not a desktop handoff, no successor has been activated, and no authority transfer is claimed. Original run fields and dirty artifacts remain in place.

## Product evidence retained separately

A bounded actual Linux Chrome smoke exited 0 and reported seven PASS steps: prerequisites, launch, navigation, screenshot, coordinate input, keyboard input and cleanup. The screenshot was independently inspected. This used a controlled local HTML page and C-B authority fixture; it does not prove real customer/profile/host integration.

The real PDF parser located the two independently inspected Apple 2024 statement cells on physical page 32. C0 inspected annotated source strips and retained original source metadata outside Git. This proves those source-locator examples, not full PDF coverage, verified financial facts or customer accuracy. Resource bounds and integration remain under their owners.

PR #425 at `8a5a38a2104397b0e3ea4bf6503b9f31fb7d6642`: remote macOS engineering and finite-offline checks SUCCESS; Linux engineering/finite-offline/installed and required checks still QUEUED at this review. The former macOS payload recognition failure is repaired at that fixed candidate. Queued checks do not stop independent construction and do not count as passed. No merge or production acceptance is claimed.

UI PR #29 remote remains `b40aa995164985cde28626e8a9761a8fd66eea8a`; later local integration work is not yet a remote delivery. Existing raw logs, private databases, PDF and screenshots remain outside this report/Git.
