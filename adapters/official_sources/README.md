# Official source packs (S3)
Offline adapter; consumes `capability/v1`. No HTTP client, credentials or DB writer.

## Interfaces

- `load_catalog(pack_dir=None) -> Catalog`: host-selected path; default `packs/`.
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

Pack files are arrays of entries; `regions.json` is a separate manifest.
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

Offline unittest commands are the two commands in the S3 ticket (no skips).
C0 separately checks public pages before adding verification/review time/URLs;
C0 confirms nine regions and campus topics. AUTH-1 gates actual account reads.
I0 owns Core checkpoint/blob persistence, tools/permissions/deploy; integrate
S2 fetch/extraction ports rather than retaining two permanent HTML parsers.
No deployment, live read, service completeness or semantic conflict claim.
Rollback: remove this newly added directory; no existing source file changed.
