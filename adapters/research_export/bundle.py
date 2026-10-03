"""Offline, task-bound materials_pack export. Publication is a separate operation."""
import csv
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


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _md(value):
    if value is None:
        return '未知'
    text = html.escape(str(value), quote=False).replace('\n', '<br>').replace('\r', '')
    for char in ('\\', '`', '*', '_', '[', ']', '|', '#'):
        text = text.replace(char, '\\' + char)
    return text


def _read_blob(path):
    """Open every component without following symlinks, then read a regular file."""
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
            return stream.read()
    except OSError as exc:
        raise BundleRefError('blob is no longer safely readable') from exc
    finally:
        os.close(directory)


def _filename(index, material):
    # Prefix is unique even on case-insensitive extractors. Keep the raw name in manifest.
    name = (material.original_name or 'material.bin').replace('\\', '/').rsplit('/', 1)[-1]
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
    originals, payloads = [], {}
    for index, material in enumerate(selected, 1):
        record = next(record for record in records if record['material_ref'] == material)
        content = _read_blob(record['blob_path'])
        digest = hashlib.sha256(content).hexdigest()
        if digest != material.sha256.lower():
            raise BundleRefError('original hash does not match MaterialRef')
        path = _filename(index, material)
        payloads[path] = content
        originals.append({'path': path, 'kind': material.kind, 'sha256': digest,
                          'size': len(content), 'source_ref': material.to_dict()['source_ref'],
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
        if path.startswith('originals/'):
            continue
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

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _absolute_path(root)
    run = Path(tempfile.mkdtemp(prefix='materials_pack-', dir=root))
    archive = run / 'materials_pack.zip'
    content_root = run / 'bundle'
    try:
        for path, content in payloads.items():
            target = content_root / path
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target.write_bytes(content)
            if target.read_bytes() != content:
                raise BundleRefError('generated file readback mismatch')
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(payloads):
                zf.write(content_root / path, path)
        with zipfile.ZipFile(archive) as zf:
            if len(zf.namelist()) != len(payloads) or any(
                    zf.read(path) != content for path, content in payloads.items()):
                raise BundleRefError('archive readback mismatch')
        zip_bytes = archive.read_bytes()
        return CapabilityResult('partial' if gaps else 'ok',
            {'artifact_state': 'generated_local', 'task_ref': task_ref, 'format': format,
             'zip': str(archive), 'directory': str(content_root),
             'sha256': hashlib.sha256(zip_bytes).hexdigest(), 'size': len(zip_bytes),
             'files': sorted(payloads), 'coverage': coverage},
            tuple(row['evidence_id'] for row in rows), tuple(gaps), (), None)
    except BaseException:
        shutil.rmtree(run)
        raise
