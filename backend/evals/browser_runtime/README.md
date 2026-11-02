# Browser runtime acceptance: provisional fixture port

Status: synthetic fake only; Linux measurements **NOT_RUN**. No production
wiring or browser isolation is established by this package. I0: the provisional
port accepts fixture IDs, selector reads and clicks; `open` resets state per
case. Cases use `#message`, `#submit`, and `#result`. Reconcile these assumptions
with the authoritative contract before integration. The fake is not a browser,
and contains no real URLs, credentials or external effects.

Run the synthetic contract checks from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s evals/browser_runtime -p 'test_*.py' -v
```

## Controller execution protocol (not yet implemented or measured)

1. Pin the candidate commit, adapter and browser versions, fixture contents,
   host OS/kernel, hardware, resource limits and command line in the existing
   run receipt. Record missing values as UNKNOWN. Obtain the authoritative I0
   adapter contract and supply equivalent local synthetic pages.
2. Provision a fresh disposable profile and isolated Linux environment per run.
   Independently verify the network namespace/egress denial and absence of real
   credentials before launching; a browser flag alone is not evidence of
   isolation. Abort if isolation cannot be verified. No real external actions.
3. Run correctness cases first, including missing selector, navigation denial,
   state reset and teardown. Record each case and failures; do not infer PASS
   from a process exit or from this fake's tests.
4. For benchmark comparison, predeclare warmup and measured repetitions,
   timeout, concurrency, units, and timing boundaries. Use a monotonic clock,
   retain raw samples and failures, report sample count and median/p95 with the
   method, and keep failed/timeout runs visible. Run candidate and baseline
   under the same declared conditions; do not compare incompatible hosts.
5. Capture teardown and isolation verification in the original run receipt.
   A failed setup or incomplete measurement remains FAIL or NOT_RUN, never a
   synthetic PASS promoted to a Linux result. Controller owns cross-machine runs.

Rollback: remove this directory's changes; no runtime state or migration is
introduced. Integration and Linux execution remain separate work.

## Local executable harness

`benchmark.py` launches the same argv in a new process group twice, with a
fresh temporary profile shared across cold and warm runs. It exposes that path
as `BROWSER_PROFILE`; the supplied browser command must explicitly use it.
The injectable `run(command, collector, action, ...)` API records launch, idle
and post-action samples, action outcome and latency, and logical profile bytes.
The Linux `/proc` collector sums RSS and cumulative CPU time for processes in
that group; shared memory can be counted more than once. These are snapshots,
not peak RSS or CPU utilization, and processes that leave the group are omitted.
Each sample has `complete` and `errors`: any unreadable, vanished or malformed
numeric proc entry, failure to enumerate procfs, or absence of a readable stat
for the expected group leader in that group makes all totals null. This includes
an empty proc view or a view containing only descendants. A visible unreaped
exited leader (zombie) still counts as visible; visibility is not a claim that
it is running. Even
a complete scan is a racing snapshot, not proof that every short-lived process
was observed. Errors can include entries outside the target group, because an
unreadable entry cannot be classified reliably.
Launch latency measures process creation, not browser readiness. Action drivers
must establish readiness and implement bounded timeouts themselves. They must
not call `poll`, `wait`, or otherwise reap the leader: its unreaped PID pins
the group identity until group signals have been sent. If already reaped,
teardown fails closed and reports INCOMPLETE; descendants may remain. Teardown
checks group existence independently of leader exit, sends TERM then KILL after
a bounded grace period when the group still exists, and only addresses the
newly launched group. `SIGNALS_SENT` does not certify all processes exited;
the controller must independently verify cleanup, including escaped processes.

On a suitably isolated Linux host, the controller can supply a fixed local
browser command with `python3 evals/browser_runtime/benchmark.py --workload ID
--browser-version VERSION -- COMMAND`. Output records OS/kernel, machine,
processor when available, CPU count, Python version, selected process resource
limits and declared workload/argv settings. `planned_phases` lists the intended
sequence; `observed_executed_phases` is derived from recorded samples and can
be shorter when teardown stops the run. An observed phase is not necessarily
successful. Declared browser version and
workload are not independently verified; missing declarations are UNKNOWN.
Hardware, container/cgroup limits, fixture identity, candidate version and
isolation evidence still require the controller's receipt. Do not include
credentials in command arguments or metadata.
The CLI deliberately has no action driver: action is NOT_RUN and overall status
is INCOMPLETE. It does not establish egress isolation, enforce a browser
profile argument, or verify teardown of processes that escape the group. Verify
those separately before any actual browser run. Use an injected driver for real
local fixture actions. No Linux browser benchmark was run in this delivery;
all real browser measurements and isolation verification are NOT_RUN. Requested
Terra xhigh/default with Fast OFF; actual service tier is UNKNOWN. Original D03
deadline remains 2026-10-29T16:44:45Z; no restart or retime. Cross-machine
execution belongs to C0. No network, model calls, or live traffic were used.

For a bounded Linux harness smoke, from a frozen copy of this directory, C0 can
run (the workload is a sleeping Python process, not a browser):

```sh
timeout 20s python3 benchmark.py --idle-seconds 0 --workload synthetic-sleep --browser-version UNKNOWN -- python3 -c 'import time; time.sleep(10)' </dev/null
```

Keep the raw JSON and exit code. Overall status is INCOMPLETE; inspect each
sample's completeness and teardown errors. This does not establish browser
performance, action correctness or isolation. If the outer timeout interrupts
the harness, its newly created session can outlive it and the final JSON may be
missing. Use isolated host process controls to identify and clean up only this
test's processes; do not infer ownership from a recycled numeric group ID.

## BR04 real consumer candidate (epoch 5)

`linux_consumer_driver.py` uses `benchmark.run` with the BR01 engine and
BR01 BindingTest's controlled C-B fixture and validators. It drives only a
local synthetic file and records navigation/readiness, PNG signature, click,
keyboard DOM checks and close. The command launches a private child in each
benchmark-created session; the action handshake has a 45-second deadline per
phase and benchmark teardown has its existing bounded grace. The collector
records snapshots, not continuous peaks. `launch_seconds` is process creation;
`browser_readiness_seconds` is measured from the action's browser launch to
successful local navigation and DOM read. Cold and warm are planned labels:
Playwright creates a fresh user-data-dir for each launch, so profile reuse and a
warm-profile measurement are **not established**. No percentile or comparison
is supported by one iteration.

The epoch 5 output bundle includes the BR01 engine, its test fixture, its
smoke file for identity, and the C-B contract's package and direct imports.
The driver verifies byte hashes against the supplied bundle manifest before
running and emits them. A declared commit is not proof of target identity by
itself. Actual browser/Playwright/Python/kernel versions are probed at the
execution host. A private retained root owns the test TMPDIR and profiles; live
proc metadata follows the live leader's descendant ancestry across process
groups and sessions, recording identities and `--user-data-dir` values only for
those descendants when readable. It verifies profile containment after path
resolution, compares a candidate's executable with the requested browser, and
limits scanning to two seconds and 32,768 records. Missing, unreadable, raced,
reparented or short-lived processes leave coverage incomplete. The parent audits
observed PID/start/group/session identities
without signaling unrelated processes. Since snapshots cannot exclude unseen or
escaped descendants, cleanup and overall status remain INCOMPLETE even when
all observed actions succeed. Preserve the private root until C0 independently
checks it and its processes. Browser flags do not establish network isolation;
namespace/egress verification remains UNKNOWN and separate.

For the exact copy, manifest, commands, and readback instructions see
`work/d03/BR04/epoch5/output/COMMANDS.md`. The driver returns 2 for NOT_RUN,
1 for INCOMPLETE and 0 only for a complete result; the current conservative
cleanup audit cannot produce PASS. Do not add an outer kill timeout without a
separate owned-process recovery plan. C0 owns target execution. No Linux run,
resource savings, trusted cross-consumer authority, real customer/Profile, or
production acceptance is claimed by the local boundary tests.

Epoch 6 corrects the earlier group-only process discovery. Benchmark RSS/CPU
still cover only the launched process group and the post-action sample occurs
after browser close; they are not browser RSS/CPU measurements. The ancestry
snapshot records an observation, not a complete browser process census. The
actual browser candidate requires a matching executable and a user-data-dir
inside the owned phase root; missing flags or unreadable executable metadata are
unverified, not a successful profile check. The new bundle and commands are in
`work/d03/BR04/epoch6/output/`; the epoch 5 bundle and Linux results remain
historical evidence at their original scope.

The epoch 6 next candidate uses a short private TMPDIR layout and checks the
projected Linux Chrome singleton socket path in filesystem bytes before any
browser probe or launch. The check reserves eight bytes below Linux's 107-byte
pathname limit and allows ten digits for the phase PID. It requires an absolute,
owner-only TMPDIR belonging to the executing user; there is no fallback to a
shared or unrelated directory. A path exceeding the budget returns NOT_RUN and
records the private root and projected length. The runtime keeps all roots for
inspection. Browser launch and action exceptions are saved as private bounded
tracebacks in the phase directory; the JSON references that file. Tracebacks over
256 KiB are explicitly marked truncated and retain fatal lines and the tail.
See `work/d03/BR04/epoch6/next/output/COMMANDS.md` for the short-root command.
The socket budget is a preflight, not proof that a future Chrome version uses
the same path format; Linux execution remains a separate check.
