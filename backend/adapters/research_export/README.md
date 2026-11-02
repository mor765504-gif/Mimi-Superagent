# Research export

`bundle.py` is an offline, task-bound `materials_pack` exporter, stdlib only.
It consumes `capability/v1` contracts. It never searches, fetches sources, reads
ambient credentials, or sends files. `mcp_server.py` and its existing
`research_export(refs=None, format='competitive_atlas', title='')` remain unchanged.
The new entry point rejects `competitive_atlas`; I0 must keep that profile routed
to the legacy tool, whose historical 12-hour default is **not** used by this API.

## Interfaces and host port

```python
resolve_bundle_refs(material_refs, *, host_ctx) -> tuple
export_bundle(task_ref, format, material_refs, *, host_ctx) -> CapabilityResult
```

`material_refs` is an explicit nonempty list/tuple of opaque reference strings or
exact `MaterialRef` instances. Empty/omitted selection is rejected, with no cache
scan. `resolve_bundle_refs` returns a tuple of validated host binding mappings
with `owner_ref`, `task_ref`, `material_ref: MaterialRef`, and `blob_path: Path`.
These mappings are host bindings, not alternate material/evidence contracts.
`BundleRefError(ValueError)` denotes a rejected selection/binding/path/hash;
output filesystem errors propagate after cleaning the current partial run.

`host_ctx` is an authenticated, host-created mapping, never a model argument:

| Field | Host responsibility |
|---|---|
| `owner_ref`, `task_ref` | Current authenticated owner and task; nonblank strings |
| `allowed_blob_roots` | Nonempty tuple/list of existing, bounded absolute directories |
| `resolve_material` | Local callback described below; recheck ACL/revocation for each ref |
| `output_root` | Bounded absolute output directory; created if absent |
| `evidence_pack` | Trusted `EvidencePack` for exactly this task |

```python
def resolve_material(ref):
    # Host lookup, after current ACL/revision checks. No network needed.
    return {
        'owner_ref': authenticated_owner,
        'task_ref': authenticated_task,
        'material_ref': material_contract,  # capability/v1 MaterialRef
        'blob_path': controlled_local_path,
    }
```

Unknown/revoked refs should raise `LookupError` or `PermissionError`. Both become
a scope rejection without echoing raw refs. `MaterialRef` contains no owner/task
binding; the host callback supplies those bindings. Model-supplied dictionaries
cannot replace them. An input `MaterialRef` must exactly match its host-resolved
revision. The exporter checks both owner and task and constrains local paths to
allowed blob roots. Symlinks and `..` paths are rejected, including symlinked
parents. Hosts should supply canonical paths (on macOS, `/private/tmp`, rather
than the `/tmp` symlink). Blob reads open each component with `O_NOFOLLOW` and
require a regular file.

The host must authenticate the context, verify locator authenticity, supply safe
opaque refs/source metadata (no credentials or signed URLs), and maintain private
directory ownership. Output roots must not be writable by untrusted concurrent
processes. This port adds no Core store, registry, schema, or new global types.

## Output and coverage

Each call makes a unique private run under `output_root`, containing `bundle/`
and `materials_pack.zip`. Archive paths start directly at `README.md`,
`report.md`, `originals/`, `derived/`, `evidence.jsonl`, and `manifest.json`.

- Original/snapshot bytes are checked against `MaterialRef.sha256` before any
  output is created and read back after writing and ZIP creation. Snapshot kind
  stays `web_snapshot`; it is not presented as an official original.
- Exact repeated materials are included once. Sanitized filenames have unique
  numeric prefixes, even for case-insensitive extraction. Raw original names,
  source refs, blob refs, and full material contracts stay in the manifest.
  Conflicting contracts for one blob ref are rejected rather than guessed.
- `report.md`, `derived/evidence.csv`, `derived/evidence.jsonl`, and
  `evidence.jsonl` share the same selected `EvidenceItem.to_dict()` rows. Each
  key item has its evidence ID, locator, original-file link, kind, scope, dates,
  and derivation refs. Markdown escapes source text. No new research or
  conclusions are generated. CSV preserves structured fields and null as JSON.
- `manifest.json` covers every other bundled file with SHA256, byte size, kind,
  source refs, and declared coverage. It excludes itself to avoid self hashing;
  `CapabilityResult.data.sha256/size` cover the final ZIP, including the manifest.
- Unknown values remain null/“未知”, never false/absent. Conflicts and missing
  items remain explicit. Unselected evidence is omitted and coverage reduced to
  partial. Missing evidence/locator/excerpt also adds a gap. Complete means only
  the scope declared by the host, not independently verified source completeness.
- Success returns `status=ok|partial`, `data.artifact_state='generated_local'`,
  absolute ZIP/directory paths, ZIP hash/size, file list, coverage, evidence refs,
  and gaps. It returns no `delivered` state or `MEDIA:` send instruction. A host
  publisher must independently establish sending, receipt, and delivered bytes.
- A write/ZIP/readback failure removes the current run, preserving earlier runs.

## Verification and integration boundary

From the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/research_export/tests -t . -v
```

Tests use only synthetic local material/resolvers. They open/extract the ZIP and
check original bytes, all manifest entries, scope rejection, unknown semantics,
same-cache task isolation, duplicate names, CSV/JSONL provenance, and cleanup.
The existing legacy suite is included unmodified.

I0 must expose the new MCP tool with host-bound context and connect S2/M1 evidence
results and the existing publisher. No F0 contract change is required. This package
does not verify real providers, Core/MCP integration, Lark sending (`AUTH-5`),
device rendering, delivery, or deployment, and does not close the full V6 gate.
It stores selected bytes in memory; large-file budgets/lifecycle/quotas belong to
the host and streaming export is not implemented. CSV exports literal source
text; consumers should import textual columns as text, not execute formulas.
Rollback: remove the five new D1 files; the legacy tool remains unchanged.
