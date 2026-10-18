# B09: absolute DNS deadline, scoped native implementation

2026-10-18. This patch builds on LINK12 #298, not an independent main release.

Problem: SecureFetcher already passes a single absolute monotonic deadline to pinned connect/TLS/header/body and verifies it around redirect hops, but `system_resolver` used blocking libc `getaddrinfo` before the next check. A DNS stall could exceed the user's budget while there was no pinned socket to interrupt.

The default real DNS path now runs one stdlib-only getaddrinfo in a short-lived isolated Python subprocess with `subprocess.run(timeout=deadline-monotonic)`, explicit JSON input, no shell and no secret. On timeout the child is killed, the call fails closed with `request_deadline`, and no address reaches the transport. The parent retains all existing public-address, pinned-hop and private-network checks. Each redirected DNS resolution takes from the **same** absolute deadline, not a new timer. Existing pinned transport continues to bound header/body trickle; this patch does not replace its socket-level timer.

A trusted injected resolver can provide a real `resolve_with_deadline(host,port,*,deadline)` method. Old two-arg resolver fixtures remain compatible but are NOT proven wall-clock bounded. They get a post-call deadline refusal; do not claim B09 fully accepted for an installed host until production resolver identity/contract is inspected. Provider-owned separate DNS/network transports also require their own tests.

Tests cover bound child, timeout/kill refusal, corrupt/private DNS outputs, deadline reuse, explicit custom bound resolver and legacy post-deadline refusal. No real DNS service, producer, third-party API, credentials, deployment or production network changes were used to produce this patch. Real installed cancellation, header/body drip and actual platform consumers remain downstream acceptance gates.

Rollback this source/test only after stopping active fetches; staged originals, receipts, UNKNOWN attempts and usages are not overwritten.
