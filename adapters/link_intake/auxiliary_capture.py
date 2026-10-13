"""Worker-private native subtitle capture before normalized metadata cleanup."""
import hashlib,json,os
from datetime import timedelta
from .contracts import Candidate
from .youtube_auxiliary import describe as youtube_plan,validate_subtitle
from .bilibili_auxiliary import describe as bilibili_plan,parse_subtitle_catalog

def record_bilibili_selection(policy,bvid,cid):
    """Keep the maintained extractor's selected call; defer HTTP until media survives."""
    if type(bvid) is str and type(cid) is int and cid>0:
        rows=getattr(policy,'aux_selected_calls',[])
        entry=dict(bvid=bvid,cid=cid)
        if entry not in rows:rows.append(entry)
        policy.aux_selected_calls=rows
    return {}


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
        for entry in catalogs:
            if entry['cid']==scope.get('cid') and entry['bvid']==scope.get('bvid'):selected=entry;break
        if selected is None and scope['selected_part'] is not None:
            calls=getattr(policy,'aux_selected_calls',[])
            matching=[entry for entry in calls if entry['bvid']==scope['bvid']
                and (scope['cid'] is None or entry['cid']==scope['cid'])]
            if len(calls)==1 and len(matching)==1 and remaining_bytes>0:
                entry=matching[0];scope['cid']=entry['cid']
                # This finite scope is justified by the extractor's selected P id
                # and its exact selected-call CID, never by requested P alone.
                candidate=Candidate('subtitle-catalog','text','application/json','subtitle-catalog.json',
                    'locator:catalog-worker',(policy.clock()+timedelta(minutes=30)).isoformat())
                locator='https://api.bilibili.com/x/player/wbi/v2?bvid='+scope['bvid']+'&cid='+str(scope['cid'])
                try:
                    raw=_read_original(policy,candidate,locator,remaining_bytes)
                    selected=dict(entry,raw=raw)
                except (ValueError,OSError):plan['missing_reasons'].append('subtitle_catalog_unavailable')
            elif calls:plan['missing_reasons'].append('selected_part_cid_unconfirmed')
        if selected is not None:
            from .bilibili_opus import _DECODER
            subtitle_plan=parse_subtitle_catalog(_DECODER.decode(selected['raw'].decode('utf-8-sig')),bvid=selected['bvid'],cid=selected['cid'])
            plan.update({k:subtitle_plan[k] for k in ('subtitles','expected_subtitles','subtitle_query_status','missing_reasons')})
            raw=selected['raw'];name='subtitle-catalog.json'
            if len(raw)>remaining_bytes or len(raw)>2*1024*1024:plan['missing_reasons'].append('auxiliary_bytes_limit')
            else:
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
        except (ValueError,OSError) as exc:
            plan['missing_reasons'].append('auxiliary_bytes_limit' if str(exc)=='size_limit' else
                'request_deadline' if str(exc)=='request_deadline' else 'subtitle_original_unavailable')
    # Returned plan stays private; locators are not copied to public manifests.
    plan['missing_reasons']=list(dict.fromkeys(plan['missing_reasons']))
    return plan,artifacts
