"""Worker-private native subtitle capture before normalized metadata cleanup."""
import hashlib,json,os,re
from datetime import timedelta
from .contracts import Candidate
from .youtube_auxiliary import describe as youtube_plan,validate_subtitle
from .bilibili_auxiliary import describe as bilibili_plan,parse_subtitle_catalog

def record_bilibili_selection(policy,bvid,cid,*,selected_part=None,selected_part_conflict=False):
    """Keep the maintained extractor's selected call; defer HTTP until media survives."""
    if type(bvid) is str and re.fullmatch(r'BV[A-Za-z0-9]{10}',bvid) and type(cid) is int and cid>0:
        rows=getattr(policy,'aux_selected_calls',[])
        entry=dict(bvid=bvid,cid=cid)
        if type(selected_part) is int and selected_part>0:entry['selected_part']=selected_part
        if selected_part_conflict:entry['selected_part_conflict']=True
        if entry not in rows:rows.append(entry)
        policy.aux_selected_calls=rows
    return {}


def auxiliary_error_is_recoverable(exc):
    # Only content/availability failures belong to the optional text axis.
    # Authority, stage integrity and the shared deadline must still fail closed.
    return isinstance(exc,ValueError) and str(exc) in {
        'size_limit','download_failed','http_failed','length_mismatch',
        'encoding_unsupported','response_media_type_invalid',
        'subtitle_json_invalid','subtitle_schema_unknown','subtitle_timing_invalid',
        'subtitle_catalog_invalid','subtitle_catalog_limit',
    }


def _catalog_payload(raw,policy):
    from .bilibili_opus import _DECODER
    if type(raw) is not bytes or not 0<len(raw)<=2*1024*1024:raise ValueError('subtitle_catalog_limit')
    # Iterative lexical depth bound before entering the recursive JSON decoder.
    depth=0;quoted=False;escaped=False
    for index,char in enumerate(raw):
        if index%65536==0:policy._check_deadline()
        if quoted:
            if escaped:escaped=False
            elif char==92:escaped=True
            elif char==34:quoted=False
        elif char==34:quoted=True
        elif char in (91,123):
            depth+=1
            if depth>64:raise ValueError('subtitle_catalog_limit')
        elif char in (93,125):depth-=1
    try:payload=_DECODER.decode(raw.decode('utf-8-sig'))
    except (ValueError,UnicodeError,RecursionError):raise ValueError('subtitle_catalog_invalid') from None
    stack=[payload];count=0
    while stack:
        node=stack.pop();count+=1
        if count>20000:raise ValueError('subtitle_catalog_limit')
        if isinstance(node,dict):stack.extend(node.values())
        elif isinstance(node,list):stack.extend(node)
    policy._check_deadline()
    return payload


def _read_original(policy,candidate,url,limit):
    previous=policy.max_bytes;stage=None
    try:
        policy.max_bytes=min(previous,limit,2*1024*1024)
        stage=policy.fetch(candidate,url);policy.verify(stage)
        fd=os.open(policy.root/stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as stream:raw=stream.read(policy.max_bytes+1)
        policy.verify(stage)
        if len(raw)!=stage.bytes or hashlib.sha256(raw).hexdigest()!=stage.sha256:raise ValueError('staged_file_changed')
        return raw
    finally:
        policy.max_bytes=previous
        if stage is not None:policy.discard(stage)

def capture_auxiliary(info,url,source,policy,task,*,catalogs=(),remaining_bytes=None):
    if source not in ('youtube','bilibili'):return None,[]
    remaining_bytes=policy.max_bytes if remaining_bytes is None else remaining_bytes
    if type(remaining_bytes) is not int or remaining_bytes<0:raise ValueError('auxiliary_budget_invalid')
    describe=youtube_plan if source=='youtube' else bilibili_plan
    # Extractor dictionaries establish discovered tracks, not catalog closure.
    plan=describe(info,url)
    artifacts=[]
    if source=='bilibili':
        scope=plan['scope'];selected=None
        calls=getattr(policy,'aux_selected_calls',[])
        matching=[entry for entry in calls if entry['bvid']==scope['bvid']
            and not entry.get('selected_part_conflict',False)
            and (scope['cid'] is None or entry['cid']==scope['cid'])
            and (info.get('cid') is None or info['cid']==entry['cid'])
            and (entry.get('selected_part') is None or entry['selected_part']==plan['requested_part'])]
        if len(calls)==1 and len(matching)==1:
            entry=matching[0]
            if scope['selected_part'] is not None or entry.get('selected_part') is not None:
                scope['cid']=entry['cid']
                if scope['selected_part'] is None:scope['selected_part']=entry['selected_part']
                plan['missing_reasons']=[g for g in plan['missing_reasons'] if g!='selected_part_unconfirmed']
        elif calls:
            # Explicit native conflicts invalidate even an extractor _pN suffix.
            scope['cid']=None;scope['selected_part']=None
            plan.update(subtitles=[],expected_subtitles=None,subtitle_query_status='unknown')
            plan['missing_reasons'].append('selected_part_cid_unconfirmed')
        # Never associate an aid-only response by CID alone. The guarded handler
        # supplies bvid only under a same-extractor native aid/bvid/cid binding.
        selection_bound=not calls or len(calls)==1 and len(matching)==1
        for entry in catalogs:
            if (selection_bound and scope['cid'] is not None
                    and entry['cid']==scope['cid'] and entry['bvid']==scope['bvid']):
                selected=entry;break
        if selected is None and scope['cid'] is not None and len(calls)==1 and len(matching)==1 and remaining_bytes>0:
            candidate=Candidate('subtitle-catalog','text','application/json','subtitle-catalog.json',
                'locator:catalog-worker',(policy.clock()+timedelta(minutes=30)).isoformat())
            locator='https://api.bilibili.com/x/player/wbi/v2?bvid='+scope['bvid']+'&cid='+str(scope['cid'])
            try:
                raw=_read_original(policy,candidate,locator,remaining_bytes)
                selected=dict(bvid=scope['bvid'],cid=scope['cid'],raw=raw)
            except ValueError as exc:
                if not auxiliary_error_is_recoverable(exc):raise
                plan['missing_reasons'].append('subtitle_catalog_unavailable')
        if selected is not None:
            raw=selected['raw'];name='subtitle-catalog.json'
            if len(raw)>remaining_bytes:plan['missing_reasons'].append('auxiliary_bytes_limit')
            else:
                try:
                    payload=_catalog_payload(raw,policy)
                    subtitle_plan=parse_subtitle_catalog(payload,bvid=selected['bvid'],cid=selected['cid'])
                except ValueError as exc:
                    if not auxiliary_error_is_recoverable(exc):raise
                    plan['missing_reasons'].append(str(exc))
                else:
                    plan.update({k:subtitle_plan[k] for k in ('subtitles','expected_subtitles','subtitle_query_status','missing_reasons')})
                    policy._check_deadline();(task/name).write_bytes(raw);remaining_bytes-=len(raw)
                    artifacts.append(dict(axis='evidence',role='original',kind='text',mime='application/json',filename=name,
                        bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),decode_status='ok',content_kind='subtitle_catalog'))
    for spec in plan['subtitles']:
        if remaining_bytes<=0:plan['missing_reasons'].append('auxiliary_bytes_limit');break
        expiry=(policy.clock()+timedelta(minutes=30)).isoformat()
        candidate=Candidate(spec['asset_id'],'text',spec['mime'],spec['asset_id']+'.json','locator:subtitle-worker',expiry)
        try:
            policy._check_deadline();raw=_read_original(policy,candidate,spec['locator'],remaining_bytes)
            cues=validate_subtitle(raw,source)
            if cues['status']!='ok':plan['missing_reasons']+=cues['missing_reasons']
            policy._check_deadline();name=spec['asset_id']+'.json';(task/name).write_bytes(raw);remaining_bytes-=len(raw)
            artifacts.append(dict(axis='text',role='original',kind='text',mime='application/json',filename=name,
                bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),decode_status='ok',content_kind='native_subtitle',
                language=spec['language'],origin=spec['origin'],source=source,source_id=plan['source_id'],cue_count=cues['cue_count']))
        except ValueError as exc:
            if not auxiliary_error_is_recoverable(exc):raise
            plan['missing_reasons'].append('auxiliary_bytes_limit' if str(exc)=='size_limit' else
                'subtitle_original_unavailable')
    # Returned plan stays private; locators are not copied to public manifests.
    plan['missing_reasons']=list(dict.fromkeys(plan['missing_reasons']))
    return plan,artifacts
