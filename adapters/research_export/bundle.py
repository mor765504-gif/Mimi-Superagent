"""Offline, task-bound materials_pack export. Publication is a separate operation."""
import csv
from contextlib import contextmanager
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import zipfile

from adapters.capability_contracts import CapabilityResult, EvidencePack, PROTOCOL_VERSION
from .refs import BundleRefError, _absolute_path, resolve_bundle_refs

PROFILES = frozenset({'materials_pack'})
CHUNK_BYTES = 1024 * 1024
DEFAULT_MAX_BUNDLE_BYTES = 512 * 1024 * 1024


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _md(value):
    if value is None:
        return '未知'
    text = html.escape(str(value), quote=False).replace('\n', '<br>').replace('\r', '')
    for char in ('\\', '`', '*', '_', '[', ']', '|', '#'):
        text = text.replace(char, '\\' + char)
    return text


@contextmanager
def _open_blob(path):
    """Open a regular file without following symlinks in any component."""
    path = _absolute_path(path)
    directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise BundleRefError('blob must remain a regular file')
            yield stream
    except OSError as exc:
        raise BundleRefError('blob is no longer safely readable') from exc
    finally:
        os.close(directory)


def _stream_digest(stream, target=None, *, max_bytes=None):
    """Hash and optionally copy bounded chunks; never buffer a whole original."""
    digest, size = hashlib.sha256(), 0
    while True:
        chunk = stream.read(CHUNK_BYTES)
        if not chunk:
            return digest.hexdigest(), size
        size += len(chunk)
        if max_bytes is not None and size > max_bytes:
            raise BundleRefError('original grew after preflight')
        digest.update(chunk)
        if target is not None:
            target.write(chunk)


def _file_digest(path):
    with _open_blob(path) as stream:
        return _stream_digest(stream)


def _filename(index, material):
    # Prefix is unique even on case-insensitive extractors. Keep the raw name in manifest.
    name = material.original_name
    if not name:
        extensions = {'text/html': '.html', 'text/plain': '.txt', 'application/pdf': '.pdf',
                      'application/json': '.json', 'image/png': '.png', 'image/jpeg': '.jpg'}
        name = 'material' + extensions.get(material.mime, '.bin')
    name = name.replace('\\', '/').rsplit('/', 1)[-1]
    name = re.sub(r'[^A-Za-z0-9._-]', '_', name).strip('.')[:100] or 'material.bin'
    return f'originals/{index:04d}-{name}'


def _csv(rows):
    stream = io.StringIO(newline='')
    fields = ['evidence_id', 'material_ref', 'locator', 'excerpt', 'evidence_kind',
              'language', 'scope', 'published_at', 'effective_at', 'retrieved_at', 'derivation_refs']
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _json(value) if value is None or isinstance(value, (dict, list))
                         else value for key, value in row.items()})
    return stream.getvalue().encode('utf-8-sig')


def _report(task_ref, pack, rows, originals, gaps, coverage):
    lines = ['# 材料与证据报告', '', f'任务：{_md(task_ref)}', '',
             f'覆盖状态：{_md(coverage["status"])}；声明范围：{_md(coverage["scope"])}',
             f'数据截至：{_md(pack.as_of)}', '', '## 原件与内容快照', '',
             '| 文件 | 类型 | 来源 | SHA256 |', '|---|---|---|---|']
    for original in originals:
        lines.append(f'| [{_md(original["original_name"])}]({original["path"]}) | '
                     f'{original["kind"]} | {_md(_json(original["source_ref"]))} | '
                     f'`{original["sha256"]}` |')
    lines += ['', '## 关键项（已有证据，不推断新结论）', '']
    for row in rows:
        material = row['material_ref']
        original = next(entry for entry in originals if entry['material_ref'] == material)
        anchor = 'evidence-' + hashlib.sha256(row['evidence_id'].encode()).hexdigest()
        lines += [f'<a id="{anchor}"></a>', f'### {_md(row["evidence_id"])}', '',
                  _md(row['excerpt']), '',
                  f'- 证据 ID：{_md(row["evidence_id"])}；类型：{row["evidence_kind"]}',
                  f'- [来源文件]({original["path"]})；locator：'
                  f'{_md(_json(row["locator"])) if row["locator"] is not None else "未知"}',
                  f'- 适用范围：{_md(row["scope"])}；语言：{_md(row["language"])}',
                  f'- 发布：{_md(row["published_at"])}；生效：{_md(row["effective_at"])}；'
                  f'取得：{_md(row["retrieved_at"])}',
                  f'- 派生来源：{_md(_json(row["derivation_refs"]))}',
                  '- 结构化原文：[evidence.jsonl](evidence.jsonl)（按 evidence_id 定位）', '']
    lines += ['## 缺口与冲突', '']
    lines += [f'- {_md(gap)}' for gap in gaps] or ['- 宿主对声明范围未报告缺口。']
    lines += ['', '未检查或未提供的信息为“未知”；缺失值保留为 null，不据此推断结论。', '',
              'MD、[CSV](derived/evidence.csv) 与 [JSONL](derived/evidence.jsonl) 来自同一组证据。', '']
    return '\n'.join(lines).encode('utf-8')


def export_bundle(task_ref, format, material_refs, *, host_ctx) -> CapabilityResult:
    """Export an explicit host-authorized selection; never send or research.

    Only materials_pack is exposed here. Existing competitive_atlas remains at
    mcp_server.research_export, with its original signature and behavior.

    host_ctx.max_bundle_bytes is a positive integer (default 512 MiB). It bounds
    all uncompressed bundle files, including derived files and the manifest,
    and the final ZIP size. Over budget returns partial / budget_exceeded with
    a standalone manifest receipt, excluded_files, and no ZIP or copied originals.
    This receipt is diagnostic metadata, not a package subject to the byte cap.
    """
    if not isinstance(format, str) or format not in PROFILES:
        raise BundleRefError('new bundle profile must be materials_pack; competitive_atlas uses legacy tool')
    records = resolve_bundle_refs(material_refs, host_ctx=host_ctx)
    if task_ref != host_ctx['task_ref']:
        raise BundleRefError('export task does not match authenticated task')
    pack = host_ctx.get('evidence_pack')
    if not isinstance(pack, EvidencePack) or pack.task_ref != task_ref:
        raise BundleRefError('host must supply an EvidencePack for this task')
    pack.validate()
    ids = [item.evidence_id for item in pack.items]
    if len(set(ids)) != len(ids):
        raise BundleRefError('ambiguous duplicate evidence_id')
    root = _absolute_path(host_ctx.get('output_root'))
    if root == Path(root.anchor):
        raise BundleRefError('output_root must be bounded')
    # Host-only port, deliberately absent from model-supplied tool arguments.
    limit = host_ctx.get('max_bundle_bytes', DEFAULT_MAX_BUNDLE_BYTES)
    if type(limit) is not int or limit <= 0:
        raise BundleRefError('host max_bundle_bytes must be a positive integer')

    selected = []
    for record in records:
        material = record['material_ref']
        if any(material == existing for existing in selected):
            continue
        # One blob identifier must not describe contradictory metadata/revisions.
        if any(material.blob_ref == existing.blob_ref for existing in selected):
            raise BundleRefError('conflicting material bindings for the same blob_ref')
        selected.append(material)
    rows = [item.to_dict() for item in pack.items if item.material_ref in selected]
    coverage = dict(pack.coverage)
    gaps = [f'missing: {_json(value)}' for value in pack.to_dict()['missing_items']]
    gaps += [f'conflict: {_json(value)}' for value in pack.to_dict()['conflicts']]
    if len(rows) != len(pack.items):
        gaps.append('selected refs cover only part of host EvidencePack')
    if coverage['status'] != 'complete':
        gaps.append('host coverage is ' + coverage['status'] + ' / 未知范围不可推定完整')
    for material in selected:
        if not any(item.material_ref == material for item in pack.items):
            gaps.append('未知：selected material has no evidence: ' + material.blob_ref)
    for row in rows:
        if row['locator'] is None:
            gaps.append('未知 locator: ' + row['evidence_id'])
        if row['excerpt'] is None:
            gaps.append('未知 excerpt: ' + row['evidence_id'])
    if gaps and coverage['status'] == 'complete':
        coverage['status'] = 'partial'

    # Validate all bytes before creating anything under the output root.
    originals, blob_paths, payloads = [], {}, {}
    for index, material in enumerate(selected, 1):
        record = next(record for record in records if record['material_ref'] == material)
        digest, size = _file_digest(record['blob_path'])
        if digest != material.sha256.lower():
            raise BundleRefError('original hash does not match MaterialRef')
        path = _filename(index, material)
        blob_paths[path] = record['blob_path']
        originals.append({'path': path, 'kind': material.kind, 'sha256': digest,
                          'size': size, 'source_ref': material.to_dict()['source_ref'],
                          'coverage': dict(coverage), 'blob_ref': material.blob_ref,
                          'original_name': material.original_name,
                          'material_ref': material.to_dict()})

    jsonl = ''.join(_json(row) + '\n' for row in rows).encode('utf-8')
    payloads.update({'evidence.jsonl': jsonl, 'derived/evidence.jsonl': jsonl,
                     'derived/evidence.csv': _csv(rows),
                     'report.md': _report(task_ref, pack, rows, originals, gaps, coverage),
                     'README.md': ('# Materials pack\n\n本包仅由宿主授权的显式 refs 生成。\n'
                         'report.md：证据报告；originals/：原件或网页快照，字节未改；\n'
                         'derived/：已有证据的 JSONL/CSV 视图，非新研究；\n'
                         'evidence.jsonl：capability/v1 EvidenceItem；manifest.json：逐件校验。\n\n'
                         '未知不是否。complete 仅适用于 manifest.coverage.scope。\n'
                         '这是本地生成文件，发送/送达由独立 publisher 核验。\n').encode('utf-8')})
    entries = list(originals)
    sources = [material.to_dict()['source_ref'] for material in selected]
    for path, content in payloads.items():
        entries.append({'path': path, 'sha256': hashlib.sha256(content).hexdigest(),
                        'size': len(content), 'kind': 'derived', 'source_ref': sources,
                        'coverage': dict(coverage)})
    manifest = {'protocol_version': PROTOCOL_VERSION, 'task_ref': task_ref,
                'owner_ref': host_ctx['owner_ref'], 'format': format,
                'artifact_state': 'generated_local', 'coverage': coverage,
                'gaps': gaps, 'conflicts': pack.to_dict()['conflicts'],
                'missing_items': pack.to_dict()['missing_items'], 'as_of': pack.as_of,
                'files': sorted(entries, key=lambda entry: entry['path']),
                'manifest_policy': 'manifest excludes itself; archive sha256 is in CapabilityResult'}
    payloads['manifest.json'] = (_json(manifest) + '\n').encode('utf-8')
    # Count original AND derived/manifest bytes before compression. Highly
    # compressible files must not evade the host's material package budget.
    requested_bytes = sum(entry['size'] for entry in entries) + len(payloads['manifest.json'])
    budget = {'status': 'within_budget', 'max_bundle_bytes': limit,
              'requested_bytes': requested_bytes, 'basis': 'uncompressed_bundle_bytes'}

    def budget_receipt(reason, *, archive_bytes=None):
        """No truncated package: retain a standalone manifest explaining omissions."""
        budget['status'] = 'budget_exceeded'
        if archive_bytes is not None:
            budget['archive_bytes'] = archive_bytes
        gaps.append('budget_exceeded: ' + reason)
        coverage['status'] = 'partial'
        manifest['artifact_state'] = 'budget_exceeded'
        manifest['budget'] = budget
        manifest['excluded_files'] = [dict(entry, status='budget_exceeded',
            coverage=dict(coverage)) for entry in manifest['files']]
        manifest['files'] = []
        manifest['manifest_policy'] = 'standalone budget receipt; no material package generated'
        receipt = run / 'manifest.json'
        receipt.write_text(_json(manifest) + '\n', encoding='utf-8')
        return CapabilityResult('partial',
            {'artifact_state': 'budget_exceeded', 'task_ref': task_ref, 'format': format,
             'manifest': str(receipt), 'files': [], 'coverage': coverage, 'budget': budget},
            tuple(row['evidence_id'] for row in rows), tuple(gaps), (), None)

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _absolute_path(root)
    run = Path(tempfile.mkdtemp(prefix='materials_pack-', dir=root))
    archive = run / 'materials_pack.zip'
    content_root = run / 'bundle'
    try:
        if requested_bytes > limit:
            return budget_receipt('uncompressed bundle exceeds host limit')
        for original in originals:
            path = original['path']
            target = content_root / path
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with _open_blob(blob_paths[path]) as source, target.open('wb') as output:
                copied = _stream_digest(source, output, max_bytes=original['size'])
            expected = (original['sha256'], original['size'])
            if copied != expected or _file_digest(target) != expected:
                raise BundleRefError('original copy hash/size mismatch')
        for path, content in payloads.items():
            target = content_root / path
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target.write_bytes(content)
            if _file_digest(target) != (hashlib.sha256(content).hexdigest(), len(content)):
                raise BundleRefError('generated file readback mismatch')
        paths = sorted([*blob_paths, *payloads])
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as zf:
            for path in paths:
                with _open_blob(content_root / path) as source, \
                        zf.open(path, 'w', force_zip64=True) as output:
                    _stream_digest(source, output)
        with zipfile.ZipFile(archive) as zf:
            if sorted(zf.namelist()) != paths:
                raise BundleRefError('archive readback mismatch')
            expected_entries = {entry['path']: (entry['sha256'], entry['size'])
                                for entry in entries}
            expected_entries['manifest.json'] = (
                hashlib.sha256(payloads['manifest.json']).hexdigest(), len(payloads['manifest.json']))
            for path in paths:
                with zf.open(path) as source:
                    if _stream_digest(source) != expected_entries[path]:
                        raise BundleRefError('archive readback mismatch')
        zip_digest, zip_size = _file_digest(archive)
        # ZIP headers can exceed a tight host limit even when payloads fit.
        if zip_size > limit:
            archive.unlink()
            shutil.rmtree(content_root)
            return budget_receipt('ZIP bytes exceed host limit', archive_bytes=zip_size)
        return CapabilityResult('partial' if gaps else 'ok',
            {'artifact_state': 'generated_local', 'task_ref': task_ref, 'format': format,
             'zip': str(archive), 'directory': str(content_root),
             'sha256': zip_digest, 'size': zip_size,
             'files': paths, 'coverage': coverage},
            tuple(row['evidence_id'] for row in rows), tuple(gaps), (), None)
    except BaseException:
        shutil.rmtree(run)
        raise
