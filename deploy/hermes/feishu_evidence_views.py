"""Host-owned capability/v1 JSON to the existing Lark semantic result contract.

No adapter imports, I/O, model evidence, publisher receipts or new renderer.
Unshaped reference/gap records are interpreted conservatively, never dumped.
"""
from collections import Counter
from datetime import datetime
import math
import re
from urllib.parse import urlsplit
from feishu_result_cards import validate_result, render_result, card_metrics, CardLimitExceeded

VIEWS = ('evidence', 'applicability', 'timing', 'gaps', 'original', 'export', 'corrections')
_STATUSES = {'ok', 'partial', 'empty', 'unavailable', 'needs_authorization', 'running', 'failed', 'unknown'}
_KINDS = {'original', 'web_snapshot', 'transcript_raw', 'transcript_clean', 'translation', 'summary', 'ocr', 'derived'}
_RESULT = {'status', 'data', 'evidence_refs', 'gaps', 'usage_refs', 'job_ref'}
_PACK = {'task_ref', 'items', 'conflicts', 'missing_items', 'coverage', 'as_of'}
_ITEM = {'evidence_id', 'material_ref', 'locator', 'excerpt', 'evidence_kind', 'language', 'scope',
         'published_at', 'effective_at', 'retrieved_at', 'derivation_refs'}
_MATERIAL = {'source_ref', 'revision', 'sha256', 'mime', 'original_name', 'blob_ref', 'fetched_at', 'locators', 'kind'}
_PROFILE = {'source_id', 'authority', 'jurisdiction', 'campus', 'topic', 'official_urls', 'language',
            'valid_from', 'valid_to', 'reviewed_at', 'access_mode'}
_LABELS = dict(zip(VIEWS, ('证据', '适用条件', '资料时间', '缺口', '原文', '导出包', '更正背景')))
_UNCOVERED = 'large_table_requires_document_or_attachment'
_GAP_STATES = {'body_unread': ('todo', '未读'), 'fetch_failed': ('bad', '读取失败'), 'search_failed': ('bad', '检索失败')}


def _require(condition):
    if not condition:
        raise ValueError('invalid_capability_v1')


def _object(value, fields):
    _require(isinstance(value, dict) and set(value) == fields)


def _array(value):
    _require(isinstance(value, list))


def _string(value, nullable=True):
    _require((nullable and value is None) or (isinstance(value, str) and bool(value.strip())))


def _time(value, nullable=True):
    _string(value, nullable)
    if value is not None:
        try:
            _require(datetime.fromisoformat(value.replace('Z', '+00:00')).utcoffset() is not None)
        except (ValueError, OverflowError) as exc:
            raise ValueError('invalid_capability_v1_timestamp') from exc


def _json(value):
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        _require(math.isfinite(value))
    elif isinstance(value, dict):
        for key, child in value.items():
            _require(isinstance(key, str)); _json(child)
    elif isinstance(value, list):
        for child in value:
            _json(child)
    else:
        _require(False)


def _refs(value):
    _array(value)
    for ref in value:
        _require(isinstance(ref, (str, dict)) and bool(ref))
        if isinstance(ref, str):
            _string(ref, False)


def _coverage(value):
    _object(value, {'status', 'scope'})
    _require(isinstance(value['status'], str) and value['status'] in {'complete', 'partial', 'unknown'})
    _string(value['scope'], False)


def _result(value):
    _object(value, _RESULT); _json(value)
    _require(isinstance(value['status'], str) and value['status'] in _STATUSES)
    _refs(value['evidence_refs']); _refs(value['usage_refs']); _array(value['gaps'])
    _string(value['job_ref'])
    _require(value['status'] != 'ok' or not value['gaps'])
    _require(value['status'] != 'running' or value['job_ref'] is not None)
    _require(value['status'] != 'empty' or (not value['gaps'] and value['data'] in (None, [], {})))
    if isinstance(value['data'], dict) and 'coverage' in value['data']:
        _coverage(value['data']['coverage'])


def _locator(value):
    if value is None:
        return
    shapes = {'page': ('page',), 'paragraph': ('paragraph',), 'time_range': ('start_s', 'end_s'),
              'bbox': ('x', 'y', 'width', 'height'), 'table_cell': ('table', 'row', 'column'), 'dom_path': ('path',)}
    _require(isinstance(value, dict) and isinstance(value.get('kind'), str) and value['kind'] in shapes)
    kind = value['kind']; _object(value, {'kind', *shapes[kind]})
    for key in shapes[kind]:
        number = value[key]
        if kind == 'dom_path':
            _string(number, False)
        elif kind in ('page', 'paragraph', 'table_cell'):
            _require(type(number) is int and number >= 1)
        else:
            _require(type(number) in (int, float) and math.isfinite(number) and number >= 0)
    if kind == 'time_range':
        _require(value['end_s'] > value['start_s'])
    if kind == 'bbox':
        _require(value['width'] > 0 and value['height'] > 0)


def _profile(value):
    _object(value, _PROFILE); _string(value['source_id'], False)
    for field in ('authority', 'jurisdiction', 'campus', 'topic', 'language', 'access_mode'):
        _string(value[field])
    _array(value['official_urls'])
    for url in value['official_urls']:
        _string(url, False)
        parsed = urlsplit(url)
        _require(parsed.scheme in ('https', 'http') and bool(parsed.hostname) and
                 parsed.username is None and parsed.password is None)
        parsed.port
    for field in ('valid_from', 'valid_to', 'reviewed_at'):
        _time(value[field])
    if value['valid_from'] and value['valid_to']:
        _require(datetime.fromisoformat(value['valid_from'].replace('Z','+00:00')) <=
                 datetime.fromisoformat(value['valid_to'].replace('Z','+00:00')))


def _validate(view, result, pack, export):
    _require(isinstance(view, str) and view in VIEWS); _result(result)
    if pack is not None:
        _object(pack, _PACK); _json(pack); _string(pack['task_ref'], False)
        for field in ('items', 'missing_items', 'conflicts'):
            _array(pack[field])
        _coverage(pack['coverage']); _time(pack['as_of'])
        _require(not (pack['conflicts'] or pack['missing_items']) or pack['coverage']['status'] != 'complete')
        for item in pack['items']:
            _object(item, _ITEM); _string(item['evidence_id'], False)
            _require(isinstance(item['evidence_kind'], str) and item['evidence_kind'] in _KINDS)
            for field in ('excerpt', 'language', 'scope'):
                _string(item[field])
            for field in ('published_at', 'effective_at', 'retrieved_at'):
                _time(item[field])
            _locator(item['locator']); _refs(item['derivation_refs'])
            material = item['material_ref']; _object(material, _MATERIAL)
            _require(isinstance(material['source_ref'], dict) and bool(material['source_ref']))
            for field in ('revision', 'original_name'):
                _string(material[field])
            for field in ('mime', 'blob_ref'):
                _string(material[field], False)
            _require(isinstance(material['sha256'], str) and re.fullmatch(r'[a-fA-F0-9]{64}', material['sha256']) is not None)
            _require(isinstance(material['kind'], str) and material['kind'] in ('original', 'web_snapshot'))
            if item['evidence_kind'] in ('original', 'web_snapshot'):
                _require(item['evidence_kind'] == material['kind'])
            _time(material['fetched_at'], False); _array(material['locators'])
            for loc in material['locators']:
                _require(loc is not None); _locator(loc)
            embedded = material['source_ref'].get('source_profile')
            if embedded is not None:
                _profile(embedded)
    if export is not None:
        _result(export)
        data = export['data']
        if data is not None:
            _require(isinstance(data, dict))
            for field in ('artifact_state', 'sha256'):
                if field in data:
                    _string(data[field])
            if data.get('sha256') is not None:
                _require(re.fullmatch(r'[a-fA-F0-9]{64}', data['sha256']) is not None)
            if data.get('size') is not None:
                _require(type(data['size']) is int and data['size'] >= 0)
            if data.get('files') is not None:
                _array(data['files'])
    data = result['data'] if isinstance(result['data'], dict) else {}
    if data.get('source_profile') is not None:
        _profile(data['source_profile'])
    profiles = data.get('source_profiles')
    if profiles is None:
        profiles = {}
    _require(isinstance(profiles, (dict, list)))
    for profile in (profiles.values() if isinstance(profiles, dict) else profiles):
        _profile(profile)


def _safe(value):
    """Display selected scalar facts only; never expose opaque/private URLs."""
    if value is None:
        return '未知'
    _require(isinstance(value, (str, int, float)))
    text = str(value)
    text = re.sub(r'https?://\S+', '链接已隐藏', text)
    text = re.sub(r'(?:private|blob|signed):\S+', '私有引用已隐藏', text)
    text = ''.join(c if ord(c) >= 32 and not (0x1F000 <= ord(c) <= 0x1FAFF or 0x2300 <= ord(c) <= 0x27FF or ord(c) in (0xA9, 0xAE, 0x200D, 0x20E3, 0xFE0F)) else ' ' for c in text)
    return text.strip() or '未知'


def _display(value, limit=512):
    text = _safe(value)
    return text if len(text) <= limit else '内容较长，请查看明细文档或导出包'


def _cover(result, pack):
    if pack is not None:
        return pack['coverage']
    data = result['data'] if isinstance(result['data'], dict) else {}
    return data.get('coverage', {'status':'unknown', 'scope':'未知'})


def _conclusion(result, coverage):
    status = result['status']
    fixed = {'running':'还在处理', 'unknown':'结果未知', 'needs_authorization':'需要授权',
             'unavailable':'暂不可用', 'failed':'处理失败', 'empty':'无结果'}
    if status in fixed:
        return fixed[status]
    if status == 'partial' or coverage['status'] == 'partial':
        return '部分取得'
    return '已齐' if status == 'ok' and coverage['status'] == 'complete' else '覆盖未知'


def _row(title, subtitle='', status=('info', '未知')):
    return dict(title=_display(title), subtitle=_display(subtitle) if subtitle else '',
                status_class=status[0], status_text=status[1])


def _item_status(item):
    if item['excerpt'] is not None:
        return ('ok', '有原文') if item['locator'] is not None else ('maybe', '无定位')
    return 'info', '未知'


def _location(locator):
    if locator is None:
        return '定位：未知'
    kind = locator['kind']
    if kind == 'page':
        return '页码 '+str(locator['page'])
    if kind == 'paragraph':
        return '段落 '+str(locator['paragraph'])
    if kind == 'time_range':
        return '%s–%s 秒' % (locator['start_s'], locator['end_s'])
    if kind == 'table_cell':
        return '表 %s 行 %s 列 %s' % (locator['table'], locator['row'], locator['column'])
    if kind == 'bbox':
        return '区域 x=%s y=%s 宽=%s 高=%s' % (locator['x'], locator['y'], locator['width'], locator['height'])
    return '文档位置：'+_display(locator['path'])


def _gap_rows(result, pack, export=None):
    missing = pack['missing_items'] if pack else []
    conflicts = pack['conflicts'] if pack else []
    entries = list(missing)+list(result['gaps'])
    if export and export is not result:
        entries += export['gaps']
    output = []
    for gap in entries:
        code = gap.get('code') if isinstance(gap, dict) else None
        status = _GAP_STATES.get(code, ('info', '未知')) if isinstance(code, str) else ('info', '未知')
        description = gap.get('detail', gap.get('message')) if isinstance(gap, dict) else gap
        if not isinstance(description, (str, int, float)):
            description = None
        output.append(_row('缺口：'+status[1], _display(description), status))
    for conflict in conflicts:
        description = conflict.get('detail', conflict.get('message')) if isinstance(conflict, dict) else conflict
        if not isinstance(description, (str, int, float)):
            description = None
        output.append(_row('来源冲突', _display(description), ('maybe','有冲突')))
    return output


def _source_profile(item, result):
    ref = item['material_ref']['source_ref']
    if isinstance(ref.get('source_profile'), dict):
        return ref['source_profile']
    data = result['data'] if isinstance(result['data'], dict) else {}
    source_id = ref.get('source_id')
    profiles = data.get('source_profiles')
    if profiles is None:
        profiles = {}
    if isinstance(profiles, list):
        profiles = {profile['source_id']:profile for profile in profiles}
    if isinstance(source_id, str) and source_id in profiles:
        return profiles[source_id]
    profile = data.get('source_profile') or {}
    return profile if profile.get('source_id') == source_id else {}


def _times(item):
    return '；'.join(label+'：'+_safe(item[field]) for label, field in
        (('发布时间','published_at'), ('生效时间','effective_at'), ('检索时间','retrieved_at')))


def _semantic_rows(view, result, pack, export, detail_document_url):
    items = pack['items'] if pack else []
    gaps = _gap_rows(result, pack, export if view=='export' else None)
    output = []
    if view == 'export':
        exp = export if export is not None else result
        data = exp['data'] if isinstance(exp['data'], dict) else {}
        state = data.get('artifact_state')
        generated = state == 'generated_local'
        output.append(_row('导出包', '文件状态：'+('已生成' if generated else '未知'),
                           ('ok','已生成') if generated else ('info','未知')))
        for label, value in (('校验摘要', data.get('sha256', '')[:12] if data.get('sha256') else None),
                             ('字节数', data.get('size')), ('文件数', len(data['files']) if data.get('files') is not None else None)):
            output.append(_row(label+'：'+_safe(value)))
        coverage = data.get('coverage', {'status':'unknown','scope':'未知'})
        output.append(_row('覆盖状态：'+{'complete':'已齐','partial':'部分取得','unknown':'未知'}[coverage['status']],
                           '声明范围：'+_safe(coverage['scope'])))
        output += gaps
        if not gaps:
            output.append(_row('已报告缺口：0', '仅反映宿主已报告项', ('info','记录')))
        return output
    if view == 'gaps':
        return gaps or [_row('无结果' if result['status']=='empty' else '已报告缺口：0',
                            '仅反映宿主已报告项', ('info','记录'))]
    if view == 'corrections':
        groups = {}
        by_id = {item['evidence_id']:item for item in items}
        for item in items:
            for ref in item['derivation_refs']:
                if not isinstance(ref, dict):
                    continue
                if ref.get('kind')=='syndication' and isinstance(ref.get('group_id'),str):
                    groups.setdefault(ref['group_id'],set()).add(item['evidence_id'])
                if ref.get('kind')=='corrects':
                    target = ref.get('evidence_id')
                    original = by_id.get(target) if isinstance(target,str) else None
                    output.append(_row('原版：'+_safe(target), _times(original) if original else
                        '发布时间：未知；生效时间：未知；检索时间：未知'))
                    output.append(_row('更正版：'+_safe(item['evidence_id']), _times(item), _item_status(item)))
        syndications = [_row('转载组：'+_display(group, 200), '共 %d 项'%len(members), ('info','转载'))
                        for group,members in groups.items()]
        return syndications+output+gaps or [_row('更正关系：未知')]
    for item in items:
        title = '证据：'+_display(item['evidence_id'], 200)
        if view in ('evidence','original'):
            excerpt = item['excerpt']
            if excerpt is not None and len(excerpt)>200:
                text = '原文较长，请查看'+('明细文档或导出包' if detail_document_url else '导出包或明细文档')
            else:
                text = '原文：'+_safe(excerpt)
            ref = item['material_ref']['source_ref']
            source = _source_profile(item, result)
            row = _row(title, text+'；'+_location(item['locator'])+'；来源：'+_safe(ref.get('source_id') or ref.get('site_ref'))+'；检索时间：'+_safe(item['retrieved_at']), _item_status(item))
            url = _original_url(ref.get('url')) or next((_original_url(u) for u in source.get('official_urls', ()) if _original_url(u)), None)
            if url: row['source_url'] = url
            output.append(row)
        elif view == 'timing':
            for label, value in (('发布时间', item['published_at']), ('生效时间', item['effective_at']),
                ('检索时间', item['retrieved_at']), ('取得时间', item['material_ref']['fetched_at'])):
                output.append(_row(label+'：'+_safe(value), title))
        elif view == 'applicability':
            profile = _source_profile(item,result)
            for label, value in (('适用范围',item['scope']), ('司法辖区',profile.get('jurisdiction')),
                ('校区',profile.get('campus')), ('有效起始',profile.get('valid_from')), ('有效截止',profile.get('valid_to'))):
                output.append(_row(label+'：'+_safe(value), title))
    if not output:output=[_row('证据：未知','来源：未知；检索时间：未知')]
    return output+gaps


def _payload(conclusion, view, rows, document):
    normalized = [dict(row, id='r'+str(index)) for index,row in enumerate(rows)]
    return dict(conclusion=conclusion, groups=[dict(id='evidence-view',title=_LABELS[view],rows=normalized)],
                detail_document_url=document or '')


def _summary(view, result, pack, export, document, full_rows, file_delivery=None):
    coverage = _cover(result,pack)
    attention = [row for row in full_rows if row['status_class'] in ('maybe','todo','bad')]
    gaps = _gap_rows(result,pack,export if view=='export' else None)
    output = [_row('摘要：证据 %d 项；语义行 %d 行' % (len(pack['items']) if pack else 0,len(full_rows)),
                   '覆盖状态：'+{'complete':'已齐','partial':'部分取得','unknown':'未知'}[coverage['status']]),
              _row('关注项 %d 项；缺口/冲突 %d 项'%(len(attention),len(gaps)),
                   '声明范围：'+_display(coverage['scope'],350))]
    items = pack['items'] if pack else []
    sources = {str(item['material_ref']['source_ref'].get('source_id') or item['material_ref']['source_ref'].get('site_ref') or '未知') for item in items}
    times = sorted(item['retrieved_at'] for item in items if item['retrieved_at'])
    timing = ('最早 '+times[0]+'；最晚 '+times[-1]) if times else '未知'
    output.append(_row('来源：%d 个已报告来源'%len(sources) if sources else '来源：未知',
        '检索时间：'+timing+'；检索时间未知 %d 项'%(len(items)-len(times))))
    counts = Counter(row['status_text'] for row in attention)
    counts.update(row['status_text'] for row in gaps if row['status_class']=='info')
    if counts:
        output.append(_row('关注与缺口汇总', '；'.join('%s %d 项'%(key,num) for key,num in sorted(counts.items())), ('maybe','待核')))
    # Bounded individual issues; the aggregate retains every warning category.
    output += gaps[:3]
    if view == 'corrections':
        corrections = sum(row['title'].startswith('更正版：') for row in full_rows)
        output.append(_row('独立更正：%d 组' % corrections,
                           '原版与更正版的独立时间保留在全量明细中', ('info','更正')))
    if view == 'export':
        # Export metadata stays useful even when the associated evidence is large.
        output += full_rows[:5]
    artifact = export if export is not None else (result if view=='export' else None)
    attachment = bool(artifact and isinstance(artifact['data'],dict) and artifact['data'].get('artifact_state')=='generated_local')
    if file_delivery:
        pass # The host-confirmed file note is a separate group at the card bottom.
    elif document:
        output.append(dict(_row('打开明细','查看宿主提供的文档',('info','明细')),source_url=document))
    elif attachment:
        output.append(_row('全量明细请查看导出包', '已生成；附件交付由宿主处理', ('info','明细')))
    else:
        output.append(_row('全量明细需要文档或附件', '未覆盖：'+_UNCOVERED, ('todo','待补')))
    return output


def _redact(rows, pack, export):
    private = []
    if pack:
        private += [item['material_ref']['blob_ref'] for item in pack['items']]
    if export and isinstance(export['data'], dict):
        private += [export['data'].get(key) for key in ('zip', 'directory')]
    private = sorted({value for value in private if isinstance(value,str) and value}, key=len, reverse=True)
    for row in rows:
        for key in ('title', 'subtitle'):
            for value in private:
                row[key] = row[key].replace(value, '私有引用已隐藏')


def build_evidence_view(view, *, result, pack=None, export=None, detail_document_url=None, file_delivery=None):
    """Return only validate_result fields; uncovered is a summary fact, not a new type."""
    _validate(view,result,pack,export)
    if file_delivery is not None:
        _require(isinstance(file_delivery,dict) and set(file_delivery)=={'name','row_count','status'})
        _require(file_delivery['status'] in ('delivered','unknown'))
        _require(type(file_delivery['row_count']) is int and file_delivery['row_count']>0)
        _require(isinstance(file_delivery['name'],str) and bool(re.fullmatch(r'[A-Za-z0-9_-]+\.csv',file_delivery['name'])))
    if detail_document_url is not None:
        _require(isinstance(detail_document_url,str) and bool(detail_document_url))
        parsed = urlsplit(detail_document_url)
        _require(not parsed.query and not parsed.fragment)
    effective_result = export if view=='export' and export is not None else result
    conclusion = _conclusion(effective_result,_cover(effective_result,pack if view!='export' else None))
    output = _semantic_rows(view,result,pack,export,detail_document_url)
    artifact = export if export is not None else (result if view=='export' else None)
    _redact(output, pack, artifact)
    table = bool(pack and any(item['locator'] and item['locator']['kind']=='table_cell' for item in pack['items']))
    large = len(output)>30 or (pack is not None and len(pack['items'])>30) or table
    payload = _payload(conclusion,view,output,detail_document_url) if not large else None
    if payload is not None:
        validated = validate_result(payload)
        try:
            # Use the existing renderer to detect the real component budget.
            card = render_result(validated)
            large = card_metrics(card)['components']>200
        except CardLimitExceeded:
            large = True
        # With a document the renderer silently reduces an over-budget view.
        if detail_document_url and not large:
            try:
                render_result(validate_result(_payload(conclusion,view,output,None)))
            except CardLimitExceeded:
                large = True
    if large:
        output = _summary(view,result,pack,export,detail_document_url,output,file_delivery)
        _redact(output, pack, artifact)
        payload = _payload(conclusion,view,output,detail_document_url)
    if file_delivery is not None:
        delivered=file_delivery['status']=='delivered'
        note='全表已作为文件发送' if delivered else '全表交付状态未知'
        payload['groups'].append(dict(id='evidence-file',title='全表文件',rows=[dict(
            _row(note, '%s；%d 行'%(file_delivery['name'],file_delivery['row_count']),
                 ('info','已发送' if delivered else '未知')),id='evidence-file-note')]))
    validate_result(payload)
    render_result(validate_result(payload))
    return payload


def evidence_table_csv(*, result, pack=None, export=None, view='evidence', detail_document_url=None):
    """Export acquired cells only, using canonical capability/v1 evidence types.

    No blobs are opened. Missing cell contents stay unknown; small tables have
    no file. Mixed/non-table evidence keeps one record per item with locators.
    """
    import csv
    import io
    from adapters.capability_contracts import CapabilityResult, EvidencePack
    result=CapabilityResult.from_dict(result).to_dict()
    pack=EvidencePack.from_dict(pack).to_dict() if pack is not None else None
    export=CapabilityResult.from_dict(export).to_dict() if export is not None else None
    _validate(view,result,pack,export)
    if detail_document_url:return None
    items=pack['items'] if pack else []
    private={item['material_ref']['blob_ref'] for item in items}
    if export and isinstance(export['data'],dict):
        private.update(export['data'].get(key) for key in ('zip','directory'))
    def cell(value):
        text='未知' if value is None else str(value)
        for ref in sorted((v for v in private if isinstance(v,str) and v),key=len,reverse=True):
            text=text.replace(ref,'私有引用已隐藏')
        text=re.sub(r'https?://\S+', '链接已隐藏', text)
        text=re.sub(r'(?:private|blob|signed):\S+', '私有引用已隐藏', text)
        # Excel must treat source text as data, including untrusted formulas.
        return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text
    if items and all(item['locator'] and item['locator']['kind']=='table_cell' for item in items):
        cells={};columns=set()
        for item in items:
            loc=item['locator'];key=(loc['table'],loc['row'],loc['column'])
            _require(key not in cells) # Never silently overwrite conflicting evidence.
            cells[key]=item['excerpt'];columns.add(loc['column'])
        indices=sorted({key[:2] for key in cells});columns=sorted(columns)
        if len(indices)<=30:return None
        header=['表','行']+['列'+str(col) for col in columns]
        records=[[table,row]+[cell(cells.get((table,row,col))) for col in columns] for table,row in indices]
    elif items:
        if len(items)<=30:return None
        header=['证据ID','原文','定位','来源','证据类型','语言','适用范围','发布时间','生效时间','检索时间','取得时间']
        records=[]
        for item in items:
            ref=item['material_ref']['source_ref']
            records.append([cell(value) for value in (item['evidence_id'],item['excerpt'],
                _location(item['locator']),ref.get('source_id') or ref.get('site_ref'),item['evidence_kind'],
                item['language'],item['scope'],item['published_at'],item['effective_at'],
                item['retrieved_at'],item['material_ref']['fetched_at'])])
    else:
        return None # Opaque refs are not acquired table contents.
    stream=io.StringIO(newline='');writer=csv.writer(stream)
    writer.writerow(header);writer.writerows(records)
    content=stream.getvalue().encode('utf-8-sig')
    _require(len(content)<=5*1024*1024)
    return dict(name='evidence-full-table.csv',media_type='text/csv',row_count=len(records),content=content)


def evidence_plain(view, *, result, pack=None, export=None):
    """Small views keep all selected facts; large inputs use the same bounded summary."""
    payload = build_evidence_view(view,result=result,pack=pack,export=export)
    lines = [payload['conclusion']]
    for group in payload['groups']:
        lines.append(group['title'])
        for row in group['rows']:
            lines.append(' · '.join(value for value in (row['title'],row['subtitle'],row['status_text']) if value))
    return '\n'.join(lines)


def _original_url(value):
    from feishu_card_style import validate_url
    if not isinstance(value, str): return None
    try:
        parsed = urlsplit(value)
        from urllib.parse import parse_qsl
        if parsed.fragment: return None
        # Keep ordinary public Moodle IDs; never carry signed/auth query values.
        if any(key not in ('id','course','section','page') or not re.fullmatch(r'[0-9]+',val)
               for key,val in parse_qsl(parsed.query,keep_blank_values=True)):return None
        validate_url(value)
        return value
    except ValueError:
        return None


def resolve_evidence_result(value):
    """Normalize only validated host tool results, using capability/v1 types."""
    from adapters.capability_contracts import CapabilityResult, EvidencePack, EvidenceItem, MaterialRef
    if isinstance(value, (CapabilityResult, EvidencePack)): value = value.to_dict()
    if not isinstance(value, dict): raise ValueError('not_evidence_result')
    if set(value) == _PACK:
        pack = EvidencePack.from_dict(value)
        status = 'ok' if pack.coverage['status'] == 'complete' else 'partial'
        result = CapabilityResult(status, {'coverage':dict(pack.coverage)}, (), (), (), None)
        return dict(result=result.to_dict(), pack=pack.to_dict())
    if value.get('protocol_version') == 'moodle-gateway/v1':
        from adapters.moodle_gateway import contract
        gateway = contract.validate_result(value)
        result = contract.to_capability_result(gateway)
        def original(ref):
            material=contract.to_material_ref(ref).to_dict()
            if _original_url(ref.get('url')):material['source_ref']['url']=ref['url']
            return MaterialRef.from_dict(material)
        items = tuple(EvidenceItem('moodle-'+str(i), original(ref),
            ref['locators'][0] if ref['locators'] else None, None, ref['kind'],
            None, None, None, None, None, ()) for i,ref in enumerate(gateway['evidence']))
        data = gateway['data'] if isinstance(gateway['data'],dict) else {}
        bundle = data.get('bundle', data)
        coverage = bundle.get('coverage', {})
        declared = coverage.get('complete_within_scope')
        # Lack of a gap is not positive proof of completeness.
        state = 'partial' if gateway['coverage_gaps'] else ('complete' if declared is True else 'unknown')
        pack = EvidencePack(gateway['request_id'], items, (), tuple(gateway['coverage_gaps']),
            {'status':state,'scope':coverage.get('scope') or '未知'}, bundle.get('as_of'))
        return dict(result=result.to_dict(), pack=pack.to_dict())
    result = CapabilityResult.from_dict(value)
    data = result.to_dict()['data']
    if isinstance(data,dict) and data.get('protocol_version') == 'moodle-gateway/v1':
        resolved = resolve_evidence_result(data)
        resolved['result'] = result.to_dict()
        return resolved
    pack = data.get('evidence_pack') if isinstance(data,dict) else None
    if pack is None and isinstance(data,dict) and set(data) == _PACK: pack = data
    resolved = dict(result=result.to_dict())
    if pack is not None: resolved['pack'] = EvidencePack.from_dict(pack).to_dict()
    else:
        items=[]
        candidates=list(result.to_dict()['evidence_refs'])
        if isinstance(data,dict) and isinstance(data.get('items'),list):candidates+=data['items']
        seen=set()
        for ref in candidates:
            if not isinstance(ref,dict):continue
            try:
                item=EvidenceItem.from_dict(ref)
                if item.evidence_id not in seen:items.append(item);seen.add(item.evidence_id)
            except ValueError:continue # opaque refs need the host resolver; never infer contents
        if items:
            coverage=data.get('coverage',{'status':'unknown','scope':'未知'}) if isinstance(data,dict) else {'status':'unknown','scope':'未知'}
            resolved['pack']=EvidencePack('tool-result',tuple(items),(),(),coverage,None).to_dict()
    return resolved
