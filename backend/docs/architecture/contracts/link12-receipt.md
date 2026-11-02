# LINK12 receipt: cancellation and deadline

2026-10-19 — existing fetch receipt mapping; no new status is introduced.

- Cancellation: `status=unavailable`, `reason=request_cancelled`. It is terminal
  for the current fetch request: do not retry or fetch the next candidate.
  See [`service.py:212–219`](../../../adapters/link_intake/service.py#L212-L219).
- Absolute deadline expiry: `status=failed`, `reason=request_deadline`; preserve
  that reason instead of collapsing it to `fetch_failed`.
  See [`service.py:227–232`](../../../adapters/link_intake/service.py#L227-L232).
- Both mappings assume successful partial-stage cleanup. Cleanup failure retains
  `status=failed`, `reason=staging_cleanup_failed` (same lines above).

`cancelled` is not a receipt status. The fetcher's shared host `cancel_event`
refuses further DNS, redirect-hop, POST and candidate-IP dispatch with
`FetchError('request_cancelled')`; deadline expiry uses `request_deadline`.
The [DNS/deadline contract](link12-dns-deadline.md) describes blocking-port limits.
