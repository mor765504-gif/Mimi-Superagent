"""Mimi media ingress: bind Lark attachments to the multimodal MCP.

Registers this event's downloaded image/audio/video bytes into the multimodal
MaterialRegistry so the model can call mcp__multimodal__* tools with a
MaterialRef. Deliberately free of turn credentials, broker calls and Core
coupling: the default profile is a single-owner private secretary, so the
gateway's own Feishu allowlist is the trust boundary.
"""
import hashlib
import json
import os
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

_events = {}
_events_lock = threading.Lock()
_EVENT_TTL = 300
_MAX_EVENTS = 128
_MAX_UPLOADS = 16
_MAX_MEDIA = 100 * 1024 * 1024

_MEDIA_TYPES = {
    '.png': ('image/png', 'image'), '.jpg': ('image/jpeg', 'image'),
    '.jpeg': ('image/jpeg', 'image'), '.webp': ('image/webp', 'image'),
    '.gif': ('image/gif', 'image'), '.wav': ('audio/wav', 'audio'),
    '.mp3': ('audio/mpeg', 'audio'), '.m4a': ('audio/mp4', 'audio'),
    '.ogg': ('audio/ogg', 'audio'), '.opus': ('audio/ogg', 'audio'),
    '.mp4': ('video/mp4', 'video'), '.mov': ('video/quicktime', 'video'),
    '.webm': ('video/webm', 'video'),
}


def _sniff(content):
    """Best-effort (mime, category) from magic bytes.

    Lark downloads arrive under a generic extension, so the suffix cannot be
    trusted. The registry stores this value and the MCP re-derives the real type
    from the same bytes, so a suffix-derived MIME produces media_type_mismatch.
    """
    head = content[:16]
    if head[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png', 'image'
    if head[:3] == b'\xff\xd8\xff':
        return 'image/jpeg', 'image'
    if head[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif', 'image'
    if head[:4] == b'RIFF':
        if head[8:12] == b'WEBP':
            return 'image/webp', 'image'
        if head[8:12] == b'WAVE':
            return 'audio/wav', 'audio'
    if head[:3] == b'ID3' or head[:2] in (b'\xff\xfb', b'\xff\xf3', b'\xff\xf2', b'\xff\xfa'):
        return 'audio/mpeg', 'audio'
    if head[:4] == b'OggS':
        return 'audio/ogg', 'audio'
    if head[4:8] == b'ftyp':
        brand = head[8:12]
        if brand[:3] in (b'M4A', b'M4B') or brand in (b'mp42', b'mp41', b'isom', b'iso2', b'avc1'):
            return 'audio/mp4', 'audio'
        return 'video/mp4', 'video'
    if head[4:8] in (b'moov', b'mdat', b'wide', b'free'):
        return 'video/quicktime', 'video'
    if head[:4] == b'\x1aE\xdf\xa3':
        return 'video/webm', 'video'
    return None


def _entry():
    from hermes_cli.config import load_config_readonly
    entry = (load_config_readonly().get('mcp_servers') or {}).get('multimodal') or {}
    if not entry:
        raise ValueError('multimodal_unconfigured')
    if entry.get('enabled') is False:
        raise ValueError('multimodal_disabled')
    return entry


def _host(entry):
    path = Path(entry['env']['ASSISTHUB_MULTIMODAL_HOST'])
    return json.loads(path.read_text(encoding='utf-8'))


def _registry(entry, host):
    from adapters.multimodal.production import load_ingress_registry
    return load_ingress_registry(entry['env']['ASSISTHUB_MULTIMODAL_HOST'],
                                 owner=host['owner'], chat=host['chat'])


def _outbound_active(entry, host):
    try:
        from adapters.multimodal.production import is_ingress_outbound_active
        return is_ingress_outbound_active(entry['env']['ASSISTHUB_MULTIMODAL_HOST'],
                                          owner=host['owner'], chat=host['chat'])
    except Exception:
        return False


def session_identity():
    from gateway import session_context
    if not session_context.session_context_engaged():
        raise ValueError('actual_session_required')

    def get(name):
        value = session_context._VAR_MAP[name].get()
        if value is session_context._UNSET:
            raise ValueError('task_session_required')
        return value
    if get('HERMES_SESSION_PLATFORM') not in ('feishu', 'lark'):
        raise ValueError('feishu_gateway_required')
    return {'sender': get('HERMES_SESSION_USER_ID'),
            'chat': get('HERMES_SESSION_CHAT_ID'),
            'event_id': get('HERMES_SESSION_MESSAGE_ID')}


def _event_key(who):
    return (who['sender'], who['chat'], who['event_id'])


def _register_media(paths, who, entry, host, fetched_at):
    from adapters.capability_contracts import MaterialRef
    materials = []
    registry = None
    for index, raw_path in enumerate(paths):
        path = Path(raw_path)
        media = _MEDIA_TYPES.get(path.suffix.lower())
        if media is None:
            continue
        if registry is None:
            registry = _registry(entry, host)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_MEDIA:
                raise ValueError('invalid_media_upload')
            content = stream.read(_MAX_MEDIA + 1)
        if not content or len(content) > _MAX_MEDIA:
            raise ValueError('invalid_media_upload')
        digest = hashlib.sha256(content).hexdigest()
        mime, category = _sniff(content) or media
        identity = json.dumps([who['sender'], who['chat'], who['event_id'], index, digest],
                              separators=(',', ':'))
        ref = MaterialRef(source_ref={'surface': 'mimi-lark', 'event_id': who['event_id']},
                          revision=who['event_id'], sha256=digest, mime=mime,
                          original_name=None,
                          blob_ref='blob:mimi-media/' + hashlib.sha256(identity.encode()).hexdigest(),
                          fetched_at=fetched_at, locators=(), kind='original')
        materials.append(registry.register(ref, content, category=category).to_dict())
    return materials


def pre_gateway_dispatch(event=None, **kwargs):
    try:
        source = getattr(event, 'source', None)
        if source is None or getattr(event, 'internal', False):
            return None
        if getattr(getattr(source, 'platform', None), 'value', None) not in ('feishu', 'lark'):
            return None
        if not getattr(event, 'message_id', None):
            return None
        entry = _entry()
        host = _host(entry)
        who = {'sender': source.user_id, 'chat': source.chat_id, 'event_id': event.message_id}
        paths = list(getattr(event, 'media_urls', []) or [])
        with _events_lock:
            previous = _events.get(_event_key(who), (0, None))[1]
        fetched_at = (previous or {}).get('media_fetched_at') or datetime.now(timezone.utc).isoformat()
        record = dict(who, text=getattr(event, 'text', '') or '')
        materials = []
        media_registered = False
        try:
            if len(paths) > _MAX_UPLOADS:
                raise ValueError('too_many_media_uploads')
            materials = _register_media(paths, who, entry, host, fetched_at)
            media_registered = bool(materials) and len(materials) == len(paths)
        except Exception:
            record['media_error'] = 'mimi_media_registration_failed'
        if not paths and previous and previous.get('materials'):
            materials = previous['materials']
        if materials:
            record['materials'] = materials
            record['media_fetched_at'] = fetched_at
        with _events_lock:
            now = time.time()
            for key, (expiry, _) in list(_events.items()):
                if expiry <= now:
                    _events.pop(key, None)
            if len(_events) >= _MAX_EVENTS:
                raise ValueError('turn_registry_full')
            _events[_event_key(who)] = (now + _EVENT_TTL, record)
        if media_registered and _outbound_active(entry, host):
            event.media_urls = []
            if hasattr(event, 'media_types'):
                event.media_types = []
        return None
    except Exception:
        return {'action': 'skip', 'reason': 'mimi_media_binding_invalid'}


def pre_llm_call(user_message=None, **kwargs):
    try:
        who = session_identity()
        with _events_lock:
            expiry, event = _events.get(_event_key(who), (0, None))
            if expiry <= time.time() or event is None:
                return None
            materials = list(event.get('materials') or [])
        if not materials:
            return None
        return {'context': (
            '本消息的附件已登记为受控素材（MaterialRef）。这些是 capability/v1 引用，不是文件路径，'
            'terminal / file 工具读不到它们，不要尝试用 terminal 打开或 cat 这些 blob。'
            '要查看内容必须调用多模态工具，material_ref 参数直接传下面 JSON 里的对象：'
            '图片→mcp__multimodal__inspect_visual；音频→mcp__multimodal__transcribe_audio；'
            '文档→mcp__multimodal__parse_document；视频→mcp__multimodal__analyze_video。\n'
            '素材：' + json.dumps(materials, ensure_ascii=False))}
    except Exception:
        return None


def pre_tool_call(tool_name='', args=None, **kwargs):
    if not isinstance(tool_name, str) or not tool_name.startswith('mcp__multimodal__'):
        return None
    try:
        session_identity()
    except Exception:
        return {'action': 'block', 'message': '当前消息未绑定媒体入口；多模态工具未执行。'}
    return None


def register(ctx):
    ctx.register_hook('pre_gateway_dispatch', pre_gateway_dispatch)
    ctx.register_hook('pre_llm_call', pre_llm_call)
    ctx.register_hook('pre_tool_call', pre_tool_call)
