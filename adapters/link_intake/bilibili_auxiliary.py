"""Selected-P auxiliary plan and actual native subtitle-catalog parser.

Uses established BiliBiliIE/raw web fields. Pinned yt-dlp's inline SRT is a
conversion, never an original JSON locator. This module has no network/client.
"""
import re
from .youtube_auxiliary import _subtitle_plan,selected_audio
from .contracts import safe_url

_BVID=re.compile(r'BV[A-Za-z0-9]{10}')

def describe(info,requested_url,*,subtitle_query_status=None,max_languages=16):
    from .providers.bilibili import _input
    if not isinstance(info,dict):raise ValueError('bilibili_info_invalid')
    _,requested,part,_=_input(requested_url)
    raw_id=info.get('id')
    match=re.fullmatch(r'(BV[A-Za-z0-9]{10})(?:_p([1-9][0-9]{0,3}))?',raw_id or '')
    if match is None:raise ValueError('source_id_unknown')
    bvid=match[1]
    if requested and requested.startswith('BV') and bvid!=requested:raise ValueError('source_id_mismatch')
    if match[2] and int(match[2])!=part:raise ValueError('selected_part_mismatch')
    if info.get('_type','video')!='video' or info.get('entries') is not None:raise ValueError('playlist_not_allowed')
    if info.get('extractor_key') not in (None,'BiliBili'):raise ValueError('extractor_not_allowed')
    cid=info.get('cid');cid=cid if type(cid) is int and cid>0 else None
    count=info.get('part_count')
    if type(count) is not int or count<1:
        count=len(info['pages']) if isinstance(info.get('pages'),list) and info['pages'] else None
    if count is not None and part>count:raise ValueError('selected_part_mismatch')
    verified=match[2] is not None
    pages=info.get('pages')
    if isinstance(pages,list) and pages:
        if all(isinstance(row,dict) and 'page' in row for row in pages):
            matches=[row for row in pages if type(row['page']) is int and row['page']==part]
            if len(matches)!=1:raise ValueError('selected_part_mismatch')
            page=matches[0]
        elif all(isinstance(row,dict) and 'page' not in row for row in pages):
            if part>len(pages):raise ValueError('selected_part_mismatch')
            page=pages[part-1]
        else:page={}
        page_cid=page.get('cid')
        if type(page_cid) is int and page_cid>0:
            if cid is not None and cid!=page_cid:raise ValueError('selected_part_cid_mismatch')
            cid=page_cid;verified=True
    if not verified:cid=None
    plan=_subtitle_plan(info,source='bilibili',source_id=raw_id,duration=info.get('duration'),
        subtitle_query_status=subtitle_query_status,max_languages=max_languages)
    plan.update(schema='link12-auxiliary-private-v1',source='bilibili',source_id=raw_id,
        scope=dict(bvid=bvid,cid=cid,selected_part=part if verified else None,part_count=count,expand_playlist=False),
        requested_part=part,
        selected_audio=selected_audio(info))
    if not verified:plan['missing_reasons'].append('selected_part_unconfirmed')
    return plan

def parse_subtitle_catalog(payload,*,bvid,cid,max_languages=16):
    """Called only with the host's successful, same-selected-P API response.

    Normalizes source protocol-relative URLs to HTTPS; no CDN suffix rewriting.
    Does not infer no subtitles from a failed/missing/login-required response.
    """
    if type(bvid) is not str or _BVID.fullmatch(bvid) is None or type(cid) is not int or cid<=0:
        raise ValueError('bilibili_identity_invalid')
    data=payload.get('data') if isinstance(payload,dict) and type(payload.get('code')) is int and payload['code']==0 else None
    if not isinstance(data,dict):
        return _subtitle_plan({},source='bilibili',source_id=bvid,subtitle_query_status='unavailable')
    if 'cid' in data and (type(data['cid']) is not int or data['cid']!=cid):raise ValueError('subtitle_cid_mismatch')
    if 'need_login_subtitle' in data and type(data['need_login_subtitle']) is not bool:
        return _subtitle_plan({},source='bilibili',source_id=bvid,subtitle_query_status='unknown')
    if data.get('need_login_subtitle') is True:
        return _subtitle_plan({},source='bilibili',source_id=bvid,subtitle_query_status='login_required')
    catalog=data.get('subtitle');rows=catalog.get('subtitles') if isinstance(catalog,dict) else None
    if not isinstance(rows,list):
        return _subtitle_plan({},source='bilibili',source_id=bvid,subtitle_query_status='unknown')
    info={'subtitles':{},'automatic_captions':{}}
    for row in rows:
        if not isinstance(row,dict):continue
        raw=row.get('subtitle_url')
        if type(raw) is str and raw.startswith('//'):raw='https:'+raw
        language=row.get('lan')
        # Native language codes must be scalar strings before dictionary use.
        # A malformed catalog is unresolved text, never an empty closed catalog.
        if type(language) is not str:raise ValueError('subtitle_catalog_invalid')
        # ai_type is native catalog evidence; absent is not silently inferred.
        ai=row.get('ai_type');origin=('platform_auto' if ai>0 else 'native') if type(ai) is int and ai>=0 else None
        if origin=='platform_auto' and type(language) is str and language.startswith('ai-'):language=language[3:]
        field='automatic_captions' if origin=='platform_auto' else 'subtitles'
        info[field].setdefault(language,[]).append(dict(ext='json',url=raw,_origin=origin))
    result=_subtitle_plan(info,source='bilibili',source_id=bvid,
        subtitle_query_status='absent' if not rows else 'available',max_languages=max_languages)
    result['scope']=dict(bvid=bvid,cid=cid)
    if rows and len(result['subtitles'])==0 and result['expected_subtitles'] is None:
        result['missing_reasons'].append('subtitle_catalog_invalid')
    return result
