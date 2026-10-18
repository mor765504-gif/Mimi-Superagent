# B09: absolute DNS deadline and cancellation

2026-10-18. This patch builds on LINK12 #298, not an independent main release.

`SecureFetcher` uses one absolute monotonic deadline across DNS, redirects,
numeric connect, TLS, response headers, body reads and stage completion. Its
host-owned cancellation event is set by `cancel()`; cancellation fails with
`request_cancelled`, expiry with `request_deadline`. Neither operation resets the
budget between hops. Pending partial stages are removed on failure.

Default `system_resolver(host, port, *, deadline=None, cancel_event=None)` runs
stdlib `getaddrinfo` in an exec child (`sys.executable -I -S`), with no shell,
stdin, inherited Python startup hooks or resolver thread. The parent polls
`Popen.communicate` at most every 20 ms, capped by the remaining deadline, and
starts the child in a new session. Every exit sends SIGKILL to that isolated
process group, including descendants holding stdout. Cleanup communicates/reaps
with one shared maximum 100 ms wait allowance; on timeout it closes stdout and
attempts a wait using only that allowance's remainder, then returns without an
unbounded wait. A child that cannot be reaped within this allowance is abandoned;
cleanup does not claim guaranteed reaping under pathological OS stalls. Child
startup and polling consume the original budget. After deadline detection (or
cancellation, observed within a 20 ms poll), explicit cleanup waits add at most
100 ms; OS scheduling and syscall latency are outside that wait bound. Redirects
never receive a fresh request budget.

The child emits at most 64 unique addresses, each at most 128 characters. The
parent also validates the JSON shape and these limits. Nonzero exit, malformed
JSON, invalid address text or child launch failure fail with `unsafe_url_or_dns`.
Empty or nonpublic/transition address results fail the existing `unsafe_address`
policy before transport dispatch. Every hop retains public-address validation,
numeric pinning and TLS hostname checks.

A trusted injected resolver with
`resolve_with_deadline(host, port, *, deadline=...)` receives the original
absolute deadline whenever one is configured, in preference to its bare callable.
The host must implement that port's strict time bound. Resolver return (including
materialization of iterable results) is followed immediately by deadline and
cancellation checks. Legacy `resolver(host, port)` stays in the host process with
its original ABI and side effects; it gets the same post-call refusal but **is
not strictly wall-clock bounded or promptly cancellable while blocked**. There
is no multiprocessing/fork fallback. Only default DNS and a correctly implemented
`resolve_with_deadline` port qualify as strictly bounded DNS paths. The port does
not receive a cancellation argument, so an injected port's in-call cancellation
latency remains the host's responsibility.

The native transport uses nonblocking numeric TCP with the same remaining budget
and cancellation checks. A joined socket watcher interrupts cancellation during
TLS/headers/body. The existing absolute socket timer bounds header/body trickles;
`_Response.set_deadline` and `read1` keep body reads within the remaining budget.
Policy transport wrappers, including POST overrides calling `super().open_post`,
retain context-local cancellation without a second dispatch. The context is reset
on return or failure. Timers and cancellation watchers are stopped and joined on close.
Legacy custom transports still own their own blocking-I/O bounds.

Local tests cover stalled exec DNS, child cleanup, invalid/private/oversized DNS
output, preexpired/precancelled calls, decreasing hop budget, explicit deadline
ports, legacy post-call refusal, numeric connect, TLS stalls, header/body drips,
cancellation and empty partial staging. Socketpair fixtures and mocked transports
make no publisher requests. The cleanup checks use `waitpid` for spawned children
and reject remaining `link-fetch-*` threads. Installed resolver identity,
production cancellation, provider-owned transports and actual platform consumers
remain unverified; no deployment or external requests are authorized here.

Rollback this source/test change only after stopping active fetches; staged
originals, receipts, UNKNOWN attempts and usage records are not overwritten.
