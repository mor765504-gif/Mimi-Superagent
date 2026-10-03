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
