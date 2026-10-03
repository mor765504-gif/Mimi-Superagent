# Official source packs (S3)
Offline adapter; consumes `capability/v1`. No HTTP client, credentials or DB writer.

## Interfaces

- `load_catalog(pack_dir=None, *, previous=None, clock=None) -> Catalog`:
  host-selected path, optional previous Catalog and ISO timestamp clock;
  default `packs/` and UTC system clock.
- `Catalog.entries -> list[dict]`: currently applicable entries only.
- `Catalog.history -> list[dict]`: defensive copies of all accepted pack snapshots.
- `Catalog.pack_changes -> list[dict]`: readable before/after metadata, profile
  and scope changes, plus source IDs added/removed on this load.
- `Catalog.resolve(query_scope: dict) -> CapabilityResult`: exact scope matching;
  ambiguous campus/year => `unknown` with clarification fields and source IDs.
- `Catalog.coverage_report() -> dict`: separate coverage classes/statuses and
  confirmed regions; entries never imply service completeness.
- `check_updates(source_profile, checkpoint, *, fetch_port, snapshot_sink,
  host_ctx, clock) -> CapabilityResult`: host owns ports, identity and clock.
- `fetch_port.fetch(url, *, timeout_s, max_bytes)` returns status/final_url/
  content_type/body (bytes); transport failures raise `FetchError(kind)`.
- `snapshot_sink.put(body: bytes, media_type: str) -> str`: private blob reference.
- `clock() -> str`: timezone-bearing ISO timestamp, not a model argument.
- `extract_html(body: bytes, url: str) -> dict`: sections, hashes, revision,
  links, notice marker and independently known publication/effective dates.

## Pack/null semantics

Pack files may be legacy arrays of entries or versioned objects;
`regions.json` remains a separate manifest. A versioned object contains exactly:

```json
{
  "pack_id": "synthetic-school",
  "version": "v2",
  "reviewed_at": "2026-10-04T00:00:00Z",
  "valid_from": null,
  "valid_to": null,
  "entries": []
}
```

`pack_id` is stable across versions; version is a nonblank opaque label. Versions
are ordered by timezone-aware `reviewed_at`, never filename or lexical version.
Distinct versions with equal review instants are rejected. Each pack version is
immutable: metadata/profile/scope edits require a new version and review time.
The same source ID may occur across versions of one pack, but not twice within a
version or across different current packs. Model-supplied host bindings are rejected.

Keep old version files alongside new files, or pass the prior Catalog as
`previous` on reload. Both retain complete old snapshots, including removed
entries. Missing files do not withdraw a previously accepted pack; publish a
new empty/expired version to withdraw it explicitly. Unchanged reloaded versions
are deduplicated; duplicate identities within one directory are rejected. Legacy
array snapshots are recorded as `legacy:<filename stem>`, version/review time null;
rewriting one with `previous` supplied is rejected. Convert to a stable versioned
pack before using reload updates; the `legacy:` prefix is reserved.

Only the latest known version supplies current entries. At every read, both its
pack validity and each SourceProfile validity must include the host clock instant
(inclusive bounds; null is unbounded). Expired/future entries remain in history
but do not resolve or count as current coverage. An inapplicable latest version
never causes fallback to older rules. `pack_changes` records newly observed
transitions with `previous_version`, `version`, metadata before/after pairs,
`entries_added`, `entries_removed`, and `entries_changed`; changed entries carry
`source_id` plus `scope`, `profile` and other `entry` field before/after pairs.
Campus/course/academic_year changes are explicit scope differences, not deletions.
Neither a catalog load nor `history` provides disk/DB persistence: the host owns
retention across restarts. Reuse without `previous` and without old files cannot
recover snapshots it was never given.

All SourceProfile fields and six scope fields must be present; unknown = null.
Course/year belong to separate entries. Year-rule entries use scope topic
`academic_year_rules` and require `academic_year`; other year scopes still match
exactly. Scope campus matches profile campus; Monash uses Malaysia/MY or
Australia/AU. Region IDs/names remain empty pending C0, never guessed.
No URLs/review time/verification on unverified entries; readable reason required.
A verified entry requires nonempty safe public URLs, reviewed_at and verification
(checked_by/checked_at/evidence_note); empty_reason is null.
The shipped MY/AU examples are pending_c0; topics and URLs are not verified.

## Change/checkpoint semantics

Checkpoint is URL-keyed: revision, section_hashes, last_success_at, revision_chain.
Only successful URLs advance; 404/410 preserve their exact checkpoint and use
http_404, never infer deletion. Original/final URLs must be public and same host.
Host port must enforce redirect safety BEFORE fetching each hop (post-fetch
final URL checks alone cannot prevent SSRF). Limits: 30 seconds, 2 MiB per page.
Snapshots retain fetched bytes; revisions use normalized heading/block text and
nontracking links. Locators index actual paragraphs/tables, including noise in
position counts; fallback DOM paths are used for headings/list items.
Dates require explicit timezone-bearing metadata; unknown dates stay null.
Notice relations need observed links to rules in this request; differing matching
blocks yield potential_content_conflict, never a semantic override.
Failures => partial/unavailable; first_seen/new_version => ok; no change => empty.
**F0 contract gap:** empty forbids rich data. All-unchanged returns data=null,
no new snapshot; the input checkpoint stays valid but updated last_success_at
and unchanged details cannot be returned. C0/I0 must settle this before full
S3 interface acceptance. Other results return changes/notices/conflicts/checkpoint.

## Verification/integration

Offline unittest commands (run from the repository root with
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:.` and the host's Python 3.11):

```sh
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/official_sources/tests -v
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/search_evidence/tests -t . -v
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s tests -p test_changes.py -v
```

All fixtures/ports are synthetic. Pack tests cover retained versions/removals,
metadata and campus/course/year differences, time bounds and stale reloads.
The root `tests/test_changes.py` asserts same-URL academic-year replacement,
both retained snapshots/revision chain and independent conflicting notices.
C0 separately checks public pages before adding verification/review time/URLs;
C0 confirms nine regions and campus topics. AUTH-1 gates actual account reads.
I0 owns Core checkpoint/blob persistence, tools/permissions/deploy; integrate
S2 fetch/extraction ports rather than retaining two permanent HTML parsers.
I0 must retain old pack files or pass a prior Catalog on reload and persist pack
history for process restarts. MCP currently exposes current entries; presenting
pack history/differences requires I0-owned tool wiring. SourceProfile and other
`capability/v1` types are unchanged; course/year remain catalog scope fields.
No deployment, live read, service completeness or semantic conflict claim.
RW-S3 rollback: restore the prior catalog implementation and scoped tests/README;
no Core, contracts, deploy configuration or shipped pack files were changed.
