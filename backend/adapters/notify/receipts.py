"""Read terminal gateway acknowledgements; missing means pending, never sent."""
import json
import logging
import os
from pathlib import Path
import stat
import uuid
from .outbox import DEFAULT_SPOOL

logger = logging.getLogger(__name__)

STATUSES = {'sent', 'deduplicated', 'failed', 'rejected', 'delivery_unknown'}


def successful_receipt(message_id, spool_dir=None, *, expected=None):
    """Resolve a terminal ACK, including aliases; absence/ambiguity is not success.

    The returned id is the remote acknowledgement, never the queue UUID.
    Each dedupe hop must retain the same target and logical key.
    """
    seen = set()
    identity = None
    while message_id not in seen and len(seen) < 64:
        seen.add(message_id)
        row = read_receipt(message_id, spool_dir)
        if row is None:
            return None
        if expected and any(row.get(key) != value for key, value in expected.items()):
            raise ValueError('receipt_intent_mismatch')
        if identity is None:
            identity = (row.get('to'), row.get('dedupe_key'))
        elif identity != (row.get('to'), row.get('dedupe_key')):
            raise ValueError('dedupe_intent_mismatch')
        if row['status'] == 'deduplicated':
            message_id = row.get('duplicate_of')
            expected = None
            continue
        if row['status'] != 'sent':
            return None
        remote = row.get('remote_receipt_id')
        if not isinstance(remote, str) or not remote.strip():
            raise ValueError('remote_receipt_required')
        return row
    raise ValueError('dedupe_cycle_or_limit')


def read_receipt(message_id, spool_dir=None):
    try:
        if str(uuid.UUID(message_id)) != message_id: raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError('receipt_id_must_be_uuid') from None
    root = Path(spool_dir or os.environ.get('ASSISTHUB_WECOM_OUTBOX') or DEFAULT_SPOOL)
    found = []
    for terminal in ('sent', 'failed'):
        path = root / terminal / (message_id + '.receipt.json')
        try: fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError: continue
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024*1024:
                raise ValueError('invalid_receipt_file')
            value = json.loads(stream.read(1024*1024+1))
        if (not isinstance(value, dict) or value.get('v') != 1 or value.get('id') != message_id
                or value.get('status') not in STATUSES
                or (value['status'] in ('sent', 'deduplicated')) != (terminal == 'sent')):
            raise ValueError('invalid_receipt')
        found.append(value)
    if len(found) > 1: raise ValueError('conflicting_receipts')
    return found[0] if found else None


def iter_receipts(spool_dir=None, *, source=None):
    """Enumerate validated terminal receipts, optionally scoped to one producer."""
    root=Path(spool_dir or os.environ.get('ASSISTHUB_WECOM_OUTBOX') or DEFAULT_SPOOL)
    seen=set()
    skipped=0
    for folder in ('sent','failed'):
        for path in (root/folder).glob('*.receipt.json'):
            mid=path.name[:-len('.receipt.json')]
            if mid in seen:continue
            seen.add(mid)
            try:
                value=read_receipt(mid,root)
            except (ValueError, OSError):
                skipped += 1
                logger.warning("receipt_skipped file=%s count=%d", path.name, skipped)
                continue
            if value is not None and (source is None or value.get('source')==source):yield value
