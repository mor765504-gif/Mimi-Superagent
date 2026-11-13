#!/usr/bin/env python3
"""Stdio MCP server: export delegation results of the school profile as a downloadable bundle.

One tool, ``research_export``. It reads ONLY ``<profile>/cache/delegation/subagent-summary-*.txt``
(regular files, no symlinks, no path components in refs), writes ONLY under
``<profile>/cache/documents/research_export/<run>/`` (a Hermes media-delivery root), and returns
the zip path plus a ``MEDIA:`` tag so the gateway can upload it. No shell, no other paths.

Stdlib only. The profile home comes from ``RESEARCH_EXPORT_HOME`` set in the MCP config.
"""
from __future__ import annotations

from contextlib import contextmanager
import csv
import io
import json
import os
import re
import sys
import stat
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
    path = Path(raw)
    if '..' in path.parts or path == Path(path.anchor):
        raise ExportError('profile must be bounded without parent traversal')
    return path


def _delegation_dir(home: Path) -> Path:
    return home / 'cache' / 'delegation'


@contextmanager
def _open_profile(home: Path):
    """The configured profile is a trusted anchor and may use a host alias."""
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _open_directory(path: Path, *, home: Path, profile: int, create=False):
    """Traverse below the selected profile without following descendants."""
    parts = path.relative_to(home).parts
    if '..' in parts:
        raise ExportError('directory escapes profile')
    fd = os.dup(profile)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _resolve_refs(home: Path, refs, *, directory) -> list[Path]:
    root = _delegation_dir(home)
    if refs:
        names = [str(r).strip() for r in refs]
        bad = [n for n in names if not REF_RE.fullmatch(n)]
        if bad:
            raise ExportError(f'refs must be bare subagent-summary-*.txt names: {bad}')
    else:
        cutoff = time.time() - DEFAULT_WINDOW_HOURS * 3600
        recent = []
        for name in os.listdir(directory):
            if REF_RE.fullmatch(name):
                st = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if st.st_mtime >= cutoff:
                    recent.append((st.st_mtime, name))
        names = [name for _, name in sorted(recent)]
        if not names:
            raise ExportError(f'no delegation results in the last {DEFAULT_WINDOW_HOURS}h; pass refs')
    return [root / name for name in names]


def _read_refs(home: Path, refs, *, profile: int):
    with _open_directory(_delegation_dir(home), home=home, profile=profile) as directory:
        for path in _resolve_refs(home, refs, directory=directory):
            try:
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            except OSError as exc:
                raise ExportError(f'not a safely readable delegation file: {path.name}') from exc
            with os.fdopen(fd, 'rb') as stream:
                st = os.fstat(stream.fileno())
                if not stat.S_ISREG(st.st_mode):
                    raise ExportError(f'not a regular delegation file: {path.name}')
                if st.st_size > MAX_INPUT_BYTES:
                    raise ExportError(f'too large: {path.name}')
                raw = stream.read(MAX_INPUT_BYTES + 1)
                if len(raw) > MAX_INPUT_BYTES:
                    raise ExportError(f'too large: {path.name}')
            try:
                yield path, raw.decode('utf-8')
            except UnicodeDecodeError:
                raise ExportError(f'{path.name} is not UTF-8 text') from None


def _write_bundle(out: Path, payloads: dict, *, home: Path, profile: int):
    """Bind every output, including the ZIP, to non-following directory FDs."""
    with _open_directory(out.parent, home=home, profile=profile, create=True) as parent:
        os.mkdir(out.name, mode=0o700, dir_fd=parent)
        directory = os.open(out.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        reports_fd = None
        try:
            if any(name.startswith('reports/') for name in payloads):
                os.mkdir('reports', mode=0o700, dir_fd=directory)
                reports_fd = os.open('reports', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                     dir_fd=directory)
            for name, content in payloads.items():
                # Generated names only. Writes stay bound to the opened run.
                target = reports_fd if name.startswith('reports/') else directory
                fd = os.open(Path(name).name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=target)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(content)
            zip_name = out.name + '.zip'
            fd = os.open(zip_name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=parent)
            with os.fdopen(fd, 'w+b') as stream:
                with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
                    for name in sorted(payloads):
                        archive.writestr(f'{out.name}/{name}', payloads[name])
                archive_stat = os.fstat(stream.fileno())
            # Do not publish a MEDIA path after a concurrent ancestor switch.
            with _open_profile(home) as current_profile, \
                    _open_directory(out.parent, home=home, profile=current_profile) as current_parent, \
                    _open_directory(out, home=home, profile=current_profile) as current:
                if (not os.path.samestat(os.fstat(current_profile), os.fstat(profile))
                        or not os.path.samestat(os.fstat(current_parent), os.fstat(parent))
                        or not os.path.samestat(os.fstat(current), os.fstat(directory))):
                    raise ExportError('export directory changed')
            st = os.stat(zip_name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode) or not os.path.samestat(st, archive_stat):
                raise ExportError('export archive changed')
        finally:
            if reports_fd is not None:
                os.close(reports_fd)
            os.close(directory)


def _cell(value) -> str:
    if isinstance(value, list):
        return LIST_SEP.join(_cell(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return ''
    return str(value)


def _csv_bytes(rows: list[dict], lead: list[str]) -> bytes:
    keys = list(lead) + sorted({k for r in rows for k in r} - set(lead))
    with io.StringIO(newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(row.get(k)) for k in keys})
        return fh.getvalue().encode('utf-8-sig')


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
    with _open_profile(home) as profile:
        products, features, sources, unresolved, atlas, reports = [], [], [], [], [], []
        for p, text in _read_refs(home, refs, profile=profile):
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
        payloads = {}
        for p, text in reports:
            payloads['reports/' + p.stem + '.md'] = text.encode('utf-8')
        payloads['atlas.json'] = json.dumps({'format': 'competitive_atlas', 'generated_at': run,
                                            'products': atlas}, ensure_ascii=False, indent=2).encode('utf-8')
        payloads['features.jsonl'] = ''.join(json.dumps(f, ensure_ascii=False) + '\n' for f in features).encode('utf-8')
        payloads['features.csv'] = _csv_bytes(features, ['product', 'feature_id', 'feature_name', 'capability_domain',
                                                       'capability_subdomain', 'description'])
        payloads['sources.csv'] = _csv_bytes(sources, ['product', 'source_id', 'title', 'url', 'source_type'])
        payloads['unresolved.csv'] = _csv_bytes(unresolved, ['product', 'id', 'question', 'why_unresolved'])
        payloads['atlas.md'] = _markdown(products, features, unresolved, [p.stem for p, _ in reports]).encode('utf-8')
        _write_bundle(out, payloads, home=home, profile=profile)
        zip_path = out.with_suffix('.zip')
        files = sorted(payloads)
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


MAX_REQUEST_CHARS = 1024 * 1024


def main() -> None:
    while True:
        line = sys.stdin.readline(MAX_REQUEST_CHARS + 1)
        if not line:
            break
        if len(line) > MAX_REQUEST_CHARS:
            while line and not line.endswith('\n'):
                line = sys.stdin.readline(MAX_REQUEST_CHARS + 1)
            _reply(None, error={"code": -32600, "message": "request too large"})
            continue
        if not line.strip():
            continue
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            _reply(None, error={"code": -32700, "message": "parse error"})
            continue
        if (not isinstance(req, dict) or not isinstance(req.get("method"), str)
                or ("jsonrpc" in req and req["jsonrpc"] != "2.0")
                or ("id" in req and (type(req["id"]) not in (str, int) and req["id"] is not None))):
            _reply(None, error={"code": -32600, "message": "invalid request"})
            continue
        mid, method = req.get("id"), req.get("method")
        params = req.get("params", {})
        if (not isinstance(params, dict)
                or (method == "tools/call" and
                    (not isinstance(params.get("name"), str)
                     or not isinstance(params.get("arguments", {}), dict)))):
            if mid is not None:
                _reply(mid, error={"code": -32602, "message": "invalid params"})
            continue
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
