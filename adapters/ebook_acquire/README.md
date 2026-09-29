# P4 local ebook resource flow

`EbookService` supplies find/get/acquire/deliver handlers. All state writes go through
`CoreResourcePort` to `ResourceService`, which uses the existing Core Store and blob
store. The local fixture harness binds them in process; adapters never open SQLite.
The pending SQL is additive on v8 and is deliberately not registered or numbered.

Injected ports: P2 `ExecutionPort` (no model SDK/import), P3 `PublicSearchPort`,
metadata `MetadataPort`, downloader transport/resolver, `DocumentPort`, Core resource
port. P2 runtime routing is OpenRouter, configured by integration, not this package.
Execution statuses here are `ok/partial/unknown/failed` per the P4 assignment.

Source adapters map Open Library search metadata and IA item/file metadata. Search
hits are not download evidence. IA `files(item_id)` returns individually selectable
files; no whole-item download exists. `record_candidates` stores versioned source
snapshots. The host can enrich selected search hits with this file list before
recording a new snapshot. Public web discovery never becomes a downloadable file.
Identity resolution conservatively links original titles and authors; ambiguous
model suggestions are retained as unconfirmed and cannot alter sourced ISBNs.

Deliveries persist `unknown` before any upload/send, including crashes. Unknown and
sent records block automatic resend even with a new key. Confirmation/readback must
bind receipt, current chat, evidence ref and message ID. There is no private-link
fallback in this package, so no publicly usable blob/download-link endpoint.

Integration still owns socket/CoreClient registration, live ingress/MCP transport,
P2/P3 host bindings and Lark document transport. No credentials, network implementation,
DRM/login/purchase automation, deployment or Apple Books/device claim is included.

PDF verification uses the locally tested `pypdf==6.14.2`; missing parsers fail closed
with unknown format integrity. EPUB verification uses the standard library.

Run local checks from the repository root with
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m adapters.ebook_acquire.tests.run_local`.
This runs P4 plus the existing Store tests with outbound TCP/DNS tripwires. Roll back the code via
its commit; disable new requests/deliveries and retain tables, blobs and receipts.
