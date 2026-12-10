"""Single-public-post yt-dlp video + first-party TikTok image/music adapter.

Clean-room public page __UNIVERSAL_DATA_FOR_REHYDRATION__ parser (zero GPL code).
Never uses gallery-dl or any third-party GPL extractor.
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


_REHYDRATION_RE = re.compile(
    r'<script[^>]*\bid=["\']__UNIVERSAL_DATA_FOR_REHYDRATION__["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)


def _extract_tiktok_rehydration(html: str):
    """First-party public post extraction from TikTok SSR rehydration JSON."""
    m = _REHYDRATION_RE.search(html or "")
    if not m:
        low = (html or "").lower()
        if 'id="cs"' in low or "id='cs'" in low or "challenge" in low:
            raise MediaError("challenge_required")
        raise MediaError("unavailable")
    try:
        blob = json.loads(m.group(1))
    except Exception as exc:
        raise MediaError("source_fields_incomplete", str(exc)) from exc
    scope = blob.get("__DEFAULT_SCOPE__") if isinstance(blob, dict) else None
    detail = scope.get("webapp.video-detail") if isinstance(scope, dict) else None
    if not isinstance(detail, dict):
        raise MediaError("unavailable")
    status = detail.get("statusCode", 0)
    if status != 0:
        if status in (10216, 10222):
            raise MediaError("login_required")
        if status == 10231:
            raise MediaError("geo_restricted")
        raise MediaError("unavailable")
    item_info = detail.get("itemInfo") if isinstance(detail.get("itemInfo"), dict) else None
    item = item_info.get("itemStruct") if isinstance(item_info, dict) else None
    if not isinstance(item, dict):
        raise MediaError("unavailable")
    author = item.get("author") if isinstance(item.get("author"), dict) else {}
    post = {
        "id": item.get("id"),
        "user": author.get("uniqueId"),
        "desc": item.get("desc") or "",
        "createTime": item.get("createTime"),
    }
    if isinstance(item.get("imagePost"), dict):
        post["imagePost"] = item["imagePost"]
    resources = []
    parse_error = None
    images = (post.get("imagePost") or {}).get("images") if isinstance(post.get("imagePost"), dict) else None
    if isinstance(images, list):
        for idx, img in enumerate(images, 1):
            url_list = ((img.get("imageURL") or {}).get("urlList")) if isinstance(img, dict) else None
            if isinstance(url_list, list) and url_list and isinstance(url_list[0], str):
                resources.append((url_list[0], {"type": "image", "num": idx}))
    if "music" in item:
        music = item.get("music")
        post["music"] = music
        if music is not None:
            play_url = music.get("playUrl") if isinstance(music, dict) else None
            if isinstance(play_url, str) and play_url:
                resources.append((play_url, {"type": "audio", "num": 0, "duration": music.get("duration")}))
            else:
                parse_error = "source_fields_incomplete"
    return post, resources, parse_error


def acquire(url, task, policy, *, ffmpeg, ffprobe):
    """Host-private result; metadata/manifest never expose signed CDN URLs."""
    if not can_handle(url):raise MediaError('unsupported_platform')
    from yt_dlp.networking.common import Request
    from yt_dlp.networking.impersonate import ImpersonateTarget
    task=Path(task);phases=[];snapshots=[]
    YDL=secure_ydl_class(policy)
    opts=ydl_options(task,'tiktok',policy.max_bytes,ffmpeg)
    opts['impersonate']=ImpersonateTarget(client='chrome')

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

        shape=_POST.fullmatch(urlsplit(url).path)
        page_url=f'https://www.tiktok.com/@{shape[1]}/video/{shape[3]}'
        page=request(page_url)
        post,resources,parse_error=_extract_tiktok_rehydration(page.text)
        if str(post.get('id'))!=shape[3] or post.get('user')!=shape[1]:
            raise MediaError('source_identity_mismatch')
        canonical=f'https://www.tiktok.com/@{post["user"]}/{"photo" if "imagePost" in post else "video"}/{post["id"]}'
        phases.append(dict(backend='mimi-tiktok',phase='extract',status='ok'))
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
                phases.append(dict(backend='mimi-tiktok',phase='validate',status='ok',filename=name))
                checkpoint()
            except Exception as exc:
                path.unlink(missing_ok=True)
                reason=exc.reason if isinstance(exc,MediaError) else str(exc) if exc.__class__.__name__=='MediaValidationError' else failure_reason(exc)
                manifest['missing_reasons']['media'].append(f'{kind}_{num}_{reason}')
                phases.append(dict(backend='mimi-tiktok',phase='download',status='failed',reason=reason))
                if reason=='timeout':break
        manifest['artifacts'].append(metadata_artifact)
        enough=expected_music is not None and sum(a['axis']=='media' for a in manifest['artifacts'])==manifest['expected']['media'] and not manifest['missing_reasons']['media']
        if not any(a['axis']=='media' for a in manifest['artifacts']):raise MediaError('download_incomplete',phases=phases)
        return dict(status='ok' if enough else 'partial',reason=None if enough else 'failed_media',
                    representation='images+music' if expected_music else 'images',phases=phases,
                    captured_manifest=manifest,completeness=completeness(manifest))
