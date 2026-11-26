"""Server bridge invoking the single shared JS semantic plain-projector (V17M-W06)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import subprocess

PLAIN_PROJECTION_VERSION = 'v17m-plain/1'

_NODE_RUNNER = r"""
import { pathToFileURL } from 'node:url';
const mod = await import(pathToFileURL(process.argv[1]).href);
let raw = '';
for await (const chunk of process.stdin) raw += chunk;
const req = JSON.parse(raw || '{}');
const opts = req.options || {};
if (req.operation === 'block') {
  const text = mod.projectBlockPlainText(req.payload, opts);
  process.stdout.write(JSON.stringify({ version: mod.PLAIN_PROJECTION_VERSION, text }));
} else if (req.operation === 'message') {
  const text = mod.projectMessagePlainText(req.payload, opts);
  const blocks = Array.isArray(req.payload?.blocks)
    ? req.payload.blocks.map(b => ({
        block_id: b.block_id,
        status: b.status,
        state_revision: b.state_revision ?? 0,
        plain_text: mod.projectBlockPlainText(b, { ...opts, includeActions: false }),
      }))
    : [];
  process.stdout.write(JSON.stringify({ version: mod.PLAIN_PROJECTION_VERSION, text, blocks }));
} else if (req.operation === 'enrich_blocks') {
  const records = Array.isArray(req.payload) ? req.payload : [];
  const projected = records.map(rec => {
    const out = {
      blocks: Array.isArray(rec?.blocks)
        ? rec.blocks.map(b => mod.projectBlockPlainText(b, { ...opts, includeActions: false }))
        : [],
    };
    if (req.include_record_plain) {
      out.plain_text = mod.projectMessagePlainText(rec, { ...opts, includeActions: true });
    }
    return out;
  });
  process.stdout.write(JSON.stringify({ version: mod.PLAIN_PROJECTION_VERSION, records: projected }));
} else {
  throw new Error('unsupported_plain_operation:' + String(req.operation));
}
""".strip()


class PlainProjectionUnavailable(RuntimeError):
    """Raised when the canonical JS plain-projector cannot be executed."""


def find_projector_path(root: Path | str | None = None) -> Path:
    if root is not None:
        base = Path(root).resolve()
        candidate = base / 'web' / 'shared' / 'genui' / 'plain-projector.js'
        if candidate.is_file():
            return candidate
        alt = base / 'frontend' / 'web' / 'shared' / 'genui' / 'plain-projector.js'
        if alt.is_file():
            return alt
    default_path = Path(__file__).resolve().parents[3] / 'web' / 'shared' / 'genui' / 'plain-projector.js'
    return default_path


def _run_node(request_payload: dict, *, root: Path | str | None = None,
              projector_path: Path | str | None = None, node: str | None = None) -> dict:
    script = Path(projector_path).resolve() if projector_path else find_projector_path(root)
    node_bin = node or shutil.which('node')
    if not node_bin or not script.is_file():
        raise PlainProjectionUnavailable('Canonical plain-projector.js or node runtime is not available')
    try:
        completed = subprocess.run(
            [node_bin, '--input-type=module', '-e', _NODE_RUNNER, str(script)],
            input=json.dumps(request_payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PlainProjectionUnavailable('Canonical plain-projector execution failed') from exc
    if completed.returncode != 0:
        detail = (completed.stderr or '').strip()[-500:]
        raise PlainProjectionUnavailable(f'Canonical plain-projector failed: {detail}')
    try:
        return json.loads(completed.stdout)
    except ValueError as exc:
        raise PlainProjectionUnavailable('Canonical plain-projector returned invalid JSON') from exc


def project_block_plain(block: dict | str, *, options: dict | None = None,
                        root: Path | str | None = None,
                        projector_path: Path | str | None = None) -> dict:
    opts = {'includeActions': True, **(options or {})}
    return _run_node(
        {'operation': 'block', 'payload': block, 'options': opts},
        root=root,
        projector_path=projector_path,
    )


def project_message_plain(record: dict | str, *, options: dict | None = None,
                          root: Path | str | None = None,
                          projector_path: Path | str | None = None) -> dict:
    opts = {'includeActions': True, **(options or {})}
    return _run_node(
        {'operation': 'message', 'payload': record, 'options': opts},
        root=root,
        projector_path=projector_path,
    )


def enrich_records_plain(records: list[dict], *, include_record_plain: bool = False,
                         root: Path | str | None = None,
                         projector_path: Path | str | None = None) -> list[dict]:
    if not records:
        return []
    result = _run_node(
        {
            'operation': 'enrich_blocks',
            'payload': records,
            'include_record_plain': bool(include_record_plain),
            'options': {},
        },
        root=root,
        projector_path=projector_path,
    )
    version = result.get('version') or PLAIN_PROJECTION_VERSION
    projected_list = result.get('records') or []
    enriched: list[dict] = []
    for rec, proj in zip(records, projected_list):
        copied = copy.deepcopy(rec)
        block_plains = proj.get('blocks') or []
        for blk, plain_text in zip(copied.get('blocks') or [], block_plains):
            blk['plain_text'] = plain_text
            blk['plain_projection_version'] = version
        if include_record_plain and 'plain_text' in proj:
            copied['plain_text'] = proj['plain_text']
            copied['plain_projection_version'] = version
        enriched.append(copied)
    return enriched
