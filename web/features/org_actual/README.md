# U16 org_actual — implemented contract

`feature.js` default export uses mount-v1. Original `prop`, `prop-undo` and
`org-prop` controls call real routes; `org-actual-refresh` refreshes the projection.
Shared organization navigation/selection/zoom/collaboration controls stay with
U15/I0. No duplicate action registrations. Native `propsHTML`, `graphHTML`,
`graphMount`, pan/zoom/keyboard primitives, SVG geometry, mascot and seat icon
renderers remain in use. Mode-scoped wrappers supply U16 graph layout, node marks
and tips. `CALLS` and `PROPOSALS` are compatibility projections; U16 never writes
U15's `SEATS` or U02's `GROUPS`.

Current links derive only from current running records. The collaboration toggle
adds labelled historical calls and formal-reference links. Thirty-day counts,
source update, synchronization, half-open UTC window, coverage intervals,
unassigned calls and run/call/source references are separately visible. Missing
coverage stays unknown. Completed-run totals retain intervals, not fabricated
individual timestamps; atomic details of that run are not added twice.

Mount routes implemented by `server/features/org_actual/feature.py`:

- `GET /api/features/org_actual/snapshot`
- `POST /api/features/org_actual/decisions` with exactly
  `{proposal_id, choice: accept|reject|undo, expected_version,
    expected_registry_version, request_key}`.

Identity is exclusively `request.auth`. Browser identity fields are rejected.
The backend requires host reader/writer principal allowlists; fixture mode does
not bypass them. No real-mode sample fallback. Request keys survive an ambiguous
transport failure, bind exact payload and principal, and replay the same receipt.
Conflicts refresh authoritative state and preserve the error.

Core exports from `engineering.parallel_control.ui26_org_actual`:

- `OrgActual.from_store(existing_core_store, registry_path, observations,
  readers=[...], writers=[...], source_id=...)`: binds the **existing** Core writer
  connection and serialization lock. `OrgActual(connection, ...)` is available
  for isolated SQLite tests; do not open a second production writer for lab.
- `OrgActual.call(operation, payload, trusted_identity)` with `snapshot|decide`.
- `OrgActual.publish(proposals)` is host-only, immutable proposal publication;
  never exposed as a browser route. Evidence-based missing-caller suggestions
  are generated from observed counts >=5. Host-published `create_seat` proposals
  carry complete approved `seats.v1` fields. Empty operations are informational.
- `FileObservations(path, source_id=..., coverage_path=..., source_kind=...)` is a
  concrete JSONL reader. Fields, coverage evidence and counting rules are in its
  docstring. Missing scalar-call timing is diagnostic, not a zero-history claim.
- `DomainError(status, code, message, details)` is mapped truthfully by lab.

Configuration writes use the actual U15-readable JSON/YAML registry, not a lab
copy. Core SQL stores immutable proposal bodies, revisions, append-only decisions,
request bindings and write-ahead intent. Atomic replacement, file fsync, directory
fsync and exact readback precede committed decisions. Restart recovery finishes
an exact pending intent or records a conflict while preserving unrelated edits.
Undo appends a correction linked to the original decision, restores exact prior
bytes only at the expected registry version, and never removes decision history.
All participating registry writers must use the `.ui26.lock` writer convention;
nonparticipating manual filesystem writes cannot offer atomic compare-and-swap.

Integration requests and runnable isolated checks are under
`tests/features/org_actual/`. This source delivery does not assert browser visual,
live cloud or independent Luna acceptance.
