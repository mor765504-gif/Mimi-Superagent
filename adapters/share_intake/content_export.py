"""Invocation-private content validation and offline bundle assembly."""
import hashlib
import io
import os
import re
import stat
import time
import zipfile
from adapters.link_intake.completeness import MAX_TOTAL_BYTES
from adapters.link_intake.fetch import fingerprint,FetchError
from adapters.link_intake.media_validate import validate_media,validate_source_dimensions
from .cache import ID_RE

class ContentProvider:
    def __init__(self,provider,fetcher,*,ffmpeg='/usr/bin/ffmpeg',ffprobe='/usr/bin/ffprobe'):
        self.provider,self.fetcher=provider,fetcher
        self.ffmpeg,self.ffprobe=ffmpeg,ffprobe
        self.validated_assets={}
    def can_handle(self,url):return self.provider.can_handle(url)
    def resolve(self,url,host_ctx):return self.provider.resolve(url,host_ctx)
    def describe_candidates(self,resolution):return self.provider.describe_candidates(resolution)
    def describe_original(self,resolution,candidate,stage):return self.provider.describe_original(resolution,candidate,stage)
    def original_expectations(self,resolution,candidate):
        hook=getattr(self.provider,'original_expectations',None)
        return hook(resolution,candidate) if callable(hook) else None
    def validate_original(self,resolution,candidate,stage):
        if candidate.mime in ('text/html','application/json','text/plain'):
            return self.provider.validate_original(resolution,candidate,stage)
        expectations=self.original_expectations(resolution,candidate) or {}
        artifact=validate_media(self.fetcher.root/stage.name,kind=candidate.kind,deadline=self.fetcher.deadline,
            audio_expected=expectations.get('audio_expected'),expected_duration=expectations.get('expected_duration'),
            ffmpeg=self.ffmpeg,ffprobe=self.ffprobe,max_bytes=self.fetcher.max_bytes)
        validate_source_dimensions(artifact,expectations)
        self.fetcher.verify(stage)
        if artifact['mime']!=candidate.mime or artifact['sha256']!=stage.sha256 or artifact['bytes']!=stage.bytes:
            raise FetchError('representation_mismatch')
        self.validated_assets[candidate.candidate_id]=artifact
        return None


def adopted_subtitles(store,file,source,*,deadline=None):
    """Derive only from the pinned exact adopted native JSON original."""
    from adapters.link_intake.youtube_auxiliary import derive_subtitle
    raw=read_adopted_snapshot(store,file,deadline=deadline)
    results=[]
    for output in ('srt','vtt'):
        _deadline(deadline)
        result=derive_subtitle(raw,source,output=output)
        if result['source_sha256']!=file['sha256']:raise ValueError('subtitle_original_binding_invalid')
        if result['text'].strip() and (output!='vtt' or result['text'].strip()!='WEBVTT'):results.append(result)
    return results


def _deadline(deadline):
    if deadline is not None and time.monotonic()>=deadline:raise FetchError('request_deadline')

def read_adopted_snapshot(store,file,*,deadline=None):
    """Open only an issued adopted snapshot under pinned no-follow descriptors."""
    sid=file['snapshot_id'];material=file.get('material_ref')
    if (not ID_RE.fullmatch(sid) or not material or material.get('sha256')!=file['sha256']
            or material.get('kind')!='original'):
        raise ValueError('offline_material_binding_invalid')
    root=store.root
    if root.resolve()!=root or root.is_symlink():raise ValueError('offline_snapshot_root_invalid')
    rfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    dfd=fd=None
    try:
        dfd=os.open(sid,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=rfd)
        fd=os.open('original',os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=dfd)
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size!=file['size_bytes'] or before.st_size>MAX_TOTAL_BYTES:
            raise ValueError('offline_material_size_invalid')
        blocks=[];total=0
        while True:
            _deadline(deadline)
            block=os.read(fd,min(65536,MAX_TOTAL_BYTES-total+1))
            if not block:break
            blocks.append(block);total+=len(block)
            if total>MAX_TOTAL_BYTES:raise ValueError('offline_bundle_size_limit')
        raw=b''.join(blocks)
        if (fingerprint(before)!=fingerprint(os.fstat(fd)) or total!=file['size_bytes']
                or hashlib.sha256(raw).hexdigest()!=file['sha256']):raise ValueError('offline_material_changed')
        return raw
    finally:
        if fd is not None:os.close(fd)
        if dfd is not None:os.close(dfd)
        os.close(rfd)


def assemble_offline(module,parsed,completeness,provider,candidate_files,positions,store,*,article_node=None):
    paths={};resources={};valid=[]
    deadline=provider.fetcher.deadline
    _deadline(deadline)
    for asset in parsed['assets']:
        cid=positions.get(asset['candidate_id'],asset['candidate_id'])
        file=candidate_files.get(cid);artifact=provider.validated_assets.get(cid)
        if not file or not artifact or artifact['sha256']!=file['sha256']:continue
        aid=asset['asset_id']
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',aid):raise ValueError('offline_asset_id_invalid')
        ext={'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif',
             'video/mp4':'mp4','audio/mp4':'m4a','audio/mpeg':'mp3'}.get(file['mime'])
        if ext is None:continue
        name='assets/'+aid+'.'+ext
        resources[name]=read_adopted_snapshot(store,file,deadline=deadline);paths[aid]=name
        if asset['role']=='content':valid.append(asset)
    render_args={'deadline':deadline,'node_binary':article_node} if parsed.get('source')=='x' else {}
    rendered=module.render_offline(parsed,paths,**render_args)
    _deadline(deadline)
    result={k:(dict(v) if isinstance(v,dict) else list(v) if isinstance(v,list) else v)
            for k,v in completeness.items()}
    gaps=list(result['missing_reasons']);gaps=[g for g in gaps if g!='media_adoption_pending']
    acquired_ids={a['asset_id'] for a in valid}
    supplemental=getattr(provider,'supplemented_assets',set())
    if supplemental and supplemental<=acquired_ids:
        gaps=[g for g in gaps if g!='video_backend_required']
        if all(a['url'] and a['mime'] or a['asset_id'] in acquired_ids for a in parsed['assets']):
            gaps=[g for g in gaps if g!='media_source_unresolved']
    if rendered['missing_asset_ids']:gaps+=['offline_asset_missing:'+aid for aid in rendered['missing_asset_ids']]
    observed=len(valid);expected=result['media']['expected']
    source_audio_unknown=any(a['kind']=='video' and provider.validated_assets[positions.get(a['candidate_id'],a['candidate_id'])].get('audio_observed') is not True
        and provider.validated_assets[positions.get(a['candidate_id'],a['candidate_id'])].get('audio_expected') is not False for a in valid)
    if source_audio_unknown:gaps.append('source_audio_unknown')
    if 'media' in result['required']:
        unresolved=[g for g in gaps if g!='media_adoption_pending' and not g.startswith(('body_','comment','article_body','quote_body','long_text_','source_text_'))]
        result['media']=dict(status='unknown' if expected is None or source_audio_unknown else
            'complete' if observed==expected and not unresolved else 'partial',expected=expected,observed=observed)
    result['missing_reasons']=list(dict.fromkeys(gaps))
    result['offline_resource_count']=len(resources)
    html=rendered['html'].encode();buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('index.html',html)
        for name,raw in resources.items():
            _deadline(deadline)
            if buffer.tell()+len(raw)>MAX_TOTAL_BYTES:raise ValueError('offline_bundle_size_limit')
            archive.writestr(name,raw)
            _deadline(deadline)
    bundle=buffer.getvalue()
    if len(bundle)>MAX_TOTAL_BYTES:raise ValueError('offline_bundle_size_limit')
    return html,bundle,result
