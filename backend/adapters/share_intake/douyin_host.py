"""Host-private native Douyin wire capture, asset candidates and offline content."""
from datetime import timedelta
from html import escape
import hashlib,json,os,stat,re
from urllib.parse import urlsplit
from pathlib import PurePosixPath
from adapters.link_intake.contracts import Candidate,LinkResolution,safe_url
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import fingerprint,FetchError
from adapters.link_intake.douyin_backend import DouyinBackend,source_url,inspect_page,confirm_public_detail
from adapters.link_intake.providers.douyin import _DECODER
from adapters.link_intake.xhs_backend import probe_image
from adapters.link_intake.wechat_content import validate_asset_paths
from .content_export import ContentProvider


def _url(node):
    rows=node.get('url_list') if isinstance(node,dict) else None
    if not isinstance(rows,list):return None
    for value in rows:
        try:
            p=safe_url(value,ephemeral=True)
            if p.scheme=='https' and p.port in (None,443):return value
        except (ValueError,TypeError):pass
    return None

def parse_original(raw,source_id):
    if raw.removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'{'):detail=confirm_public_detail(_DECODER.decode(raw.decode('utf-8-sig')),source_id)
    else:
        detail=inspect_page(raw,source_id).detail
        if detail is None:raise ValueError('douyin_source_detail_missing')
    assets=[];issues=[]
    images=detail.get('images')
    if isinstance(images,list) and images:
        for index,image in enumerate(images,1):
            url=_url(image);aid=f'image-{index:03d}'
            assets.append(dict(asset_id=aid,candidate_id=aid,position=index,kind='image',role='content',url=url,
                mime={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'}.get(PurePosixPath(urlsplit(url).path).suffix.lower() if url else '')))
        kind='normal'
    else:
        video=detail.get('video') or {};url=_url(video.get('play_addr')) or _url(video.get('download_addr'))
        assets.append(dict(asset_id='video-original',candidate_id='video-original',position=1,kind='video',role='content',url=url,mime='video/mp4'))
        kind='video'
    music=detail.get('music','unknown')
    if isinstance(music,dict):
        url=_url(music.get('play_url'))
        assets.append(dict(asset_id='music-original',candidate_id='music-original',position=1,kind='audio',role='content',url=url,mime='audio/mpeg'))
    elif music is not None:issues.append('source_music_unknown')
    desc=detail.get('desc');known=type(desc) is str
    author=(detail.get('author') or {}).get('nickname') if isinstance(detail.get('author'),dict) else None
    if type(author) is not str:author=None
    return dict(source='douyin',source_id=source_id,title='Douyin '+source_id,author=author,published_at=None,
        note_type=kind,description=desc if known else '',caption_known=known,assets=assets,
        media_schema_issues=issues,source_snapshot_sha256=hashlib.sha256(raw).hexdigest())

def to_markdown(parsed):
    caption=re.sub(r'([\\`*_{}\[\]()#+.!>|-])',r'\\\1',escape(parsed['description']))
    return '# '+parsed['title']+'\n\n'+caption+'\n\n'+''.join(
        '['+a['kind']+' '+str(a['position'])+']('+a['asset_id']+')\n\n' for a in parsed['assets'])

def original_completeness(raw,source_id):
    p=parse_original(raw,source_id);issues=list(p['media_schema_issues'])
    if p['assets']:issues.append('media_adoption_pending')
    if any(not a['url'] for a in p['assets']):issues.append('media_source_unavailable')
    if not p['caption_known']:issues.append('source_caption_unknown')
    return dict(requested_scope='single_public_douyin_snapshot',required=['text','media'],
        text=dict(status='complete' if p['caption_known'] else 'unknown',expected=1 if p['description'] else 0 if p['caption_known'] else None,
            observed=1 if p['description'] else 0 if p['caption_known'] else None),
        media=dict(status='partial',expected=None if p['media_schema_issues'] else len(p['assets']),observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),
        source_snapshot_sha256=p['source_snapshot_sha256'],missing_reasons=issues)

def render_offline(parsed,asset_paths):
    validate_asset_paths(asset_paths);items=[];missing=[]
    for a in parsed['assets']:
        path=asset_paths.get(a['asset_id'])
        if path is None:missing.append(a['asset_id']);items.append('<p>[missing '+escape(a['asset_id'])+']</p>');continue
        if a['kind']=='image':items.append('<img src="'+escape(path,quote=True)+'" alt="">')
        else:
            tag='audio' if a['kind']=='audio' else 'video';items.append('<'+tag+' controls src="'+escape(path,quote=True)+'"></'+tag+'>')
    return dict(html='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src \'self\'; media-src \'self\'; base-uri \'none\'; form-action \'none\'"></head><body><h1>'+escape(parsed['title'])+'</h1><pre>'+escape(parsed['description'])+'</pre>'+''.join(items)+'</body></html>',missing_asset_ids=missing)

class NativeDouyinProvider(ContentProvider):
    def __init__(self,fetcher,locators,*,backend_factory=DouyinBackend,**tools):
        super().__init__(self,fetcher,**tools);self.locators=locators;self.backend_factory=backend_factory
        self.record=None;self.resolution=None;self.phases=[]
    def can_handle(self,url):return source_url(url) is not None
    def _read(self,stage):
        self.fetcher.verify(stage);rootfd=self.fetcher._root_fd();fd=None
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=rootfd);before=os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or fingerprint(before)!=stage.fingerprint:raise FetchError('staged_file_changed')
            chunks=[];total=0
            while True:
                self.fetcher._check_deadline();part=os.read(fd,min(65536,2*1024*1024-total+1))
                if not part:break
                chunks.append(part);total+=len(part)
                if total>2*1024*1024:raise FetchError('size_limit')
            raw=b''.join(chunks)
            if hashlib.sha256(raw).hexdigest()!=stage.sha256 or fingerprint(os.fstat(fd))!=stage.fingerprint:raise FetchError('staged_file_changed')
            self.fetcher.verify(stage);return raw
        finally:
            if fd is not None:os.close(fd)
            os.close(rootfd)
    def resolve(self,url,host_ctx):
        backend=self.backend_factory(self.fetcher,retain_capture=True)
        try:
            record=backend.resolve(url);stage=record.capture
            if stage is None:raise ValueError('native_capture_required')
            parsed=parse_original(self._read(stage),record.source_id)
            now=self.fetcher.clock();expires=(now+timedelta(minutes=30)).isoformat()
            mime='application/json' if record.source_stage=='detail' else 'text/html'
            original=Candidate('original_page','web',mime,'douyin-'+record.source_id+'-source.'+('json' if mime=='application/json' else 'html'),
                self.locators.issue(stage.effective_url,expires),expires)
            candidates=[original];remaining=100*1024*1024-stage.bytes
            for asset in parsed['assets'][:63]:
                if not asset['url']:continue
                guessed=asset['mime'];probe=None
                if guessed is None:
                    if len(candidates)>32 or remaining<=0:continue
                    try:guessed,reader,probe=probe_image(self.fetcher,asset['url'],expires,max_bytes=remaining)
                    except (ValueError,FetchError):continue
                    remaining-=probe.bytes
                try:
                    c=Candidate(asset['candidate_id'],asset['kind'],guessed,'douyin-'+asset['asset_id']+'.'+guessed.split('/')[1],self.locators.issue(asset['url'],expires),expires)
                    if probe is not None:self.fetcher.bind_capture(c,asset['url'],probe);probe=None
                    candidates.append(c)
                finally:
                    if probe is not None:reader.discard(probe)
            resolution=LinkResolution('douyin',record.source_id,record.canonical_url,'web',parsed['title'],parsed['author'],None,'public',now.isoformat(),expires,tuple(candidates))
            resolution.validate();self.fetcher.bind_capture(original,stage.effective_url,stage);backend.transfer_capture(stage)
            self.record=record;self.resolution=resolution;return resolution
        except FetchError:raise
        except ValueError as exc:
            reason=exc.args[0] if exc.args and exc.args[0] in ('guest_context_missing','request_deadline','challenge_required') else 'native_resolution_unavailable'
            self.phases.append(dict(backend='douyin',phase='resolve',status='unavailable',reason=reason))
            raise ProviderResolutionError('unavailable') from None
        finally:
            self.phases[:0]=[{k:p[k] for k in ('backend','phase','status','reason') if k in p} for p in backend.phases]
            backend.cancel_captures()
    def describe_candidates(self,resolution):
        return {c.candidate_id:dict(asset_id=c.candidate_id,role='evidence' if c.candidate_id=='original_page' else 'content',priority=100) for c in resolution.candidates}
    def original_expectations(self,resolution,candidate):
        if resolution!=self.resolution or candidate not in resolution.candidates:raise ValueError('native_candidate_binding_invalid')
        return None
    def validate_original(self,resolution,candidate,stage):
        if resolution!=self.resolution or candidate not in resolution.candidates:raise ValueError('native_candidate_binding_invalid')
        if candidate.candidate_id!='original_page':return super().validate_original(resolution,candidate,stage)
        if stage!=self.record.capture:raise ValueError('native_snapshot_binding_invalid')
        parse_original(self._read(stage),resolution.source_id)
        return None
    def describe_original(self,resolution,candidate,stage):
        if candidate.candidate_id!='original_page':return None
        self.validate_original(resolution,candidate,stage)
        return original_completeness(self._read(stage),resolution.source_id)
