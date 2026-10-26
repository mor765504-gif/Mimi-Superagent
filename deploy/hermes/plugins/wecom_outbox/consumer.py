"""Single-consumer durable spool drain, running on the gateway's event loop."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import uuid

from adapters.notify.outbox import (
    DEFAULT_SPOOL, MAX_ENVELOPE_BYTES, atomic_json, media_path, prepare_spool, validate_message,
    envelope_digest,
)

log = logging.getLogger(__name__)
DEDUPE_SECONDS = 86400
RETENTION_SECONDS = 30 * 86400
MAINTENANCE_SECONDS = 3600
RATE_LIMIT = 25
MAX_ATTEMPTS = 4  # initial send plus three retries
RETRY_DELAYS = (5, 15, 30)
PERSIST_ATTEMPTS = 3
PREDECESSOR_TIMEOUT = 86400
PREDECESSOR_ALERT = '有一条消息没能发出，请到私聊找我重发。'


def connected(adapter) -> bool:
    return (adapter is not None and bool(adapter.is_connected) and
            getattr(adapter, '_ws', None) is not None and not adapter._ws.closed)


class RejectedAck(RuntimeError):
    """An explicit negative platform ACK permits the existing bounded retry."""


def checked(response):
    if not isinstance(response, dict) or type(response.get('errcode')) is not int:
        raise RuntimeError('WeCom acknowledgement unknown')
    if response['errcode'] != 0:
        raise RejectedAck('WeCom rejected outbound message')
    remote = ((response.get('headers') or {}).get('req_id')
              if isinstance(response.get('headers'), dict) else None)
    if not isinstance(remote, str) or not remote.strip():
        raise RuntimeError('WeCom acknowledgement has no request id')
    return remote


def body_length(value):
    """Count characters in JSON text values without retaining a derived secret."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(body_length(item) for item in value.values())
    if isinstance(value, list):
        return sum(body_length(item) for item in value)
    return 0


async def disk(function, *args, **kwargs):
    """Finish disk work before propagating cancellation/releasing the spool lock."""
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class OutboxConsumer:
    def __init__(self, spool_dir=None, adapter_provider=None, *, clock=time.time,
                 release_authority=None, receipt_journal=None):
        self.root = Path(spool_dir or os.environ.get('ASSISTHUB_WECOM_OUTBOX') or DEFAULT_SPOOL)
        self.adapter_provider = adapter_provider
        self.clock = clock
        self.release_authority = release_authority
        self.receipt_journal = receipt_journal
        # Known acknowledgements survive failed writes for the lifetime of this consumer.
        # The pre-send journal independently protects against resend after a restart.
        self._completed = {}
        self._owner_warning = False
        self._blocked_reason = None
        self._next_maintenance = 0

    def status(self):
        """Nonblocking status for host probes; never includes a body or credentials."""
        return {'blocked_reason':self._blocked_reason,
                'receipt_pending':len(self._completed)}

    def _index(self):
        connection = sqlite3.connect(self.root/'.consumer-index.sqlite3')
        try:
            connection.execute('PRAGMA synchronous=FULL')
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS dedupe (
                    target TEXT NOT NULL, key TEXT NOT NULL, at REAL NOT NULL,
                    id TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(target, key));
                CREATE INDEX IF NOT EXISTS dedupe_expiry ON dedupe(expires);
                CREATE TABLE IF NOT EXISTS deliveries (
                    id TEXT PRIMARY KEY, phase TEXT NOT NULL, receipt TEXT NOT NULL);
            ''')
        except BaseException:
            connection.close()
            raise
        return connection

    def _load_state(self):
        path = self.root/'.consumer-state.json'
        state = json.loads(path.read_text()) if path.exists() else {'rate':{}, 'pending':{}}
        now = self.clock()
        state['rate'] = {chat:[t for t in times if t > now-60]
                         for chat,times in state['rate'].items() if any(t > now-60 for t in times)}
        # One-time compatibility import of the previous JSON index. Old records did
        # not carry a target: scope those to owner, never suppress an unrelated chat.
        connection = self._index()
        try:
            with connection:
                connection.execute('DELETE FROM dedupe WHERE expires <= ?', (now,))
                for key, value in state.pop('dedupe', {}).items():
                    if value['at'] > now-DEDUPE_SECONDS:
                        connection.execute('INSERT OR IGNORE INTO dedupe VALUES (?,?,?,?,?)',
                                           ('owner', key, value['at'], value['id'], value['at']+DEDUPE_SECONDS))
        finally:
            connection.close()
        return state

    def _save(self, state):
        atomic_json(self.root, self.root/'.consumer-state.json', state)

    def _journal(self, mid):
        connection = self._index()
        try:
            row = connection.execute('SELECT phase, receipt FROM deliveries WHERE id=?', (mid,)).fetchone()
            return (row[0], json.loads(row[1])) if row else None
        finally:
            connection.close()

    def _duplicate(self, message):
        if not message.get('dedupe_key'):
            return None
        connection = self._index()
        try:
            row = connection.execute('SELECT id FROM dedupe WHERE target=? AND key=? AND expires>?',
                                     (message['to'], message['dedupe_key'], self.clock())).fetchone()
            return row[0] if row else None
        finally:
            connection.close()

    def _receipt(self, path, message, status, *, attempts=0, chat=None, duplicate_of=None):
        receipt = {'v':1, 'id':path.stem, 'status':status, 'at':self.clock(),
                   'attempts':attempts, 'chat_id':chat, 'to':message.get('to'),
                   'dedupe_key':message.get('dedupe_key'), 'source':message.get('source')}
        if duplicate_of:
            receipt['duplicate_of'] = duplicate_of
        if 'release_binding' in message:
            receipt['envelope_sha256'] = envelope_digest(message)
        return receipt

    def _begin_send(self, receipt):
        # This FULL-synchronous transaction MUST commit before adapter I/O. A
        # leftover sending row is an uncertain external effect, never a retry.
        connection = self._index()
        try:
            with connection:
                connection.execute('INSERT INTO deliveries VALUES (?,?,?)',
                                   (receipt['id'], 'sending', json.dumps(receipt)))
        finally:
            connection.close()

    def _forget_failed_send(self, mid):
        connection = self._index()
        try:
            with connection:
                connection.execute('DELETE FROM deliveries WHERE id=? AND phase=?', (mid, 'sending'))
        finally:
            connection.close()

    def _finish(self, path, receipt, state):
        status = receipt['status']
        folder = 'sent' if status in ('sent', 'deduplicated') else 'failed'
        # Commit acknowledgement and its dedupe entry together, BEFORE publishing
        # the receipt/moving the envelope. No historical sent/ scan is needed.
        connection = self._index()
        try:
            with connection:
                connection.execute('INSERT OR REPLACE INTO deliveries VALUES (?,?,?)',
                                   (path.stem, status, json.dumps(receipt)))
                if status in ('sent', 'delivery_unknown') and receipt.get('dedupe_key') and receipt.get('to'):
                    connection.execute('''INSERT INTO dedupe VALUES (?,?,?,?,?)
                        ON CONFLICT(target,key) DO UPDATE SET at=excluded.at,
                        id=excluded.id, expires=excluded.expires WHERE excluded.at >= dedupe.at''',
                        (receipt['to'], receipt['dedupe_key'], receipt['at'], path.stem,
                         receipt['at']+DEDUPE_SECONDS))
        finally:
            connection.close()
        destination = self.root/folder/path.name
        atomic_json(self.root, destination.with_suffix('.receipt.json'), receipt)
        if path.exists() and not path.is_symlink():
            try:
                envelope = json.loads(path.read_text())
            except (OSError, ValueError):
                envelope = None
            if isinstance(envelope, dict) and envelope.get('sensitive') is True:
                envelope['body'] = {'redacted':True, 'length':body_length(envelope.get('body'))}
                atomic_json(self.root, destination, envelope)
                path.unlink()
            else:
                os.replace(path, destination)
        elif path.is_symlink():
            os.replace(path, destination)
        state['pending'].pop(path.stem, None)
        self._save(state)

    async def _complete(self, path, receipt, state):
        self._completed[path.stem] = receipt
        for _ in range(PERSIST_ATTEMPTS):
            try:
                await disk(self._finish, path, receipt, state)
            except (OSError, sqlite3.Error):
                continue
            self._completed.pop(path.stem, None)
            return
        log.error('WeCom outbox receipt pending id=%s status=%s; send suppressed', path.stem, receipt['status'])

    def _read_message(self, path):
        message = {}
        try:
            if path.is_symlink() or path.stat().st_size > MAX_ENVELOPE_BYTES:
                raise ValueError('invalid spool file')
            with path.open('rb') as stream:
                message = json.loads(stream.read(MAX_ENVELOPE_BYTES+1))
            validate_message(message)
            if message['id'] != path.stem:
                raise ValueError('message id does not match filename')
        except (ValueError, OSError, TypeError, KeyError):
            return None, message if isinstance(message, dict) else {}
        return message, message

    @staticmethod
    def _read_media(body, kind):
        path = media_path(body, kind)
        limit = (20 if kind == 'file' else 10)*1024*1024
        with path.open('rb') as stream:
            data = stream.read(limit+1)
        if len(data) > limit:
            raise ValueError('media grew beyond size limit')
        return data

    def _authorize_release(self, message):
        """Trusted host configuration supplies authority paths, never the envelope."""
        if 'release_binding' not in message:
            if message.get('source') == 'share_intake':
                raise PermissionError('share_release_binding_required')
            return
        from adapters.share_intake.delivery_recovery import ReleaseBinding, require_current
        from adapters.share_intake.release_authority import (
            ShareAuthorityState, ShareReleaseAuthority, ShareReceiptJournal)
        from adapters.share_intake.cache import SnapshotStore
        binding = ReleaseBinding(**message['release_binding'])
        authority, journal = self.release_authority, self.receipt_journal
        if authority is None:
            # Same host-fixed configuration as the intake daemon. Do not
            # bootstrap missing authority state from a queued message.
            store = SnapshotStore(os.environ['SHARE_INTAKE_ROOT'])
            root = store.root.parent
            if not (root/'authority'/'state.json').is_file():
                raise PermissionError('share_authority_unavailable')
            authority = ShareReleaseAuthority(ShareAuthorityState(root/'authority',
                principal=os.environ['SHARE_INTAKE_PRINCIPAL']), store=store,
                channels={'secretary':'owner', 'link':'owner'})
            journal = ShareReceiptJournal(root/'receipts')
        row = journal.lookup(binding)
        if (row['binding'] != binding.to_dict() or binding.destination != message['to']
                or row['status'] not in ('pending', 'unknown', 'confirmed')
                or dict(id=message['id'], sha256=envelope_digest(message)) not in row.get('outbox', [])):
            raise PermissionError('outbox_release_intent_mismatch')
        require_current(authority, binding, operation='deliver')

    async def _send(self, adapter, message, chat):
        kind, body = message['kind'], message['body']
        if kind == 'markdown':
            self._authorize_release(message)
            return checked(await adapter._send_proactive_markdown(chat, body['content']))
        elif kind == 'template_card':
            self._authorize_release(message)
            return checked(await adapter._send_request('aibot_send_msg', {
                'chatid':chat, 'msgtype':'template_card', 'template_card':body['template_card']}))
        else:
            data = await disk(self._read_media, body, kind)
            self._authorize_release(message)
            upload = await adapter._upload_media_bytes(data, kind, body['filename'])
            if not isinstance(upload, dict) or not upload.get('media_id'):
                raise RuntimeError('upload returned no media id')
            self._authorize_release(message)
            return checked(await adapter._send_media_message(chat, kind, upload['media_id']))

    def _acquire(self):
        prepare_spool(self.root)
        lock = (self.root/'.consumer.lock').open('a')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            return None
        except BaseException:
            lock.close()
            raise
        return lock

    @staticmethod
    def _release(lock):
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            lock.close()

    def _paths(self):
        return sorted((self.root/'new').glob('*.json'), key=lambda p:(p.lstat().st_mtime_ns, p.name))

    def _cleanup(self):
        # Hourly maintenance only. mtime is the local receipt publication time;
        # do not deserialize or recover dedupe from the historical archive.
        cutoff = self.clock()-RETENTION_SECONDS
        for folder in ('sent', 'failed'):
            for path in (self.root/folder).glob('*.receipt.json'):
                if path.stat().st_mtime < cutoff:
                    (path.parent/(path.name[:-len('.receipt.json')]+'.json')).unlink(missing_ok=True)
                    path.unlink(missing_ok=True)
        # Compact id tombstones intentionally remain: retention must not permit replay.

    async def process_once(self):
        acquisition = asyncio.create_task(asyncio.to_thread(self._acquire))
        try:
            lock = await asyncio.shield(acquisition)
        except asyncio.CancelledError:
            lock = await acquisition
            if lock is not None:
                await disk(self._release, lock)
            raise
        if lock is None:
            return
        try:
            if self.clock() >= self._next_maintenance:
                await disk(self._cleanup)
                self._next_maintenance = self.clock()+MAINTENANCE_SECONDS
            paths = await disk(self._paths)
            if not paths and not self._completed:
                return  # Idle ticks never load state or the dedupe index.
            state = await disk(self._load_state)
            repaired = set(self._completed)
            for mid, receipt in list(self._completed.items()):
                await self._complete(self.root/'new'/f'{mid}.json', receipt, state)
            self._blocked_reason = None
            for path in paths:
                if path.stem not in repaired:
                    await self._process(path, state)
        finally:
            await disk(self._release, lock)

    def _recover(self, path):
        journal = self._journal(path.stem)
        if journal:
            phase, receipt = journal
            if phase == 'sending':
                receipt['status'] = 'delivery_unknown'
            return receipt
        # Compatibility: bounded, direct lookup for THIS id, never scan sent/.
        for folder in ('sent', 'failed'):
            receipt_path = self.root/folder/path.with_suffix('.receipt.json').name
            if receipt_path.exists():
                return json.loads(receipt_path.read_text())
        return None

    def _predecessor_status(self, mid, current_id=None):
        """Resolve dependencies and dedupe aliases, rejecting any after-chain cycle."""
        chain = [current_id] if current_id else []
        positions = {current_id:0} if current_id else {}
        pending = False
        while mid not in positions:
            positions[mid] = len(chain)
            chain.append(mid)
            receipt = self._recover(self.root/'new'/f'{mid}.json')
            if receipt is None:
                new_path = self.root/'new'/f'{mid}.json'
                if not new_path.exists():
                    return ('waiting' if pending else 'missing'), None
                pending = True
                message, _ = self._read_message(new_path)
                if message is None or not message.get('after'):
                    return 'waiting', None
                mid = message['after']
                continue
            status = receipt['status']
            if status == 'deduplicated':
                mid = receipt.get('duplicate_of')
                if not isinstance(mid, str):
                    return 'failed', None
                # Legacy receipts are untrusted filesystem input too.
                uuid.UUID(mid)
                continue
            if status != 'sent':
                chain_head = (receipt.get('predecessor_chain_head') or
                              receipt.get('predecessor_cycle') or mid)
                return 'failed', chain_head
            return ('waiting' if pending else 'sent'), None
        cycle = chain[positions[mid]:]
        cycle_key = 'cycle:' + hashlib.sha256('\0'.join(sorted(cycle)).encode()).hexdigest()
        return 'failed', cycle_key

    def _queue_predecessor_alert(self, message, identity=None):
        # One permanent id per predecessor or cycle, independent of the 24h
        # logical-dedupe window. Publish before the child's terminal receipt so a crash cannot
        # lose the alert; replay checks the ordinary durable id journal.
        identity = identity or message['after']
        mid = str(uuid.uuid5(uuid.NAMESPACE_URL, 'assisthub:wecom:predecessor-alert:' + identity))
        path = self.root/'new'/f'{mid}.json'
        if path.exists() or self._recover(path):
            return
        alert = {'v':1, 'id':mid, 'created_at':datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(),
                 'kind':'markdown', 'to':message['to'], 'dedupe_key':None,
                 'body':{'content':PREDECESSOR_ALERT}, 'source':'wecom_outbox'}
        atomic_json(self.root, path, alert)

    async def _process(self, path, state):
        receipt = await disk(self._recover, path)
        if receipt:
            await self._complete(path, receipt, state)
            return
        message, invalid = await disk(self._read_message, path)
        if message is None:
            await self._complete(path, self._receipt(path, invalid, 'rejected'), state)
            return
        try:
            await disk(self._authorize_release, message)
        except Exception:
            receipt = self._receipt(path, message, 'rejected')
            receipt['reason'] = 'current_release_authority_required'
            await self._complete(path, receipt, state)
            return
        if message.get('after'):
            predecessor, cycle_key = await disk(self._predecessor_status, message['after'], path.stem)
            if predecessor == 'missing':
                age = self.clock()-datetime.fromisoformat(message['created_at']).timestamp()
                predecessor = 'failed' if age >= PREDECESSOR_TIMEOUT else 'waiting'
            if predecessor == 'waiting':
                return
            if predecessor == 'failed':
                chain_head = cycle_key or message['after']
                # A guarded intent must not create an unguarded later send.
                # Its canonical failure is reported through reconciliation.
                if 'release_binding' not in message:
                    await disk(self._queue_predecessor_alert, message, chain_head)
                receipt = self._receipt(path, message, 'failed')
                receipt['reason'] = 'predecessor_failed'
                receipt['predecessor_chain_head'] = chain_head
                await self._complete(path, receipt, state)
                return
        duplicate = await disk(self._duplicate, message)
        if duplicate:
            await self._complete(path, self._receipt(path, message, 'deduplicated', duplicate_of=duplicate), state)
            return
        chat = (os.environ.get('ASSISTHUB_WECOM_OWNER_USERID', '').strip()
                if message['to'] == 'owner' else message['to'][5:])
        if not chat:
            self._blocked_reason = 'owner_unconfigured'
            if not self._owner_warning:
                log.warning('WeCom outbox blocked: ASSISTHUB_WECOM_OWNER_USERID is unconfigured; owner items queued')
                self._owner_warning = True
            return
        adapter = self.adapter_provider()
        if not connected(adapter):
            return
        pending = state['pending'].get(path.stem, {'attempts':0, 'next_at':0})
        if pending['attempts'] >= MAX_ATTEMPTS:
            await self._complete(path, self._receipt(path, message, 'failed', attempts=pending['attempts'], chat=chat), state)
            return
        now = self.clock()
        rate = state['rate'].setdefault(chat, [])
        rate[:] = [t for t in rate if t > now-60]
        if pending['next_at'] > now or len(rate) >= RATE_LIMIT:
            return
        pending['attempts'] += 1
        pending['next_at'] = now+RETRY_DELAYS[min(pending['attempts']-1, 2)]
        state['pending'][path.stem] = pending
        rate.append(now)
        await disk(self._save, state)
        receipt = self._receipt(path, message, 'sent', attempts=pending['attempts'], chat=chat)
        await disk(self._begin_send, receipt)
        try:
            receipt['remote_receipt_id'] = await self._send(adapter, message, chat)
        except PermissionError:
            receipt['status'] = 'rejected'
            receipt['reason'] = 'current_release_authority_required'
            await self._complete(path, receipt, state)
            return
        except RejectedAck:
            # An adapter failure follows the existing retry contract. A failure
            # to clear the journal stops retries conservatively, never blindly sends.
            await disk(self._forget_failed_send, path.stem)
            if pending['attempts'] >= MAX_ATTEMPTS:
                receipt['status'] = 'failed'
                await self._complete(path, receipt, state)
            else:
                log.warning('WeCom outbox attempt failed for %s (attempt %s)', path.stem, pending['attempts'])
            return
        except Exception:
            # Timeout, malformed/missing ACK or lost response can follow a
            # successful effect. Keep the durable tombstone; never retry it.
            receipt['status'] = 'delivery_unknown'
            await self._complete(path, receipt, state)
            return
        # No await between successful acknowledgement and the in-memory guard.
        await self._complete(path, receipt, state)
