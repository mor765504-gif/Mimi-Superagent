"""First-party XHS SSR note & pure media parser (zero third-party GPL code).

The source envelope/identity remains the bounded JSON parser; image/video/live
resource selection uses pure first-party field resolution.
"""
from datetime import datetime,timezone
import hashlib
from html import escape
import ipaddress
from urllib.parse import urlsplit
from .contracts import safe_url
from .wechat_content import validate_asset_paths
import os
from .fetch import SecureFetcher
from .contracts import Candidate

_MIMES={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.gif':'image/gif','.webp':'image/webp','.mp4':'video/mp4'}

def probe_image(fetcher,url,expires,*,max_bytes=None):
    """Acquire a real source image once; caller transfers or discards its stage.

    MIME is inferred only from source bytes, never a transformed URL suffix.
    SecureFetcher still owns DNS/pinning/redirect/byte/deadline policy.
    """
    reader=SecureFetcher(fetcher.root,resolver=fetcher.resolver, fake_ip_range=getattr(fetcher, 'fake_ip_range', None),transport=fetcher.transport,
        clock=fetcher.clock,max_bytes=min(fetcher.max_bytes,max_bytes) if max_bytes is not None else fetcher.max_bytes,
        max_redirects=fetcher.max_redirects,deadline=fetcher.deadline)
    if reader.root_identity!=fetcher.root_identity:raise ValueError('staging_changed')
    stage=reader.fetch(Candidate('image-inspection','image','application/octet-stream',None,'locator:inspection',expires),url)
    try:
        reader.verify(stage);root=reader._root_fd()
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=root)
            try:head=os.read(fd,16)
            finally:os.close(fd)
        finally:os.close(root)
        reader.verify(stage)
        if head.startswith(b'\xff\xd8\xff'):mime='image/jpeg'
        elif head.startswith(b'\x89PNG\r\n\x1a\n'):mime='image/png'
        elif head.startswith(b'RIFF') and head[8:12]==b'WEBP':mime='image/webp'
        elif head.startswith((b'GIF87a',b'GIF89a')):mime='image/gif'
        else:raise ValueError('image_representation_unrecognized')
        return mime,reader,stage
    except Exception:
        reader.discard(stage);raise

def safe_media(raw):
    if not isinstance(raw,str) or not raw:return None
    if raw.startswith('//'):raw='https:'+raw
    try:
        p=safe_url(raw,ephemeral=True)
        if p.scheme!='https' or p.port not in (None,443):return None
        try:ipaddress.ip_address(p.hostname);return None
        except ValueError:pass
        return raw
    except ValueError:return None

def media_mime(url):
    if not url:return None
    path=urlsplit(url).path.lower()
    return next((mime for ext,mime in _MIMES.items() if path.endswith(ext)),None)

def media_schema_issues(note):
    """Absent/unrecognized schema is not affirmative evidence of no media.

    The supported text-only shape explicitly declares a normal note and an
    empty image list. Missing/null lists or future types keep counts unknown.
    """
    issues=[]
    if 'imageList' not in note:issues.append('image_list_schema_missing')
    elif note['imageList'] is None:issues.append('image_list_schema_null')
    elif not isinstance(note['imageList'],list):issues.append('image_list_schema_unrecognized')
    if note.get('type') not in ('normal','video'):issues.append('post_type_unrecognized')
    if 'video' in note and note['video'] is not None and not isinstance(note['video'],dict):
        issues.append('video_schema_unrecognized')
    return issues

def _clean_media_url(value):
    if not isinstance(value,str) or not value:return None
    cleaned=value
    if '\\u' in cleaned or '\\U' in cleaned:
        try:cleaned=bytes(cleaned,'utf-8').decode('unicode_escape')
        except Exception:cleaned=value
    return safe_media(cleaned)


def _extract_xhs_live_url(stream):
    if not isinstance(stream,dict):return None
    for entries in stream.values():
        if not isinstance(entries,list) or not entries:continue
        first=entries[0]
        if not isinstance(first,dict):continue
        backups=first.get('backupUrls')
        candidate=(backups[0] if isinstance(backups,list) and backups else None) or first.get('masterUrl')
        cleaned=_clean_media_url(candidate)
        if cleaned:return cleaned
    return None


def _extract_xhs_video_url(note):
    video=note.get('video')
    if not isinstance(video,dict):return None
    consumer=video.get('consumer')
    if isinstance(consumer,dict) and isinstance(consumer.get('originVideoKey'),str) and consumer['originVideoKey']:
        return _clean_media_url(f"https://sns-video-bd.xhscdn.com/{consumer['originVideoKey']}")
    media=video.get('media')
    stream=media.get('stream') if isinstance(media,dict) else None
    if not isinstance(stream,dict):return None
    items=[]
    for entries in stream.values():
        if isinstance(entries,list):
            items.extend(e for e in entries if isinstance(e,dict))
    if not items:return None
    items.sort(key=lambda x:int(x.get('height') or 0))
    top=items[-1]
    backups=top.get('backupUrls')
    return _clean_media_url((backups[0] if isinstance(backups,list) and backups else None) or top.get('masterUrl'))


def media_assets(note):
    """One logical image per source position; preserve missing and LivePhoto rows."""
    result=[];images=note.get('imageList') if isinstance(note.get('imageList'),list) else []
    note_type=note.get('type')
    for index,row in enumerate(images,1):
        asset_id=f'image-{index:03d}';original=None;live=None
        row=row if isinstance(row,dict) else {}
        raw=safe_media(row.get('urlDefault') or row.get('url'))
        # Resolve webpic transform URLs to original sns-img-bd CDN paths while keeping direct URLs unchanged.
        if raw and urlsplit(raw).hostname in ('sns-webpic-qc.xhscdn.com','sns-webpic-bd.xhscdn.com'):
            path=urlsplit(raw).path.split('!',1)[0].lstrip('/').split('/')
            if len(path)>=3 and all(path):
                token='/'.join(path[2:])
                original=_clean_media_url(f'https://sns-img-bd.xhscdn.com/{token}')
                live=_extract_xhs_live_url(row.get('stream'))
            elif media_mime(raw):original=raw
        else:
            original=raw
            if isinstance(row.get('stream'),dict) and row['stream']:
                live=_extract_xhs_live_url(row.get('stream'))
        role='cover' if note_type=='video' else 'content'
        result.append(dict(asset_id=asset_id,candidate_id=asset_id,position=index,kind='image',role=role,url=original,mime=media_mime(original)))
        if row.get('stream'):
            result.append(dict(asset_id=f'live-{index:03d}',candidate_id=f'live-{index:03d}',position=index,kind='video',role='content',url=live,mime='video/mp4' if live else None))
    video=note.get('video')
    if note_type=='video' or isinstance(video,dict) and video:
        original=_extract_xhs_video_url(note)
        if original and urlsplit(original).hostname=='sns-video-bd.xhscdn.com':
            path=urlsplit(original).path
            if not path.strip('/') or any(c in path for c in '\\?#') or '..' in path.split('/'):original=None
        result.append(dict(asset_id='video-original',candidate_id='video-original',position=1,kind='video',role='content',url=original,mime='video/mp4' if original else None))
    return result

def parse_original(raw,source_id):
    from .providers.xiaohongshu import _note,PAGE_LIMIT,_ID
    import re
    if type(raw) is not bytes or not 0<len(raw)<=PAGE_LIMIT or not re.fullmatch(_ID,source_id):raise ValueError('xhs_snapshot_invalid')
    note=_note(raw,source_id)
    user=note.get('user') if isinstance(note.get('user'),dict) else {}
    time=note.get('time');published=None
    if type(time) in (int,float) and 0<time<32503680000000:
        try:published=datetime.fromtimestamp(time/1000,timezone.utc).isoformat()
        except (ValueError,OverflowError,OSError):pass
    return dict(source='xiaohongshu',source_id=source_id,title=note.get('title') if isinstance(note.get('title'),str) else None,
        description=note.get('desc') if isinstance(note.get('desc'),str) else '',author=user.get('nickname') or user.get('nickName'),
        published_at=published,note_type=note.get('type'),assets=media_assets(note),media_schema_issues=media_schema_issues(note),
        source_snapshot_sha256=hashlib.sha256(raw).hexdigest())

def to_markdown(parsed):
    parts=['# '+parsed['title']] if parsed.get('title') else []
    if parsed.get('author'):parts.append('Author: '+str(parsed['author']))
    parts.append(parsed['description'])
    for asset in parsed['assets']:
        if asset['kind']=='image':parts.append('![Image %d](%s)'%(asset['position'],asset['asset_id']))
        else:parts.append('[Video %d](%s)'%(asset['position'],asset['asset_id']))
    if parsed.get('media_schema_issues'):parts.append('[Media completeness unverified]')
    return '\n\n'.join(parts).rstrip()+'\n'

def original_completeness(raw,source_id):
    p=parse_original(raw,source_id);assets=[a for a in p['assets'] if a['role']=='content'];schema=p['media_schema_issues'];gaps=list(schema)
    if assets:gaps.append('media_adoption_pending')
    if any(not a['url'] for a in assets):gaps.append('media_source_unresolved')
    if p['note_type']=='video' and not any(a['kind']=='video' and a['url'] for a in assets):gaps.append('video_original_missing')
    if len(p['assets'])>63:gaps.append('candidate_contract_limit')
    return dict(requested_scope='single_public_note_snapshot',required=['text']+(['media'] if assets or schema else []),
        text=dict(status='complete',expected=1,observed=1),media=dict(status='partial' if assets or schema else 'unknown',expected=None if schema else len(assets) or None,observed=None),
        attachments=dict(status='unknown',expected=None,observed=None),source_snapshot_sha256=p['source_snapshot_sha256'],missing_reasons=gaps)

def render_offline(parsed,asset_paths):
    validate_asset_paths(asset_paths);missing=[];items=[]
    if parsed.get('media_schema_issues'):
        missing.append('media-schema');items.append('<p>[Missing media resources: completeness unverified]</p>')
    for a in parsed['assets']:
        asset_id=a['asset_id'];path=asset_paths.get(asset_id)
        if path is None:missing.append(asset_id);items.append('<p>[missing '+escape(asset_id)+']</p>')
        elif a['kind']=='image':items.append('<img src="'+escape(path,quote=True)+'" alt="Image '+str(a['position'])+'">')
        else:items.append('<video controls src="'+escape(path,quote=True)+'"></video>')
    csp="default-src 'none'; img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'"
    return dict(html='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(csp,quote=True)+'"><title>'+escape(parsed.get('title') or 'XHS')+'</title></head><body><h1>'+escape(parsed.get('title') or 'XHS')+'</h1><pre>'+escape(parsed['description'])+'</pre>'+''.join(items)+'</body></html>',missing_asset_ids=missing)
