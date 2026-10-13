"""Single-public-post yt-dlp video + gallery-dl original image/music adapter.

Uses gallery-dl 1.32.16 TiktokPostExtractor.items (GPL-2.0-only) directly; no
extractor copied. Never initializes gallery-dl config, sessions or downloader.
https://github.com/mikf/gallery-dl/blob/v1.32.16/gallery_dl/extractor/tiktok.py
"""
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from .contracts import safe_url
from .media_backend import MediaError, clean_metadata, failure_reason, secure_ydl_class, ydl_options
from .media_validate import validate_media, remaining, completeness

_POST = re.compile(r'/@([A-Za-z0-9_.-]{1,64})/(video|photo)/([0-9]{1,32})/?\Z')
_SHORT = re.compile(r'/[A-Za-z0-9_-]{1,128}/?\Z')
_T = re.compile(r'/t/[A-Za-z0-9_-]{1,128}/?\Z')


def can_handle(url):
    try:
        p=safe_url(url)
        return p.scheme=='https' and ((p.hostname in ('www.tiktok.com','tiktok.com')
                   and bool(_POST.fullmatch(p.path) or _T.fullmatch(p.path)))
                   or (p.hostname in ('vm.tiktok.com','vt.tiktok.com') and bool(_SHORT.fullmatch(p.path))))
    except (ValueError,TypeError):return False


def acquire(url, task, policy, *, ffmpeg, ffprobe):
    """Host-private result; metadata/manifest never expose signed CDN URLs."""
    if not can_handle(url):raise MediaError('unsupported_platform')
    from gallery_dl.extractor.tiktok import TiktokPostExtractor
    from gallery_dl.extractor.message import Message
    from yt_dlp.networking.common import Request
    from yt_dlp.networking.impersonate import ImpersonateTarget
    task=Path(task);phases=[];snapshots=[];last_error=[]
    YDL=secure_ydl_class(policy)
    opts=ydl_options(task,'tiktok',policy.max_bytes,ffmpeg)
    opts['impersonate']=ImpersonateTarget(client='chrome')

    class Logger:
        def debug(self,*args):pass
        def info(self,*args):pass
        def warning(self,*args):pass
        def error(self,*args):pass
        def traceback(self,*args):
            error=sys.exc_info()[1]
            if error is not None:last_error.append(error)

    with YDL(opts) as ydl:
        def request(url,method='GET',**kwargs):
            if method!='GET':raise MediaError('method_not_allowed')
            remaining(policy.deadline)
            with ydl.urlopen(Request(url,headers=kwargs.get('headers',{}))) as response:
                body=response.read(2*1024*1024+1)
                if len(body)>2*1024*1024:raise MediaError('page_too_large')
                final=response.url
            parsed=safe_url(final,ephemeral=True)
            if parsed.hostname not in ('tiktok.com','www.tiktok.com','vm.tiktok.com','vt.tiktok.com'):
                raise MediaError('source_identity_mismatch')
            if parsed.path=='/login':raise MediaError('login_required')
            snapshots.append(hashlib.sha256(body).hexdigest())
            return SimpleNamespace(text=body.decode('utf-8'),url=final,history=())

        parsed=urlsplit(url)
        if not _POST.fullmatch(parsed.path):
            url=request(url).url.partition('?')[0]
            if not can_handle(url) or not _POST.fullmatch(urlsplit(url).path):
                raise MediaError('unavailable')

        class GuardedPost(TiktokPostExtractor):
            def config(self,key,default=None):
                return {'photos':True,'audio':True,'videos':False,'covers':False,
                        'subtitles':False,'tiktok-range':''}.get(key,default)
            def request(self,url,method='GET',**kwargs):return request(url,method,**kwargs)
            def _extract_audio(self,post):
                # Explicit null declares no music. Other malformed fields still
                # reach the upstream extractor and retain its partial error.
                if 'music' in post and post['music'] is None:return None
                return super()._extract_audio(post)
            def _solve_challenge(self,html):raise MediaError('challenge_required')
            def sleep(self,*args):raise MediaError('retry_not_allowed')
            def _check_status_code(self,detail,url,type_of_url):
                status=detail.get('statusCode')
                if status!=0:
                    if status in (10216,10222):raise MediaError('login_required')
                    if status==10231:raise MediaError('geo_restricted')
                    raise MediaError('unavailable')
                return True

        match=re.match(TiktokPostExtractor.pattern,url)
        if match is None:raise MediaError('unsupported_platform')
        extractor=GuardedPost(match);extractor.log=Logger();extractor._retries=0;extractor._timeout=0
        extractor._init()  # deliberately bypass initialize/_init_session/_init_cookies
        post=None;resources=[]
        for message,locator,metadata in extractor.items():
            if message==Message.Directory:post=copy.deepcopy(metadata)
            elif message==Message.Url:resources.append((locator,copy.deepcopy(metadata)))
        parse_error=None
        if last_error:
            error=next((e for e in last_error if isinstance(e,MediaError)),last_error[-1])
            if isinstance(error,MediaError):raise error
            if post is None:raise MediaError(failure_reason(error),str(error))
            parse_error='source_fields_incomplete'
        if post is None:raise MediaError('unavailable')
        shape=_POST.fullmatch(urlsplit(url).path)
        if str(post.get('id'))!=shape[3] or post.get('user')!=shape[1]:
            raise MediaError('source_identity_mismatch')
        canonical=f'https://www.tiktok.com/@{post["user"]}/{"photo" if "imagePost" in post else "video"}/{post["id"]}'
        phases.append(dict(backend='gallery-dl',phase='extract',status='ok'))
        if 'imagePost' not in post:
            from .media_backend import _video_worker
            result=_video_worker(canonical,'tiktok',task,policy.max_bytes,policy.deadline,ffmpeg,ffprobe)
            result['phases']=phases+result.get('phases',[])
            if 'captured_manifest' in result:
                result['captured_manifest']['source_snapshot_sha256']=snapshots[-1]
            return result
        expected_images=len(post['imagePost'].get('images',[]))
        if not 1<=expected_images<=62:raise MediaError('image_count_limit')
        expected_music=(post['music'] is not None) if 'music' in post else None
        manifest=dict(source_snapshot_sha256=snapshots[-1],expected={'text':None,
            'media':expected_images+int(expected_music) if expected_music is not None else None,'attachments':None},artifacts=[],
            expected_images=expected_images,expected_music=expected_music,
            audio_expected=None, audio_observed=None,missing_reasons={'media':[]})
        if expected_music is None:manifest['missing_reasons']['media'].append('source_music_unknown')
        if parse_error:manifest['missing_reasons']['media'].append(parse_error)
        if expected_music and not any(data.get('type')=='audio' for _,data in resources):
            manifest['missing_reasons']['media'].append('music_unavailable')
        metadata=clean_metadata(dict(id=post['id'],extractor_key='TikTok',title=post['desc'],
                                     description=post['desc'],uploader=post['user'],timestamp=post['createTime']),canonical)
        payload=json.dumps(metadata,ensure_ascii=False,allow_nan=False).encode()
        (task/'metadata.json').write_bytes(payload)
        metadata_artifact=dict(axis='evidence',role='original',kind='text',mime='application/json',
            filename='metadata.json',bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest(),decode_status='ok')
        def checkpoint():
            manifest['media_counts']={'images':{'expected':expected_images,'observed':sum(a['kind']=='image' for a in manifest['artifacts'])},
                'music':{'expected':int(expected_music) if expected_music is not None else None,'observed':sum(a['kind']=='audio' for a in manifest['artifacts'])},
                'videos':{'expected':0,'observed':0}}
            pending=dict(status='partial',reason='interrupted',representation='images+music' if expected_music else 'images',
                         phases=phases,captured_manifest=dict(manifest,artifacts=manifest['artifacts']+[metadata_artifact]))
            temporary=task/'receipt.tmp';temporary.write_text(json.dumps(pending,allow_nan=False))
            temporary.replace(task/'receipt.json')
        checkpoint()
        for locator,data in resources:
            if data.get('type') not in ('image','audio'):continue
            kind=data['type'];num=data.get('num') or 0
            path=task/(f'image-{num:03d}.bin' if kind=='image' else 'music.bin')
            try:
                remaining(policy.deadline)
                total=0
                with ydl.urlopen(Request(locator)) as response, path.open('xb') as stream:
                    while True:
                        remaining(policy.deadline);block=response.read(65536)
                        if not block:break
                        total+=len(block)
                        if total>policy.max_bytes:raise MediaError('media_too_large')
                        stream.write(block)
                source_duration=data.get('duration') if kind=='audio' else None
                expected_duration=(source_duration if type(source_duration) in (int,float)
                    and math.isfinite(source_duration) and source_duration>0 else None)
                artifact=validate_media(path,kind=kind,deadline=policy.deadline,expected_duration=expected_duration,
                    ffmpeg=ffmpeg,ffprobe=ffprobe,max_bytes=policy.max_bytes)
                suffix={'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp','image/gif':'.gif',
                        'audio/mpeg':'.mp3','audio/mp4':'.m4a'}[artifact['mime']]
                name=(f'image-{num:03d}' if kind=='image' else 'music')+suffix
                path.rename(task/name)
                artifact.update(axis='media',role='original',filename=name,ordinal=num)
                manifest['artifacts'].append(artifact)
                phases.append(dict(backend='gallery-dl',phase='validate',status='ok',filename=name))
                checkpoint()
            except Exception as exc:
                path.unlink(missing_ok=True)
                reason=exc.reason if isinstance(exc,MediaError) else str(exc) if exc.__class__.__name__=='MediaValidationError' else failure_reason(exc)
                manifest['missing_reasons']['media'].append(f'{kind}_{num}_{reason}')
                phases.append(dict(backend='gallery-dl',phase='download',status='failed',reason=reason))
                if reason=='timeout':break
        manifest['artifacts'].append(metadata_artifact)
        enough=expected_music is not None and sum(a['axis']=='media' for a in manifest['artifacts'])==manifest['expected']['media'] and not manifest['missing_reasons']['media']
        if not any(a['axis']=='media' for a in manifest['artifacts']):raise MediaError('download_incomplete',phases=phases)
        return dict(status='ok' if enough else 'partial',reason=None if enough else 'failed_media',
                    representation='images+music' if expected_music else 'images',phases=phases,
                    captured_manifest=manifest,completeness=completeness(manifest))
