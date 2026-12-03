"""Version 1 outbox protocol; only the gateway consumer sends messages."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
from typing import Any, Protocol, runtime_checkable
import uuid
from copy import copy
import hashlib

DEFAULT_SPOOL = '/var/spool/assisthub/wecom-outbox'
MEDIA_LIMITS = {'file': 20 * 1024 * 1024, 'image': 10 * 1024 * 1024}
MAX_ENVELOPE_BYTES = 1024 * 1024
DELIVERY_KINDS = frozenset({'final', 'ack', 'progress'})
_ACK_ONLY_BODIES = frozenset({
    '收到', '收到。', '收到!', '收到！', '已收到', '已收到。', '已收到！',
    '好的，收到', '好的,收到', '好的收到', '收到，正在处理', '收到，处理中',
    'ack', 'ack_only', 'received',
})


def is_ack_only_body(content: str) -> bool:
    if not isinstance(content, str):
        return False
    return ' '.join(content.strip().split()).lower() in _ACK_ONLY_BODIES


def envelope_digest(message):
    """Bind a guarded queue item to the exact bytes approved by its producer."""
    return hashlib.sha256(json.dumps(message, sort_keys=True, ensure_ascii=False,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def prepare_spool(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True, mode=0o770)
    for name in ('tmp', 'new', 'sent', 'failed'):
        (root / name).mkdir(exist_ok=True, mode=0o770)


def atomic_json(root: Path, destination: Path, value: dict) -> None:
    """Publish complete, fsynced JSON using a same-filesystem atomic rename."""
    temporary = root / 'tmp' / (destination.name if destination.parent.name == 'new'
                                else f'.{uuid.uuid4()}.json')
    data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
    owned = False
    try:
        with temporary.open('xb') as stream:
            owned = True
            os.fchown(stream.fileno(), -1, root.stat().st_gid)
            os.fchmod(stream.fileno(), 0o660)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        descriptor = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        if owned:
            temporary.unlink(missing_ok=True)


def media_path(body: dict, kind: str) -> Path:
    raw = body.get('path')
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        raise ValueError('media path must be absolute')
    path = Path(raw)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('media path must be a regular file')
    if not info.st_mode & stat.S_IRGRP:
        raise ValueError('media must be group-readable by assisthub-notify')
    if info.st_size > MEDIA_LIMITS[kind]:
        raise ValueError(f'{kind} exceeds {MEDIA_LIMITS[kind]} bytes')
    if info.st_size == 0:
        raise ValueError('media file is empty')
    with path.open('rb') as stream:
        stream.read(1)
    name = body.get('filename')
    if not isinstance(name, str) or not name or Path(name).name != name or '\x00' in name:
        raise ValueError('filename must be a non-empty basename')
    return path


def validate_message(message: dict) -> None:
    if not isinstance(message, dict) or message.get('v') != 1:
        raise ValueError('unsupported outbox version')
    if not isinstance(message.get('id'), str):
        raise ValueError('id must be a UUID')
    uuid.UUID(message['id'])
    created = datetime.fromisoformat(message.get('created_at', ''))
    if created.tzinfo is None:
        raise ValueError('created_at must include timezone')
    target = message.get('to')
    if not isinstance(target, str) or not (target == 'owner' or
            (target.startswith('chat:') and target[5:].strip() and target[5:] == target[5:].strip())):
        raise ValueError('to must be owner or chat:<chatid>')
    if not isinstance(message.get('source'), str) or not message['source'].strip():
        raise ValueError('source is required')
    key = message.get('dedupe_key')
    if key is not None and (not isinstance(key, str) or not key):
        raise ValueError('dedupe_key must be a non-empty string or null')
    after = message.get('after')
    if after is not None:
        if not isinstance(after, str):
            raise ValueError('after must be a UUID or null')
        uuid.UUID(after)
    sensitive = message.get('sensitive', False)
    if not isinstance(sensitive, bool):
        raise ValueError('sensitive must be a boolean')
    if 'release_binding' in message:
        from adapters.share_intake.delivery_recovery import ReleaseBinding
        binding = ReleaseBinding(**message['release_binding'])
        if binding.operation != 'deliver' or binding.destination != target:
            raise ValueError('release_destination_mismatch')
    if 'delivery_kind' in message and message['delivery_kind'] is not None:
        if not isinstance(message['delivery_kind'], str) or message['delivery_kind'] not in DELIVERY_KINDS:
            raise ValueError('delivery_kind must be one of final, ack, progress')
    kind, body = message.get('kind'), message.get('body')
    if not isinstance(body, dict):
        raise ValueError('body must be an object')
    if kind == 'markdown':
        content = body.get('content')
        if not isinstance(content, str) or not content.strip() or len(content) > 4000:
            raise ValueError('markdown content must be a non-empty string of at most 4000 characters')
        if message.get('delivery_kind') == 'final' and is_ack_only_body(content):
            raise ValueError('final markdown delivery cannot be an ack-only message')
    elif kind == 'template_card':
        if not isinstance(body.get('template_card'), dict) or not body['template_card']:
            raise ValueError('template_card must be a non-empty object')
    elif kind in MEDIA_LIMITS:
        media_path(body, kind)
    else:
        raise ValueError('unsupported notification kind')
    if len(json.dumps(message, ensure_ascii=False, allow_nan=False).encode('utf-8')) > MAX_ENVELOPE_BYTES:
        raise ValueError('JSON envelope exceeds 1 MiB')


@runtime_checkable
class Notifier(Protocol):
    def send_markdown(self, content: str, *, to: str = 'owner', dedupe_key: str | None = None, after: str | None = None, sensitive: bool = False) -> str: ...
    def send_card(self, template_card: dict, *, to: str = 'owner', dedupe_key: str | None = None, after: str | None = None, sensitive: bool = False) -> str: ...
    def send_file(self, path: str | Path, filename: str | None = None, *, to: str = 'owner', dedupe_key: str | None = None, after: str | None = None, sensitive: bool = False) -> str: ...
    def send_image(self, path: str | Path, filename: str | None = None, *, to: str = 'owner', dedupe_key: str | None = None, after: str | None = None, sensitive: bool = False) -> str: ...


class WecomOutboxNotifier:
    def __init__(self, spool_dir: str | Path | None = None, *, source: str = 'assisthub'):
        self.spool_dir = Path(spool_dir or os.environ.get('ASSISTHUB_WECOM_OUTBOX') or DEFAULT_SPOOL)
        self.source = source
        prepare_spool(self.spool_dir)

    def with_release(self, binding, journal):
        # Invocation-local copy: never mutate the shared channel notifier.
        scoped = copy(self)
        scoped._release = (binding, journal)
        return scoped

    def _enqueue(self, kind: str, body: dict, to: str, dedupe_key: str | None,
                 after: str | None, sensitive: bool, delivery_kind: str | None = None) -> str:
        if not isinstance(sensitive, bool):
            raise ValueError('sensitive must be a boolean')
        message: dict[str, Any] = {
            'v':1, 'id':str(uuid.uuid4()), 'created_at':datetime.now(timezone.utc).isoformat(),
            'kind':kind, 'to':to, 'dedupe_key':dedupe_key, 'body':body, 'source':self.source,
        }
        if after is not None:
            message['after'] = after
        if sensitive:
            message['sensitive'] = True
        if delivery_kind is not None:
            message['delivery_kind'] = delivery_kind
        release = getattr(self, '_release', None)
        if release is not None:
            binding, journal = release
            message['release_binding'] = binding.to_dict()
        validate_message(message)
        if release is not None:
            # Register before publishing; a crash or ambiguous enqueue can only
            # lead to reconciliation of these ids, never another dispatch.
            journal.attach_outbox(binding, message['id'], envelope_digest(message))
        atomic_json(self.spool_dir, self.spool_dir / 'new' / f"{message['id']}.json", message)
        return message['id']

    def send_markdown(self, content, *, to='owner', dedupe_key=None, after=None, sensitive=False, delivery_kind=None):
        return self._enqueue('markdown', {'content':content}, to, dedupe_key, after, sensitive, delivery_kind=delivery_kind)

    def send_card(self, template_card, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        return self._enqueue('template_card', {'template_card':template_card}, to, dedupe_key, after, sensitive)

    def send_file(self, path, filename=None, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        return self._enqueue('file', {'path':str(path), 'filename':filename or Path(path).name}, to, dedupe_key, after, sensitive)

    def send_image(self, path, filename=None, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        return self._enqueue('image', {'path':str(path), 'filename':filename or Path(path).name}, to, dedupe_key, after, sensitive)
