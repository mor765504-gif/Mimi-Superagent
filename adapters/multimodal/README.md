# Multimodal intake / M1

Offline Python 3.11 adapter consuming `adapters.capability_contracts` (`capability/v1`).
No network, provider calls, OCR, persistence, credential loading or new dependencies.
Only synthetic fixtures are used; tests create and remove files inside this checkout.

```python
inspect_media(material_ref: MaterialRef, *, host_ctx) -> CapabilityResult
parse_document(material_ref: MaterialRef, options, *, host_ctx) -> CapabilityResult
is_safe_fetch_target(url: str) -> bool
```

`host_ctx` is a **trusted host-only** mapping or object, never model JSON:

- `blob_root`: existing canonical absolute root directory without symlinks.
- `resolve_blob(material_ref)`: authorize the full material against the authenticated
  owner, source, revision and scope; return its absolute controlled path below the
  root. Raise `PermissionError` for denied access. This callback is required;
  there is no automatic `root / model_input` fallback.
- `max_file_bytes`: positive integer, default **100 MiB** per original file.
- `max_archive_bytes`: positive integer, default the per-file limit for total
  decompressed ZIP bytes; `max_archive_entries`: default 10,000.

Raw paths/dicts are rejected as material input. `blob_ref` may be an opaque F0
`blob:...` reference or a safe relative reference; absolute paths, URLs, traversal,
Windows paths and encoded path tokens are rejected before calling the resolver.
All filesystem access uses directory-relative descriptors and `O_NOFOLLOW`, including
parent directories. Only regular files are read; the adapter never extracts ZIPs.
The host must keep its root and material bindings stable while an operation runs.

Intake detects signatures/content first; MIME and name only yield mismatch gaps.
HTML masquerading as PDF fails. ZIP member paths, symlinks, duplicate names,
encryption, expansion limits and CRCs are checked. Hashes must agree with the
MaterialRef, and reads before/after inspection **and native parsing** must agree;
identity/mtime/ctime checks also catch replacements. Data reports `media_type`,
detected `mime`, size/limit and `sha256_before` / `sha256_after`. It exposes no local
path. Media signatures indicate a type, not full codec validity.

`parse_document` accepts only `options={}` or `{"language": "en"}` (null allowed).
Options cannot set paths, credentials, limits or parsers. Native extraction covers:

- Plain text and Markdown: UTF-8 (including BOM) or BOM-marked UTF-16. Markdown
  syntax is preserved. Paragraph indices follow blank-line-separated source blocks.
- HTML: standard-library HTMLParser; scripts/styles/templates excluded. Explicit
  paragraphs and tables retain source element indices, including empty elements.
  Tables use tab-separated cells and newline-separated rows. Other text uses a null
  locator. Cell columns mean observed cell-element order; spans and nested tables
  carry gaps instead of claiming a complete grid.
- DOCX: standard-library ZIP/XML, body paragraphs and tables, text/tabs/breaks.
  Paragraph indices count direct body paragraphs (including empty ones); table-cell
  indices count actual table/row/cell elements. No DOCX page numbers are invented.
  XML declarations of entities/DTDs are rejected, including UTF-16/32 encodings.
  Unsupported body structure, drawings, auxiliary text, nested/spanned tables
  produce gaps. Headers/footers/footnotes/comments are not silently covered.
- PDF: optional **already-installed** `pypdf` native text layer first. This package
  installs nothing. The specified M1 environment has no PDF library and returns
  `unavailable` + `pdf_text_layer_parser_unavailable`, with no fabricated evidence.
  If a native reader is available, only observed page indices are used; empty pages
  request `needs_ocr`. Without a parser, scan status is unknown, not inferred.
- Images: `partial` + `needs_ocr`; no OCR takes place. Other unsupported media
  return `unavailable`.

Document result data adds `parser`, `text`, and `items` (serialized **EvidenceItem**
objects, readable with `EvidenceItem.from_dict`). Every extraction is `derived`,
retains the full original MaterialRef and references its original blob in
`derivation_refs`. `evidence_refs` contains those evidence IDs. Unknown language,
scope, publication and effective dates stay null; retrieval time uses the material's
actual fetched_at. There is no cache or cross-user persistence. Empty/low-quality
text produces `partial`; replacement/control-character ratio above 5% is a
conservative heuristic, not a guarantee of correct encoding or semantic accuracy.

`is_safe_fetch_target` is a pure lexical HTTP(S)/public-address check: no DNS or
fetching. A future fetcher must also validate DNS results, pin/check the connected
address and run this check on **every redirect**. A safe-looking hostname is not
proof that its resolved destination is public; this helper is not a fetch permit.

Run at repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/multimodal/tests -t . -v
```

Tests verify actual stdlib text/HTML/DOCX parsing and PDF-unavailable behavior.
PDF-success/scan/error tests use a synthetic fake pypdf boundary and **do not prove
real PDF text extraction** in the current environment. No tests skip.

I0 wiring required: bind authenticated owner/source/scope to the host resolver,
configure host limits/root, register tools/envelope projection, and pass serialized
evidence to M2/M3/M4/D1. No capability-contract change requested. Real PDF parsing
needs an I0-owned dependency decision and real-parser verification if later enabled.
No Core/deploy/lock files are changed. Roll back by deleting this new package.

## M3 vision / OCR / Omni

M3 adds three host-injected entry points, consuming `capability/v1` without
changing the contracts, M1 or M2:

```python
inspect_visual(material_ref: MaterialRef, question: str, options, *, host_ctx, client) -> CapabilityResult
ocr_image(material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult
analyze_omni(material_ref: MaterialRef, question: str, options, *, host_ctx, client) -> CapabilityResult
```

`vision.VISUAL_TOOL_SCHEMA` and `ocr.OCR_TOOL_SCHEMA` describe model-facing inputs.
Options accept only `language: str | null` and `table_mode: bool`; questions are
nonblank text of at most 2000 characters. Host bindings never come from tool JSON.
The package internally depends on M1 `intake._load_material` to obtain controlled
bytes, verify real type, and check original hashes before/after the read. It does
not open model-supplied paths. HTML, mismatched types and absolute blob references
fail before provider dispatch. PDF OCR explicitly requires an unavailable
rasterizer; no dependency, local OCR engine or replacement model is installed.

Additional trusted host configuration:

- `bailian_binding`: M2 `BailianBinding`; `visual_model_id`, `ocr_model_id`, and
  optional `omni_model_id`: the exact host-selected IDs, with no fallback.
- `provider_capabilities[model_id]`: `input_modalities` array containing `image`,
  `protocol`, positive integer `max_image_bytes`, `max_pixels`, and
  `max_output_tokens`. Missing records/modalities/limits fail closed before sending.
- `uncertain_confidence_below`: finite 0..1, default 0.8.
- M2 additionally requires trusted nonblank `task_ref` and `attempt_id`; host-owned
  `data_category` defaults to `image` and must match the binding's data policy.
  I0 must bind these to the authenticated task and assign/fence attempts before
  dispatch. M3 has no durable attempt store, restart recovery or automatic retry.

The integrated M2 signatures are `BailianClient(binding, transport, secret_reader,
usage_sink)`, `request(task, binding)`, `submit(task, binding)`,
`poll(provider_job_id, binding)`, and `fetch_result(result_url, binding, *,
max_bytes=8*1024*1024, expected_mime='application/json')`. Images fit its existing
OpenAI-compatible chat payload and configurable data-policy allowlist. M3 passes
base64 data URLs; no public hosting, compression or downsampling occurs. PNG IHDR
and JPEG SOF parsing determine dimensions, without a full codec decoder. Other
image types or malformed dimension metadata carry `image_dimensions_unknown`;
no pixel size or bbox is guessed. Known byte/pixel excess is rejected.

Structured provider output requires `fields` and `tables` arrays; OCR additionally
requires `text`. Fields have `name`, `type`, verbatim `text`, interpreted `value`,
`legible` and `confidence`. Tables have 1-based `table`, declared `rows` and
`columns`, and `cells`; each cell has 1-based `row`/`column`, positive
`row_span`/`col_span`, `text`, `legible` and `confidence`. Optional bbox uses original
pixel coordinates. Missing required keys, duplicate JSON keys, nonfinite numbers
or unparseable JSON produce partial results, with raw text as derived evidence.
No fake fields are inferred from that text.

Cells retain original order and spans in data. Evidence uses the exact
`table_cell` locator contract; overlaps, out-of-bounds spans and incomplete grids
carry `table_structure_inconsistent` without padding or reordering. Bboxes become
locators only within known image dimensions; otherwise `bbox_unverifiable` is
reported. Evidence items are serialized `EvidenceItem`s, reference the original
blob, and use `ocr` for OCR extraction or `derived` for visual/Omni interpretation.
Model identity comes from the response; missing identity carries
`model_id_unconfirmed`. Finish-length, token-limit and truncated-JSON signals
produce `provider_output_truncated` and `complete: false`.

Sensitive amount/date/negation fields become `uncertain: true` on poor legibility,
low confidence or failed deterministic checks. Their value becomes their verbatim
source fragment, with `uncertain_reason`; no corrected guess is returned. Amounts
use strict decimal/grouping syntax with optional currency; dates accept legal
calendar dates with year first or explicit English month names. Ambiguous numeric
day/month dates are not guessed. Negation checks use conservative English/Chinese
markers and recognized boolean/text interpretations; this is not a semantic
proof for arbitrary prose. If an independent reading is present in the same
response's `ocr_fields`/`vl_fields` (`name`, `text`), numeric/negation disagreement
also marks the primary field uncertain. M3 does not launch a second provider call.

Usage is recorded through **the injected M2 client's**
`usage_sink.record_once(attempt_id, record)` once per dispatch, including sent
provider failures. Missing usage is null with `usage_status: unknown`, never zero.
A sink outage produces partial + `usage_record_pending` and an explicit unresolved
unknown usage reference. Pre-send rejection creates no usage record. Durable
record idempotency and any recovery belong to the host/M2 sink.

Omni evidence is labeled `purpose: specialist_comparison`, independent of ASR and
frames. Missing configuration yields `omni_not_configured`. `openai_chat` and
`openai_responses` have separate payload shapes. **M2 handoff required:** the actual
M2 `request` supports only `/chat/completions`; responses-mode Omni is therefore
unavailable with that client and has only injected-fake-client verification.
Unknown protocols are never sent. Vision and OCR do not import Omni.

The repository-root unittest command above covers M1, M2 and M3 using only
synthetic in-checkout PNG/JPEG bytes, fake transports and fake credentials. Real
provider access, OCR/vision quality, actual model IDs/limits/prices and costs are
unverified pending AUTH-2/V8. This package sends no private material and performs
no live calls. I0 still owns tool/MCP registration, Core envelope projection
(partial to unknown), host capability provenance and durable task/usage wiring.
No capability-contract change is requested. Rollback: delete the seven new M3
files and this appended section; M1/M2 files remain unchanged.

## M4 video / timeline

`video.analyze_video(material_ref: MaterialRef, question: str, options, *,
host_ctx, client) -> CapabilityResult` validates video bytes through M1, reads
original subtitles, transcribes one extracted audio track through M2, and inspects
budgeted frames through M3. It does not decode media, start subprocesses, import
Omni, upload files or read credentials. Options accept only `language`,
`audio_track`, `subtitle_track` (string or null) and `focus_ranges` (time pairs or
null). Invalid options/types fail before provider dispatch. Multiple audio tracks
require explicit selection; subtitles remain available in that unknown result.
With no subtitle selection, all embedded/sidecar subtitle tracks are read.

The host injects `media_tools: MediaToolsPort` with `probe(ref)` returning
`duration_s`, string-ID `audio_tracks` and `subtitle_tracks` (language and
embedded/sidecar origin); `extract_audio(ref, track_id) -> MaterialRef`;
`extract_frames(ref, timestamps_s) -> [{t_s, material_ref}]`; and
`read_subtitles(ref, track_id) -> [{start_s, end_s, text}]`. Missing ports return
`unavailable / media_tools_unavailable`. Extraction returns controlled derived
blobs; recovered audio references must remain stable and represent exactly one
track. M2 then chooses its single integer track using the host's `audio_profile`;
M4 never casts string video track IDs to M2 integers.

The host supplies positive `frame_budget`, `max_coverage_gap_s` (default 30),
`asr_chunk_overlap_s` (default 0), M1/M2/M3 capabilities and authenticated
`task_ref`/`attempt_id`. `video_data_category` and `audio_data_category` default
to `video` and `audio`; both scopes must be authorized. The video scope is checked
via the M2 client before any ASR send, and each actual M2/M3 request validates its
category. `binding` is M2's binding; M3's `bailian_binding` defaults to it when
absent. All external requests and usage records use the injected M2 client.
Missing usage remains unknown, never zero.

M4 derives separate attempt identities for ASR and each planned frame. An ASR
`running` result preserves M2's `job_ref`. Host-only `resume_job_ref` must match
the derived ASR attempt and an existing durable record; missing/mismatched records
return unknown without submission. Recovery uses the existing M2
`transcribe_audio(material_ref, options, *, host_ctx, client)` (options here:
`language`), which checks stored bindings and resumes that same attempt. M3 is
called as `inspect_visual(material_ref, question, options, *, host_ctx, client)`
(options here: `language`). M4 never invokes a polling loop or creates a queue.

`timeline` exposes pure functions:

- `plan_frames(duration_s, *, frame_budget, max_coverage_gap_s, focus_ranges=())
  -> FramePlan`: timestamps, uncovered ranges, coverage ratio and unknown-duration
  gap. It distributes timestamps uniformly over the selected ranges, or the full
  duration; the question is forwarded to M3 and is not parsed to guess timestamps.
- `merge_asr_chunks(chunks) -> list[Segment]`: chunks contain `offset_s`,
  `overlap_s` and raw `segments` with local `start_s`, `end_s`, `text` and optional
  `evidence_id`. Deduplication requires temporal overlap inside the declared
  overlap window and normalized equal/contained text. The more complete observed
  version survives verbatim; unrelated repetitions and the final tail survive.
- `align(segments, frames, subtitles) -> Timeline`: frames carry `t_s` and positive
  `duration_s`; ASR half-open intervals own frames, with the final endpoint
  included. Unknown segment timestamps stay null and report a gap.

Results contain independent `timeline.asr` and `timeline.subtitles`, frame
alignment, separate raw/clean ASR output, capability/v1 evidence items and an
`EvidencePack`. Original subtitle evidence refers to the original video;
frame observations use video time-range locators and link to the image evidence.
Subtitle/ASR disagreements retain both texts, kinds and time ranges in conflicts.
No combined original text is produced. Frame representative duration is the
smaller of neighboring planned-frame spacing and the host coverage gap.

`frames_seen`, `uncovered_ranges`, `coverage_ratio`, `coverage_status` and
`watched_full_video` reflect frames actually returned and inspected. Coverage
measures distance to the nearest sampled frame, not continuous viewing. Missing
coverage yields partial plus `frames_not_covering_full_video`; unknown duration
has unknown coverage and null ratio. Unrequested/duplicate extracted timestamps
are rejected before visual sends. A full-coverage flag also requires no unresolved
gaps/conflicts. Omni configuration has no effect on this path.

Offline verification uses the repository-root unittest command above, including
M1/M2/M3 and synthetic video/audio/images with injected fake transports. I0 still
owns real media tools and resource limits, controlled blob lifecycle, Core
jobs/usage, registrations and envelope projection. M2 currently emits per-sentence
`items` rather than chunk metadata; chunk merging is verified as a pure function,
not a live chunking pipeline. M3 has no durable result/attempt recovery: I0 must
fence/cache completed visual dispatches before replaying a completed video job,
and allocate a fresh parent attempt for an explicitly authorized new analysis.
No capability-contract change or third-party dependency is requested. Real media,
provider quality, paid usage and AUTH-2/V8 remain unverified; live authorization
must explicitly cover video frames and audio. Rollback deletes the five new M4
files and this appended section.
