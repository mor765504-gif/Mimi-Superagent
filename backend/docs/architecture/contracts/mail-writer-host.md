# Mail writer host contract

Scope: B01; checkpoint, mail state, watcher and reanalysis callers. Baseline:
`6c76c411d952a0bed7c3adf5e00d66accdb6f515`. This contract deliberately replaces
PR #282's implicit process-wide fork interception. Importing these modules does
not replace `os.fork`, register at-fork callbacks, or change signal handlers.

## Admission and ownership

- `Checkpoints(root).exclusive(*, token=None)` yields an opaque live token or
  `None` immediately on contention. Tokens are bound to the issuing process,
  thread, resolved root and regular `.lock` inode. They carry no public fd.
- `save_stage(..., token=None)`, `discard(..., token=None)` and
  `State.save(*, token=None)` participate in the same fence. A busy call raises
  `MailWriterBusy` before business mutation. Lock-only initialization may create
  a 0700 directory and 0600 `.lock`; it creates no business state.
- Same-instance/thread nesting borrows its live token. Another instance must
  receive the identical token explicitly. Booleans, copied/released tokens,
  other roots, other threads and inherited parent tokens cannot authorize writes.
- `exclusive_roots(roots, *, tokens=None)` deduplicates resolved roots, acquires in
  lexical order, and releases partial acquisition on contention. A borrowed token
  map must contain exactly those roots. Borrowing never transfers release ownership.
- Keep the `.lock` inode and its directory stable. All writers must use this
  cooperative protocol. Raw `close`/`dup2`/`flock` on private descriptors, registry
  mutation, lockfile replacement or a second writer protocol are unsupported.
- A watcher fences the state root, configured mail checkpoints and any separate
  admin checkpoints together, before API/model/Core effects. The outer pass
  refreshes state before account binding. A standalone stale `State.save`
  raises `StateConflict` instead of overwriting a predecessor's state.

## Stop, drain and handoff

`Watcher.stop()` permanently closes admission and wakes its poller. It is
idempotent; clearing the legacy cancellation event cannot reopen the instance.
Already admitted work can finish its current durable boundary using its explicit
lock map. A model result is checkpointed, pending usage remains recoverable, and
an in-flight Core receipt can complete before release. Stop does not kill a
provider call or promise a deadline for an unresponsive external provider.

Call `join(timeout)` outside an active pass. `True` means all admitted contexts
and their owned locks have finished release; `False` means still draining.
Cleanup failure raises `LockCleanupError` and cannot be reported as success.
Never reuse an uncertain fd number or retry close after an unknown close outcome;
terminate the affected process after diagnostic collection.

If a host supplied outer locks, `join(True)` does **not** release those locks.
Handoff/restore requires all of: stop, successful join, exit every host-owned
`exclusive_roots` context, then create a fresh watcher. Preserve state,
checkpoints, receipts, pending usage, unknown checkpoint records and `.lock`
inodes. Do not restore an older data snapshot over successor receipts.

## Process and signal preconditions

**The host must not fork while any mail lease or manager operation is active.**
This includes forking from another thread during acquisition/release and forking
inside a fence. Use spawn/exec, or first stop/drain all watchers, release every
outer lease and quiesce all manager threads. Fork after those conditions is
supported; a child starts with a fresh process registry and can acquire normally.

An observed fork with an inherited active registry fails closed in the child:
checkpoint acquisition, token borrowing and watcher writer entry raise
`InvalidLockToken("mail_fork_with_active_writer")` before taking an inherited
Python guard. The child must exit/exec. Its refusal does not unlock or invalidate
the parent's lease. This check does not make concurrent active-writer fork safe,
detect every foreign native fork, or authorize violating the host precondition.
Inherited leases are never unlocked/closed by child context cleanup; process
exit closes inherited references.

The host owns SIGINT/SIGTERM handling from before first manager use through final
lease release. Handlers must be nonthrowing and nonreentrant and only request a
stop; `cancel_event` is input and is not a signal barrier. An arbitrary exception
raised asynchronously inside a lease operation is outside the graceful-drain
contract; terminate that process rather than reuse its manager state.

The explicit CLI `stop_signals(CLIStopState)` context installs those handlers and
a nonblocking wakeup pipe, restores prior host state, and reports cleanup errors.
Both CLIs install it before initialization; final success follows drain and
signal cleanup. The CLI requires the main thread. Embedded callers provide their
own compatible host signal scope; importing or calling `reanalyze.run` does not
silently take over their signals.

## B02 and recovery compatibility

This package changes no spool, message hash, slot/stage key, sequence, receipt,
usage-attempt identity or pending-usage payload format. Python/Node spool append
is a separate B02 fence domain. It must use the same stop/drain/outer-release
handoff rule and retain its own existing cross-language hash/sequence protocol.
The stable B01 port is the existing `.lock` plus the APIs above; a checkpoint
lock alone is not evidence that a Python/Node spool writer has drained.

## Verification boundary and rollback

Tests use real local flock contention, child processes, fork and OS signals,
with fake Gmail/model/Core ports and temporary files. They prove the local host
contract; they do not prove Linux/ext4, real Google/model delivery, production
service drain, B02 spool interoperability or a whole-system restore.

Rollback: stop and successfully drain affected writers, release outer leases,
then revert code. Preserve user assets, state and the protocol lock inodes.

### B01 local receipt — 2026-10-18 (Asia/Shanghai)

Observed on macOS 15.3.1 arm64, Python 3.11.16. Tested source is the B01 scoped
working-tree delta above baseline `6c76c411d952a0bed7c3adf5e00d66accdb6f515`;
the coordinator owns its eventual commit/upload and independent review.

Commands from this package worktree (all use the existing interpreter):

```sh
PYTHONPATH=.:core PYTHONDONTWRITEBYTECODE=1 /Users/run176504/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/google_sources/tests -q
PYTHONPATH=.:core PYTHONDONTWRITEBYTECODE=1 /Users/run176504/.hermes/hermes-agent/venv/bin/python -m unittest adapters.tests.test_google_sources adapters.tests.test_mail_watch core.tests.test_mail_interpretation_wiring core.tests.test_student_admin_wiring -q
git diff --check
```

- Domain: **PASS**, 119 tests, exit 0. Includes real competing flock processes,
  both actual CLI busy exits (2, no credentials/API/model initialization), token
  identity/thread/root/release, active-fork child refusal with parent's lock
  preserved, permitted quiescent fork, OS SIGINT/SIGTERM, stop/drain through model
  and Core receipt boundaries, stale-state refusal/refresh, pending usage recovery
  and cleanup-failure rejection. Providers/models remain fakes.
- Direct consumers/Core socket wiring: **PASS**, 50 tests, exit 0. Core's negative
  contract cases emit expected `BAD_REQUEST` diagnostics; the suite ended `OK`.
- Whitespace/scope diff: **PASS**, exit 0; only the four assigned domain files
  and this contract changed. No production or external provider operation ran.
- RED evidence: the original implementation lacked `MailWriterBusy` and `stop`;
  two selected regression cases failed before implementation. Initial verification
  also exposed obsolete test expectations that rejected lock-only preflight
  initialization; assertions now require exactly `.lock`, private permissions,
  no business state and a released fence. A no-global-hooks probe initially also
  intercepted Python stdlib's own `random` hook; preloading those stdlib modules
  isolated application imports, which install no fork hooks/wrappers/handlers.

Unproven gates remain Linux/ext4, real Google/model/production drain, B02 spool
interoperability, independent diff review, GitHub publication and RC-wide restore.
