#!/usr/bin/env python3
"""Stdio MCP server: export delegation results of the school profile as a downloadable bundle.

One tool, ``research_export``. It reads ONLY ``<profile>/cache/delegation/subagent-summary-*.txt``
(regular files, no symlinks, no path components in refs), writes ONLY under
``<profile>/cache/documents/research_export/<run>/`` (a Hermes media-delivery root), and returns
the zip path plus a ``MEDIA:`` tag so the gateway can upload it. No shell, no other paths.

Stdlib only. The profile home comes from ``RESEARCH_EXPORT_HOME`` set in the MCP config.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

REF_RE = re.compile(r'^subagent-summary-[A-Za-z0-9_.-]+\.txt$')
DEFAULT_WINDOW_HOURS = 12
MAX_INPUT_BYTES = 5 * 1024 * 1024
LIST_SEP = '; '


class ExportError(ValueError):
    pass


def _home() -> Path:
    raw = os.environ.get('RESEARCH_EXPORT_HOME', '')
    if not raw or not os.path.isabs(raw):
        raise ExportError('RESEARCH_EXPORT_HOME must be an absolute profile path')
    return Path(raw)


def _delegation_dir(home: Path) -> Path:
    return home / 'cache' / 'delegation'


def _resolve_refs(home: Path, refs) -> list[Path]:
    root = _delegation_dir(home)
    if refs:
        names = [str(r).strip() for r in refs]
        bad = [n for n in names if not REF_RE.match(n)]
        if bad:
            raise ExportError(f'refs must be bare subagent-summary-*.txt names: {bad}')
        paths = [root / n for n in names]
    else:
        cutoff = time.time() - DEFAULT_WINDOW_HOURS * 3600
        paths = sorted((p for p in root.glob('subagent-summary-*.txt') if p.lstat().st_mtime >= cutoff),
                       key=lambda p: p.lstat().st_mtime)
        if not paths:
            raise ExportError(f'no delegation results in the last {DEFAULT_WINDOW_HOURS}h; pass refs')
    for p in paths:
        st = p.lstat() if p.exists() or p.is_symlink() else None
        if st is None:
            raise ExportError(f'not found: {p.name}')
        if p.is_symlink() or not p.is_file() or p.parent != root:
            raise ExportError(f'not a regular delegation file: {p.name}')
        if st.st_size > MAX_INPUT_BYTES:
            raise ExportError(f'too large: {p.name}')
    return paths


def _cell(value) -> str:
    if isinstance(value, list):
        return LIST_SEP.join(_cell(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return ''
    return str(value)


def _write_csv(path: Path, rows: list[dict], lead: list[str]) -> None:
    keys = list(lead) + sorted({k for r in rows for k in r} - set(lead))
    with path.open('w', newline='', encoding='utf-8-sig') as fh:  # BOM: Excel opens UTF-8 correctly
        writer = csv.DictWriter(fh, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(row.get(k)) for k in keys})


def _markdown(products: list[dict], features: list[dict], unresolved: list[dict], reports: list[str]) -> str:
    names = [p['product'] for p in products]
    lines = ['# Competitive atlas', '', f'生成时间：{time.strftime("%Y-%m-%d %H:%M")}', '',
             '## 产品概览', '', '| 产品 | 功能数 | 来源数 | 未解决问题 | 输入文件 |', '|---|---|---|---|---|']
    for p in products:
        lines.append(f"| {p['product']} | {p['features']} | {p['sources']} | {p['unresolved']} | `{p['ref']}` |")
    matrix = defaultdict(Counter)
    for f in features:
        matrix[f.get('capability_domain') or '（未分类）'][f['product']] += 1
    lines += ['', '## 能力域 × 产品（功能条数）', '', '| 能力域 | ' + ' | '.join(names) + ' |',
              '|---|' + '---|' * len(names)]
    for domain in sorted(matrix, key=lambda d: -sum(matrix[d].values())):
        lines.append(f'| {domain} | ' + ' | '.join(str(matrix[domain][n] or '') for n in names) + ' |')
    lines += ['', '## 未解决问题', '']
    for u in unresolved:
        lines.append(f"- **{u['product']}** {u.get('question', '')}（{u.get('why_unresolved', '')}）")
    if reports:
        lines += ['', '## 文字报告', ''] + [f'- `reports/{r}.md`' for r in reports]
    lines += ['', '完整字段见 `features.csv` / `features.jsonl`，来源见 `sources.csv`，原始结构见 `atlas.json`。', '']
    return '\n'.join(lines)


def research_export(refs=None, format: str = 'competitive_atlas', title: str = '') -> dict:
    if format != 'competitive_atlas':
        raise ExportError('only format=competitive_atlas is supported')
    home = _home()
    paths = _resolve_refs(home, refs)
    products, features, sources, unresolved, atlas, reports = [], [], [], [], [], []
    for p in paths:
        try:
            text = p.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            raise ExportError(f'{p.name} is not UTF-8 text') from None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict) or not isinstance(data.get('features'), list):
            # A readable report (markdown/prose) rather than structured results: ship it as-is.
            if text.strip():
                reports.append((p, text))
            continue
        name = str(data.get('product') or p.stem)
        atlas.append(dict(data, product=name, _ref=p.name))
        features += [dict(f, product=name) for f in data['features'] if isinstance(f, dict)]
        sources += [dict(s, product=name) for s in data.get('sources') or [] if isinstance(s, dict)]
        unresolved += [dict(u, product=name) for u in data.get('unresolved') or [] if isinstance(u, dict)]
        products.append({'product': name, 'ref': p.name, 'features': len(data['features']),
                         'sources': len(data.get('sources') or []), 'unresolved': len(data.get('unresolved') or [])})

    if not products and not reports:
        raise ExportError('no usable delegation results')
    run = time.strftime('%Y%m%d_%H%M%S')
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', title).strip('-')[:40] or 'competitive_atlas'
    out = home / 'cache' / 'documents' / 'research_export' / f'{run}_{slug}'
    out.mkdir(parents=True, exist_ok=False)
    if reports:
        (out / 'reports').mkdir()
        for p, text in reports:
            (out / 'reports' / (p.stem + '.md')).write_text(text, encoding='utf-8')
    (out / 'atlas.json').write_text(json.dumps({'format': 'competitive_atlas', 'generated_at': run,
                                                'products': atlas}, ensure_ascii=False, indent=2), encoding='utf-8')
    with (out / 'features.jsonl').open('w', encoding='utf-8') as fh:
        for f in features:
            fh.write(json.dumps(f, ensure_ascii=False) + '\n')
    _write_csv(out / 'features.csv', features, ['product', 'feature_id', 'feature_name', 'capability_domain',
                                                'capability_subdomain', 'description'])
    _write_csv(out / 'sources.csv', sources, ['product', 'source_id', 'title', 'url', 'source_type'])
    _write_csv(out / 'unresolved.csv', unresolved, ['product', 'id', 'question', 'why_unresolved'])
    (out / 'atlas.md').write_text(_markdown(products, features, unresolved, [p.stem for p, _ in reports]),
                                  encoding='utf-8')
    zip_path = out.with_suffix('.zip')
    files = sorted(str(f.relative_to(out)) for f in out.rglob('*') if f.is_file())
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name in files:
            zf.write(out / name, f'{out.name}/{name}')
    return {'zip': str(zip_path), 'media': f'MEDIA:{zip_path}', 'files': files,
            'products': products, 'reports': [p.name for p, _ in reports],
            'totals': {'features': len(features), 'sources': len(sources), 'unresolved': len(unresolved)},
            'hint': '把 media 字段原样放进回复最后一行，网关会把 zip 发给用户。'}


SCHEMA = {'type': 'object', 'properties': {
    'refs': {'type': 'array', 'items': {'type': 'string'},
             'description': 'Bare file names in cache/delegation (subagent-summary-*.txt). Omit = last 12h.'},
    'format': {'type': 'string', 'enum': ['competitive_atlas']},
    'title': {'type': 'string', 'description': 'Short ASCII label for the bundle name.'}}}
TOOL = {'name': 'research_export', 'inputSchema': SCHEMA,
        'description': ('Export this profile\'s delegation results as a competitive atlas bundle: structured '
                        'JSON summaries become atlas.md, atlas.json, features.jsonl/csv, sources.csv, '
                        'unresolved.csv; prose reports are included under reports/. Zipped. Returns a MEDIA: '
                        'tag to send the zip to the user.'),
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'openWorldHint': False}}


def _reply(mid, result=None, error=None) -> None:
    msg = {'jsonrpc': '2.0', 'id': mid}
    msg['error' if error else 'result'] = error or result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def main() -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        mid, method = req.get('id'), req.get('method')
        if mid is None:
            continue
        if method == 'initialize':
            _reply(mid, {'protocolVersion': req.get('params', {}).get('protocolVersion', '2025-06-18'),
                         'capabilities': {'tools': {}}, 'serverInfo': {'name': 'research-export', 'version': '0.1'}})
        elif method == 'tools/list':
            _reply(mid, {'tools': tools_list()})
        elif method == 'tools/call':
            p = req.get('params', {})
            if p.get('name') == 'export_bundle':
                try:
                    result = call_tool('export_bundle', p.get('arguments', {}))
                    _reply(mid, {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}],
                                 'isError': result['status'] == 'unavailable'})
                except ValueError:
                    _reply(mid, error={'code': -32602, 'message': 'invalid_tool_arguments'})
                continue
            if p.get('name') != 'research_export':
                _reply(mid, error={'code': -32602, 'message': f"unknown tool {p.get('name')}"})
                continue
            try:
                text, err = json.dumps(research_export(**(p.get('arguments') or {})), ensure_ascii=False), False
            except (ExportError, TypeError, OSError) as exc:
                text, err = f'{type(exc).__name__}: {exc}', True
            _reply(mid, {'content': [{'type': 'text', 'text': text}], 'isError': err})
        elif method == 'ping':
            _reply(mid, {})
        else:
            _reply(mid, error={'code': -32601, 'message': f'method not found: {method}'})


def tools_list():
    # Keep the legacy launch (script path, no PYTHONPATH) dependency-free.
    return [TOOL, {
        'name': 'export_bundle',
        'description': 'Export explicitly selected materials and existing evidence into a local materials pack with originals, report and manifest.',
        'inputSchema': {'type': 'object', 'additionalProperties': False,
            'properties': {
                'task_ref': {'type': 'string', 'description': 'Must match the authenticated current task.'},
                'format': {'type': 'string', 'enum': ['materials_pack']},
                'material_refs': {'type': 'array', 'items': {'type': ['string', 'object']}}},
            'required': ['format', 'material_refs']}}]


def call_tool(name, arguments, *, host_ctx=None):
    if not __package__:
        # Trusted checkout location; model arguments never select an import path.
        root = str(Path(__file__).resolve().parents[2])
        if root not in sys.path:
            sys.path.insert(0, root)
    from adapters.capability_contracts import CapabilityResult, MaterialRef
    from adapters.grounding.mcp_server import bound, env_context, project, unavailable, validate_arguments
    from adapters.research_export.bundle import export_bundle
    if name != 'export_bundle':
        raise ValueError('unknown_tool')
    ctx = env_context() if host_ctx is None else dict(host_ctx)
    args = validate_arguments(arguments, tools_list()[1]['inputSchema'], ctx)
    if (not bound(ctx) or not callable(ctx.get('resolve_material')) or
            not ctx.get('allowed_blob_roots') or not ctx.get('output_root') or
            ctx.get('evidence_pack') is None):
        return project(unavailable('bundle_host_context_unconfigured'))
    try:
        refs = [MaterialRef.from_dict(ref) if isinstance(ref, dict) else ref for ref in args['material_refs']]
        result = export_bundle(ctx['task_ref'], args['format'], refs, host_ctx=ctx)
    except PermissionError:
        result = CapabilityResult('needs_authorization', None, (), ('material_access_denied',), (), None)
    except Exception:
        result = unavailable('bundle_host_capability_failed')
    return project(result)


if __name__ == '__main__':
    main()
