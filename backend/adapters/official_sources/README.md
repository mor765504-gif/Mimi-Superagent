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
  confirmed regions; `profiles` counts currently applicable national profiles from
  `regions.json`, `unverified_urls` counts URLs lacking complete entry verification
  across the current catalog. Entries never imply service completeness.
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
`regions.json` is a region manifest with optional top-level `entries`. A versioned object contains exactly:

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
exactly. Scope campus matches profile campus; University uses Malaysia/MY or
Australia/AU. The region manifest contains the user-confirmed nine-region list (2026-10-03):
UK, US, AU, CA, HK, SG, DE, FR, MY. Its required fields remain `status`, `regions`,
`note`; optional `entries` uses the exact existing source-entry schema. Each row
in `regions` still has `region_id`, `name`, `status`, `empty_reason`. Old manifests
without `entries` remain accepted. Pending manifests must omit entries or use an
empty array; they cannot carry URLs, even if an entry claims to be verified.
National entries require a confirmed manifest, verified status, a jurisdiction
and topic matching their region/topic scope, and null institution/campus/course/
academic_year. Unknown fields and recursively injected host bindings are rejected.

Manifest entries enter the same loading, uniqueness, applicability and history
path as other packs, under `legacy:regions`. Their profile validity is rechecked
on each read. With `previous`, this legacy entry snapshot is immutable like other
legacy arrays; changing it requires host migration to a versioned source pack.
The region-list metadata is validated on load but is not a versioned history.
The default current report is `regions_confirmed=9`, `profiles=36`,
`unverified_urls=0`, `verified=36`, `pending=2`; total entries are 38, including two
pending University profiles. Existing coverage-class labels remain unchanged; counts
include entries, not a claim of complete school or national-policy coverage.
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
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/official_sources/tests -t . -v
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/search_evidence/tests -t . -v
~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s tests -p test_changes.py -v
```

All provider fixtures/ports are synthetic; shipped-data tests assert the supplied C0 review. Pack tests cover retained versions/removals,
metadata and campus/course/year differences, time bounds and stale reloads.
The root `tests/test_changes.py` asserts same-URL academic-year replacement,
both retained snapshots/revision chain and independent conflicting notices.
C0 supplied a 2026-10-03 review of 36 public government entry URLs, four per
confirmed region. This worker makes no new network verification claim. University
campus topics/URLs remain pending. AUTH-1 gates actual account reads.
I0 owns Core checkpoint/blob persistence, tools/permissions/deploy; integrate
S2 fetch/extraction ports rather than retaining two permanent HTML parsers.
I0 must retain old pack files or pass a prior Catalog on reload and persist pack
history for process restarts. MCP currently exposes current entries; presenting
pack history/differences requires I0-owned tool wiring. SourceProfile and other
`capability/v1` types are unchanged; course/year remain catalog scope fields.
No deployment, live read, service completeness or semantic conflict claim.
RW-S3 rollback: restore its scoped catalog implementation, tests and README;
RW-S3c additionally restores regions.json. No Core/contracts/deploy state changes.


## RW-S3c nine-region loading (2026-10-03)

Supersedes RW-S3b's manifest/profile loading blocker. The manifest now carries
36 verified SourceProfile entries: portal, immigration, tax and education for
each confirmed region. URLs and review methods match the existing C0 review
assertions exactly; no new URL or worker network check was added. National
region/topic queries resolve through Catalog; University queries remain campus-scoped
and their two pending entries still carry no URL.

The SourceProfile contract requires timezone-bearing timestamps. The supplied
review date is encoded as `2026-10-03T00:00:00Z` for reviewed_at, valid_from and
checked_at; C0's actual check time is unknown. valid_from is catalog validity,
not a policy effective date; valid_to remains null. 入口不等于已取回全部政策。
No full-policy retrieval, live provider read or deployment is claimed.

Offline acceptance covers all old tests and RW-S3b's six shipped-data tests,
plus synthetic manifest/schema/scope/URL/duplicate/validity/history tests. The
search_evidence test suite is run unchanged. I0 still owns runtime fetch/blob/
checkpoint persistence and tool wiring; there is no new contract change request.
The pre-existing F0 all-unchanged checkpoint gap above is outside this ticket.
No commit/push is performed by this worker; integration and publication belong
to the controller. Rollback restores only the four allowed RW-S3c files to the
RW-S3b worktree baseline, preserving other uncommitted work.
