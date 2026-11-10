"""Validated adapter to actual pinned XHS-Downloader pure media modules.

No upstream network request module is imported. The source envelope/identity
remains the existing bounded JSON parser; only media selection is delegated.
"""
from datetime import datetime,timezone
import hashlib
from html import escape
import ipaddress
from urllib.parse import urlsplit
from .contracts import safe_url
from .vendor.xhs.image import Image
from .vendor.xhs.video import Video
from .vendor.xhs.namespace import Namespace
from .wechat_content import validate_asset_paths
import os
from .fetch import SecureFetcher
from .contracts import Candidate

REFERENCE_COMMIT='3261312721f0b37c705ba6515885bc7f34349f2f'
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

def media_assets(note):
    """One logical image per source position; preserve missing and LivePhoto rows."""
    result=[];images=note.get('imageList') if isinstance(note.get('imageList'),list) else []
    note_type=note.get('type')
    for index,row in enumerate(images,1):
        asset_id=f'image-{index:03d}';original=None;live=None
        row=row if isinstance(row,dict) else {}
        raw=safe_media(row.get('urlDefault') or row.get('url'))
        # Upstream AUTO token recipe is grounded only for the source Webpic
        # transform shape. Other direct originals retain their source URL.
        if raw and urlsplit(raw).hostname in ('sns-webpic-qc.xhscdn.com','sns-webpic-bd.xhscdn.com'):
            path=urlsplit(raw).path.split('!',1)[0].lstrip('/').split('/')
            if len(path)>=3 and all(path):
                prepared={**row,'urlDefault':raw,'stream':row.get('stream') or {}}
                try:
                    links,lives=Image.get_image_link(Namespace({'imageList':[prepared]}),'auto')
                    original=safe_media(links[0]);live=safe_media(lives[0])
                except (ValueError,TypeError,AttributeError,IndexError):pass
            elif media_mime(raw):original=raw
        else:
            original=raw
            # Reuse upstream live selection even when the still is direct.
            if isinstance(row.get('stream'),dict) and row['stream']:
                try:
                    prepared={**row,'urlDefault':'https://sns-webpic-qc.xhscdn.com/a/b/placeholder','stream':row['stream']}
                    _,lives=Image.get_image_link(Namespace({'imageList':[prepared]}),'auto');live=safe_media(lives[0])
                except (ValueError,TypeError,AttributeError,IndexError):pass
        role='cover' if note_type=='video' else 'content'
        result.append(dict(asset_id=asset_id,candidate_id=asset_id,position=index,kind='image',role=role,url=original,mime=media_mime(original)))
        if row.get('stream'):
            result.append(dict(asset_id=f'live-{index:03d}',candidate_id=f'live-{index:03d}',position=index,kind='video',role='content',url=live,mime='video/mp4' if live else None))
    video=note.get('video')
    if note_type=='video' or isinstance(video,dict) and video:
        original=None
        try:
            urls=Video.deal_video_link(Namespace(note));original=safe_media(urls[0]) if urls else None
            if original and urlsplit(original).hostname=='sns-video-bd.xhscdn.com':
                path=urlsplit(original).path
                if not path.strip('/') or any(c in path for c in '\\?#') or '..' in path.split('/'):original=None
        except (ValueError,TypeError,AttributeError,IndexError):pass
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
        source_snapshot_sha256=hashlib.sha256(raw).hexdigest(),reference_commit=REFERENCE_COMMIT)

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
