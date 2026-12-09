"""Read-only notification projection over the existing gateway spool/receipts.

No sender, database or inferred success here. PR369's successful_receipt is used
when installed; the bounded fallback applies the same strict ACK/alias checks on
older hosts, whose sent-without-ACK receipts remain unconfirmed.
"""
import json
import os
from pathlib import Path
import stat
from adapters.notify import receipts


class ReceiptProjection:
    def __init__(self, spool_dir):
        self.root = Path(spool_dir)

    def _ack(self, mid, expected):
        strict = getattr(receipts, 'successful_receipt', None)
        if strict is not None:
            return strict(mid, self.root, expected=expected)
        identity, seen = None, set()
        while mid not in seen and len(seen) < 64:
            seen.add(mid)
            row = receipts.read_receipt(mid, self.root)
            if row is None:
                return None
            if expected and any(row.get(k) != v for k, v in expected.items()):
                raise ValueError('receipt_intent_mismatch')
            pair = row.get('to'), row.get('dedupe_key')
            if identity is None:
                identity = pair
            elif pair != identity:
                raise ValueError('dedupe_intent_mismatch')
            if row['status'] == 'deduplicated':
                if not pair[1]:
                    raise ValueError('dedupe_key_required')
                mid, expected = row.get('duplicate_of'), None
                continue
            if row['status'] != 'sent':
                return None
            remote = row.get('remote_receipt_id')
            if not isinstance(remote, str) or not remote.strip():
                raise ValueError('remote_receipt_required')
            return row
        raise ValueError('dedupe_cycle_or_limit')

    def project(self, row):
        mid = row['outbox_id']
        expected = dict(to=row['target'], dedupe_key=row['outbox_key'], source=row['source'])
        result = dict(status='delivery_unknown', delivered=False, remote_receipt_id=None,
                      duplicate_of=None, receipt_at=None, receipt_error=None)
        try:
            receipt = receipts.read_receipt(mid, self.root)
            if receipt is None:
                path = self.root / 'new' / (mid + '.json')
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                except FileNotFoundError:
                    return result
                with os.fdopen(fd, 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size > 1024*1024:
                        raise ValueError('invalid_queue_file')
                    envelope = json.loads(stream.read(1024*1024+1))
                if envelope.get('id') != mid or any(envelope.get(k) != v for k, v in expected.items()):
                    raise ValueError('queue_intent_mismatch')
                result['status'] = 'queued'
                return result
            if any(receipt.get(k) != v for k, v in expected.items()):
                raise ValueError('receipt_intent_mismatch')
            result.update(status=receipt['status'], duplicate_of=receipt.get('duplicate_of'),
                          receipt_at=receipt.get('at'))
            if receipt['status'] in ('sent', 'deduplicated'):
                ack = self._ack(mid, expected)
                if ack is not None:
                    result.update(delivered=True, remote_receipt_id=ack['remote_receipt_id'])
        except (ValueError, TypeError, OSError) as error:
            # Keep native status where valid; never upgrade malformed evidence.
            result['receipt_error'] = str(error) if isinstance(error, ValueError) else 'receipt_unreadable'
        return result
