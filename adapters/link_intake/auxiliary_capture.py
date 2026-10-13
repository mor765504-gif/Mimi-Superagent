"""Worker-private native subtitle capture before normalized metadata cleanup."""
import hashlib,json
from pathlib import Path
from datetime import timedelta
from .contracts import Candidate
from .youtube_auxiliary import describe as youtube_plan,validate_subtitle
from .bilibili_auxiliary import describe as bilibili_plan,parse_subtitle_catalog

def capture_auxiliary(info,url,source,policy,task,*,catalogs=()):
    if source not in ('youtube','bilibili'):return None,[]
    state='available' if any(isinstance(info.get(k),dict) and info[k] for k in ('subtitles','automatic_captions')) else None
    describe=youtube_plan if source=='youtube' else bilibili_plan
    plan=describe(info,url,subtitle_query_status=state)
    artifacts=[]
    if source=='bilibili':
        scope=plan['scope'];selected=None
        for entry in catalogs:
            if entry['cid']==scope.get('cid') and entry['bvid']==scope.get('bvid'):selected=entry;break
        if selected is not None:
            subtitle_plan=parse_subtitle_catalog(json.loads(selected['raw']),bvid=selected['bvid'],cid=selected['cid'])
            plan.update({k:subtitle_plan[k] for k in ('subtitles','expected_subtitles','subtitle_query_status','missing_reasons')})
            raw=selected['raw'];name='subtitle-catalog.json';(task/name).write_bytes(raw)
            artifacts.append(dict(axis='evidence',role='original',kind='text',mime='application/json',filename=name,
                bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),decode_status='ok',content_kind='subtitle_catalog'))
    for spec in plan['subtitles']:
        policy._check_deadline();expiry=(policy.clock()+timedelta(minutes=30)).isoformat()
        candidate=Candidate(spec['asset_id'],'text',spec['mime'],spec['asset_id']+'.json','locator:subtitle-worker',expiry)
        stage=None
        try:
            stage=policy.fetch(candidate,spec['locator']);policy.verify(stage)
            raw=(policy.root/stage.name).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=stage.sha256:raise ValueError('staged_file_changed')
            cues=validate_subtitle(raw,source)
            if cues['status']!='ok':plan['missing_reasons']+=cues['missing_reasons']
            name=spec['asset_id']+'.json';(task/name).write_bytes(raw)
            artifacts.append(dict(axis='text',role='original',kind='text',mime='application/json',filename=name,
                bytes=len(raw),sha256=stage.sha256,decode_status='ok',content_kind='native_subtitle',
                language=spec['language'],origin=spec['origin'],source=source,source_id=spec['source_id'],cue_count=cues['cue_count']))
        except (ValueError,OSError):plan['missing_reasons'].append('subtitle_original_unavailable')
        finally:
            if stage is not None:policy.discard(stage)
    # Returned plan stays private; locators are not copied to public manifests.
    plan['missing_reasons']=list(dict.fromkeys(plan['missing_reasons']))
    return plan,artifacts
