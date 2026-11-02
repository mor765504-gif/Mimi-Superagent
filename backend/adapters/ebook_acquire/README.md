# P4 local ebook resource flow

`EbookService` supplies find/get/acquire/deliver handlers. All state writes go through
`CoreResourcePort` and `CoreClient` on the worker socket to Core `ResourceService`.
Core owns the Store, normal schema migrations and blob store; adapters never open SQLite.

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

`EbookMCPServer.from_core(worker_socket, sources=..., transport=..., resolver=...,
temp_dir=..., documents=..., scope='frugal')` assembles the MCP handler. For stdio,
call `adapters.resources.mcp_stdio.run(handler, trusted_ingress=callback)` from the
host bootstrap. The callback receives no model JSON and resolves authenticated
request keys; missing ingress fails closed for find/acquire/deliver. Core scope is
host configuration and supplies identity/chat, never model parameters. No host-only
operation or host-socket fallback is exposed. Core errors are sanitized and not retried.

Remote adoption is limited to 5 MiB decoded by the Core protocol; download applies
that cap before adoption and returns needs_user/resource_limit when exceeded.
Larger existing Core artifacts can be read in bounded chunks for delivery. There is
no streaming upload or fallback database write. Integration still owns authenticated
live ingress, P2/P3 host bindings and Lark document transport. No credentials, network implementation,
DRM/login/purchase automation, deployment or Apple Books/device claim is included.

PDF verification uses the locally tested `pypdf==6.14.2`; missing parsers fail closed
with unknown format integrity in standalone verification. MCP startup now requires
that exact pinned parser and raises an explicit install error if absent/different.
EPUB verification uses the standard library. See the
[P34 launch fragments and host factory contract](../../deploy/hermes/p34wire/README.md);
bare `-m adapters.ebook_acquire.mcp_server` fails clearly without a configured host.

Run local checks from the repository root with
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m adapters.ebook_acquire.tests.run_local`.
This runs P4 plus the existing Store tests with outbound TCP/DNS tripwires. Roll back the code via
its commit; disable new requests/deliveries and retain tables, blobs and receipts.

Additional IPC checks (real socket tests are never automatically skipped):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest adapters.ebook_acquire.tests.test_mcp_core adapters.resources.tests.test_mcp_ports -v
```

The framed in-process checks validate protocol dispatch, not AF_UNIX permissions.
A sandbox `bind` EPERM must be reported with the exact test IDs and rerun outside
that sandbox; it is not passing socket acceptance.
